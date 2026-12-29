"""Takes waiting messages from the mailroom, runs the engine, and sends the replies.

One lead is always handled by one thread at a time; different leads do not wait for each other.
"""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .booking import now_in
from .config import Business
from .graph import send
from .handoff import Alerts, take_over
from .mailroom import Batch, Mailroom, Out
from .manychat import ManyChat, ManyChatError, split_text
from .memory import list_leads
from .reminders import Outbox, send_due

log = logging.getLogger("ybm")
ENGINE_TRIES = 5   # about 2.5 minutes in all
SEND_TRIES = 8     # about 20 minutes in all


class Worker:
    def __init__(self, business: Business, app, mailroom: Mailroom, manychat: ManyChat,
                 alerts: Alerts, outbox: Outbox, memory, clock: Callable[[], float] = time.time):
        self.business, self.app, self.mailroom, self.manychat = business, app, mailroom, manychat
        self.alerts, self.outbox, self.memory, self.clock = alerts, outbox, memory, clock
        self.busy: set[str] = set()
        self.lock = threading.Lock()

    # --- one lead

    def handle(self, lead: str) -> None:
        try:
            batch = self.mailroom.open_batch(lead, self.clock())
            if batch:
                self.answer(batch)
            while out := self.mailroom.next_out(lead, self.clock()):
                if not self.deliver(out):
                    break
        except Exception:  # keep the other leads going; this one is tried again
            log.exception("Problem with lead ...%s", lead[-4:])
        finally:
            with self.lock:
                self.busy.discard(lead)

    def answer(self, batch: Batch) -> None:
        text, taken = self.mailroom.text(batch), self.mailroom.taken(batch.lead)
        try:
            reply, state = send(self.app, self.business, batch.lead, text, batch.id,
                                self.mailroom.username(batch.lead))
        except Exception as e:
            give_up = batch.tries + 1 >= ENGINE_TRIES
            log.warning("Could not answer lead ...%s (%s), try %s", batch.lead[-4:], type(e).__name__,
                        batch.tries + 1)
            if give_up:
                self.tell_human(batch.lead, [{"who": "lead", "text": text}],
                                "The agent could not answer (technical problem)", batch.id)
            return self.mailroom.batch_failed(batch, self.clock(), give_up)
        if self.mailroom.taken(batch.lead) != taken:  # the human took the chat while we were writing
            take_over(self.app, self.business, batch.lead, [], "The human is handling this chat")
            return self.mailroom.finish(batch, [], self.clock())
        if reply and self.must_say_it_is_ai(state):
            reply = f"{self.business.ai_notice}\n\n{reply}"
        self.mailroom.finish(batch, split_text(reply) if reply else [], self.clock())

    @staticmethod
    def must_say_it_is_ai(state) -> bool:
        """At the start of a chat, and when the agent takes over again from the human."""
        earlier = [t["who"] for t in state["chat"][:-1] if t["who"] != "lead"]
        return not earlier or earlier[-1] == "human"

    def deliver(self, out: Out) -> bool:
        self.mailroom.trying(out)
        try:
            self.manychat.send(out.lead, out.text)
            self.mailroom.sent(out)
            return True
        except ManyChatError as e:
            # Unsure means it may have arrived: one more try, but never a row of the same message.
            give_up = e.permanent or out.tries + 1 >= (2 if e.unsure else SEND_TRIES)
            log.warning("Could not send to lead ...%s: %s", out.lead[-4:], e)
            if give_up:
                self.tell_human(out.lead, [], f"A message could not be delivered. {e}", None)
            self.mailroom.out_failed(out, self.clock(), give_up)
            return False

    def tell_human(self, lead: str, turns: list[dict], why: str, message_id: str | None) -> None:
        take_over(self.app, self.business, lead, turns, why, message_id, self.alerts)

    # --- all leads

    def step(self, run: Callable = lambda job, lead: job(lead)) -> None:
        now = self.clock()
        self.mailroom.make_batches(now)
        for lead in self.mailroom.leads_with_work(now):
            with self.lock:
                if lead in self.busy:
                    continue
                self.busy.add(lead)
            run(self.handle, lead)

    def every_minute(self) -> None:
        for lead, _ in send_due(self.business, list_leads(self.memory, self.business), self.outbox,
                                now_in(self.business)):
            log.info("Reminder prepared for lead ...%s", lead[-4:])
        self.mailroom.clean(self.clock())

    def run(self, stop: threading.Event) -> None:
        next_minute = 0.0
        with ThreadPoolExecutor(8) as pool:
            while not stop.wait(0.5):
                try:
                    self.step(pool.submit)
                    if time.monotonic() >= next_minute:
                        next_minute = time.monotonic() + 60
                        self.every_minute()
                except Exception:
                    log.exception("Problem in the worker; going on")
