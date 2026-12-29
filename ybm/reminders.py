"""Reminders by email before a booked call.

Code decides when one is due and writes it; Claude is not used. PracticeOutbox keeps the emails
in a private file on this computer; Gmail will later replace it with the same three functions:
send, sent and remove.
"""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Protocol

from .booking import say_time
from .config import Business
from .state import LeadState

OUTBOX_FILE = Path(__file__).resolve().parent.parent / "data" / "outbox.db"
EMAIL = re.compile(r"(?<![\w.+@-])[a-z0-9][\w.+-]*@(?:[a-z0-9-]+\.)+[a-z]{2,}(?![\w@-])", re.I | re.A)


class Email(NamedTuple):
    to: str
    subject: str
    body: str


class Outbox(Protocol):
    def send(self, business: Business, lead_id: str, key: str, email: Email) -> bool:
        """False if an email with this key was already sent, so nobody gets it twice."""

    def sent(self, business: Business, lead_id: str) -> set[str]: ...
    def remove(self, business: Business, lead_id: str) -> None: ...


def find_email(text: str) -> str | None:
    found = EMAIL.findall(text)
    return found[-1] if found else None


def lead_email(state: LeadState) -> str | None:
    """The latest email address the lead wrote. Only their own messages count."""
    for turn in reversed(state.get("chat", [])):
        if turn["who"] == "lead" and (email := find_email(turn["text"])):
            return email
    return None


def reminder_times(business: Business, state: LeadState) -> dict[int, datetime]:
    """Hours before the call -> when that reminder goes out. Empty if there is no booked call."""
    if not state.get("booking"):
        return {}
    start = datetime.fromisoformat(state["booking"])
    times = {h: start - timedelta(hours=h) for h in business.booking.reminder_hours}
    # A call booked for tonight does not need the "24 hours before" reminder.
    booked_at = state.get("booked_at")
    return {h: t for h, t in times.items() if not booked_at or t > datetime.fromisoformat(booked_at)}


def key_for(state: LeadState, hours: int) -> str:
    return f"{state['booking']} -{hours}h"  # a new call time gets new reminders


def due_reminder(business: Business, state: LeadState, now: datetime, sent: set[str]) -> int | None:
    """Which reminder (hours before) to send right now, if any."""
    if not lead_email(state) or state.get("change_requested"):
        return None
    passed = [h for h, t in reminder_times(business, state).items() if t <= now]
    if not passed or now >= datetime.fromisoformat(state["booking"]):
        return None
    hours = min(passed)  # if the computer was off and two are late, only the newest one goes
    return None if key_for(state, hours) in sent else hours


def write_reminder(business: Business, state: LeadState) -> Email:
    when = say_time(business, state["booking"])
    return Email(
        to=lead_email(state),
        subject=f"Reminder: your call with {business.name}, {when}",
        body=f"Hi,\n\nThis is a reminder of your {business.booking.minutes}-minute call with "
             f"{business.human_name}.\n\nWhen: {when}\n\n"
             "If you need to change it, just reply in our Instagram chat.\n\n"
             f"{business.name}\n(Sent by our AI assistant)",
    )


def send_due(
    business: Business, leads: list[tuple[str, datetime, LeadState]], outbox: Outbox, now: datetime
) -> list[tuple[str, Email]]:
    """Send every reminder that is due. Returns what was sent as (lead id, email)."""
    done = []
    for lead_id, _, state in leads:
        hours = due_reminder(business, state, now, outbox.sent(business, lead_id))
        if hours is not None:
            email = write_reminder(business, state)
            if outbox.send(business, lead_id, key_for(state, hours), email):
                done.append((lead_id, email))
    return done


class PracticeOutbox:
    def __init__(self, path: Path = OUTBOX_FILE):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS emails (business TEXT, lead TEXT, key TEXT, "
                       "to_address TEXT, subject TEXT, body TEXT, PRIMARY KEY (business, lead, key))")

    def _open(self):
        return closing(sqlite3.connect(self.path, timeout=10, isolation_level=None))

    def send(self, business: Business, lead_id: str, key: str, email: Email) -> bool:
        with self._open() as db:
            return db.execute("INSERT OR IGNORE INTO emails VALUES (?, ?, ?, ?, ?, ?)",
                              (business.id, lead_id, key, *email)).rowcount == 1

    def sent(self, business: Business, lead_id: str) -> set[str]:
        with self._open() as db:
            return {key for (key,) in db.execute(
                "SELECT key FROM emails WHERE business = ? AND lead = ?", (business.id, lead_id))}

    def remove(self, business: Business, lead_id: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM emails WHERE business = ? AND lead = ?", (business.id, lead_id))
