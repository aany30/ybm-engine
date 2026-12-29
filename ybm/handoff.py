"""Giving a chat to the human, and taking it back.

When the agent hands a lead over, the human gets a short brief. Code writes it from what is
saved, so nothing in it is invented. PracticeAlerts keeps briefs in a private file on this
computer; Gmail will later replace it with the same two functions: send and remove.
"""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Protocol

from .booking import Calendar, say_time
from .config import Business
from .memory import thread_id
from .reminders import lead_email
from .state import LeadState, Turn

ALERTS_FILE = Path(__file__).resolve().parent.parent / "data" / "alerts.db"
WHO = {"lead": "Lead", "agent": "Agent", "human": "You"}


class Alerts(Protocol):
    def send(self, business: Business, lead_id: str, number: int, brief: str) -> None:
        """number is the same if the same alert is sent again, so it can be ignored."""

    def remove(self, business: Business, lead_id: str) -> None: ...


def write_brief(business: Business, lead_id: str, state: LeadState) -> str:
    rules = {f"Handoff rule: {rule.id}": rule.when for rule in business.handoff_when}
    why = rules.get(state["reason"], state["reason"])
    name = f"@{state['username']} ({lead_id})" if state.get("username") else lead_id
    lines = [f"{name} needs you ({business.name})", "", f"Why: {why}", "", "What we know:"]
    for question in business.questions:
        lines.append(f"  {question.id}: {state.get('answers', {}).get(question.id) or 'not known yet'}")
    if state.get("booking"):
        lines.append(f"  call: {say_time(business, state['booking'])}")
    if email := lead_email(state):
        lines.append(f"  email: {email}")
    lines += ["", "Last messages:"]
    lines += [f"  {WHO[turn['who']]}: {turn['text']}" for turn in state["chat"][-5:]]
    return "\n".join(lines)


class PracticeAlerts:
    def __init__(self, path: Path = ALERTS_FILE):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS alerts (business TEXT, lead TEXT, number INTEGER, "
                       "brief TEXT, PRIMARY KEY (business, lead, number))")

    def _open(self):
        return closing(sqlite3.connect(self.path, timeout=10, isolation_level=None))

    def send(self, business: Business, lead_id: str, number: int, brief: str) -> None:
        with self._open() as db:
            db.execute("INSERT OR IGNORE INTO alerts VALUES (?, ?, ?, ?)",
                       (business.id, lead_id, number, brief))

    def briefs(self, business: Business, lead_id: str) -> list[str]:
        """Every brief sent about one lead, oldest first."""
        with self._open() as db:
            return [brief for (brief,) in db.execute(
                "SELECT brief FROM alerts WHERE business = ? AND lead = ? ORDER BY number",
                (business.id, lead_id))]

    def remove(self, business: Business, lead_id: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM alerts WHERE business = ? AND lead = ?", (business.id, lead_id))


# What the human can do with a chat. Each one changes the saved state; Claude is not called.

def _save(app, business: Business, lead_id: str, changes: dict) -> None:
    config = {"configurable": {"thread_id": thread_id(business, lead_id)}}
    app.update_state(config, changes, as_node="reply")  # as if a turn had just finished


def human_reply(app, business: Business, lead_id: str, text: str) -> None:
    """Save the human's own message. The agent stays silent until the chat is given back."""
    take_over(app, business, lead_id, [{"who": "human", "text": text}], "The human is handling this chat")


def take_over(app, business: Business, lead_id: str, turns: list[Turn], reason: str,
              message_id: str | None = None, alerts: Alerts | None = None) -> None:
    """Silence the agent in this chat. With alerts, the human also gets a brief."""
    saved = app.get_state({"configurable": {"thread_id": thread_id(business, lead_id)}}).values
    if message_id and saved.get("last_message_id") == message_id:
        turns = []  # these messages are already in the chat
    changes = {"chat": turns, "decision": "handoff", "reason": reason}
    if message_id:
        changes["last_message_id"] = message_id
    _save(app, business, lead_id, changes)
    if alerts:
        state = {**saved, **changes, "chat": saved.get("chat", []) + turns}
        alerts.send(business, lead_id, len(state["chat"]), write_brief(business, lead_id, state))


def give_back(app, business: Business, lead_id: str, good_fit: bool = False) -> None:
    """Let the agent answer again. good_fit=True also settles the fit, so it offers a call."""
    changes = {"decision": "ask", "reason": "Given back to the agent", "change_requested": False}
    if good_fit:
        changes["approved"] = True
    _save(app, business, lead_id, changes)


def cancel_call(app, business: Business, calendar: Calendar, lead_id: str) -> None:
    """Free the booked time. Once the agent has the chat again it can offer new times."""
    calendar.remove(business, lead_id)
    _save(app, business, lead_id, {"booking": "", "offered": []})
