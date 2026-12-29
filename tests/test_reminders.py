"""Checks when reminders go out, and to whom. Free: no Claude, no key, no real email."""

from datetime import timedelta

import pytest

from tests.test_engine import ALL, NOW, form, run  # noqa: F401  (run is a fixture)
from ybm.config import load_business
from ybm.graph import send
from ybm.handoff import cancel_call, give_back
from ybm.booking import PracticeCalendar
from ybm.reminders import (PracticeOutbox, due_reminder, find_email, key_for, lead_email, send_due,
                           write_reminder)

DEMO = load_business("demo")
CALL = NOW.replace(day=6, hour=15)


def lead(*texts, booked_at=NOW, call=CALL, **more):
    chat = [{"who": "lead", "text": t} for t in texts or ("priya@example.com",)]
    return {"chat": chat, "booking": call.isoformat(), "booked_at": booked_at.isoformat(), **more}


def due(state, before, sent=()):
    return due_reminder(DEMO, state, CALL - before, set(sent))


@pytest.fixture
def outbox(tmp_path):
    return PracticeOutbox(tmp_path / "outbox.db")


@pytest.mark.parametrize("text, expected", [
    ("priya@example.com", "priya@example.com"),
    ("haan, Priya.S+ig@mail.example.co.in. bhej do", "Priya.S+ig@mail.example.co.in"),
    ("old@example.com nahi, new@example.com", "new@example.com"),
    ("(priya@example.com)", "priya@example.com"),
    ("priya@gmail", None), ("@bakery_shop", None), ("priya at gmail dot com", None),
    ("a@b@example.com", None), ("x@example.com\nBcc: y", "x@example.com"), ("", None),
])
def test_find_email(text, expected):
    assert find_email(text) == expected


def test_only_the_leads_own_latest_email_is_used():
    state = lead("first@example.com", "sorry, second@example.com", "thanks")
    state["chat"] += [{"who": "human", "text": "me@studio.example"}, {"who": "agent", "text": "a@b.example"}]
    assert lead_email(state) == "second@example.com"


@pytest.mark.parametrize("before, expected", [
    (timedelta(hours=25), None), (timedelta(hours=24), 24), (timedelta(hours=2), 24),
    (timedelta(hours=1), 1), (timedelta(minutes=1), 1), (timedelta(0), None), (-timedelta(hours=1), None),
])
def test_when_a_reminder_is_due(before, expected):
    assert due(lead(), before) == expected


def test_each_reminder_goes_once_and_a_late_one_is_skipped():
    state = lead()
    assert due(state, timedelta(hours=3), [key_for(state, 24)]) is None
    assert due(state, timedelta(minutes=30), [key_for(state, 24)]) == 1
    assert due(state, timedelta(minutes=30), [key_for(state, 1)]) is None  # the 24h one is not sent late


def test_a_call_booked_today_skips_the_24_hour_reminder():
    state = lead(booked_at=CALL - timedelta(hours=5))
    assert due(state, timedelta(hours=4)) is None
    assert due(state, timedelta(hours=1)) == 1


@pytest.mark.parametrize("state", [
    lead("no email from me"), lead(change_requested=True), {**lead(), "booking": ""}, {"chat": []}])
def test_no_reminder(state):
    assert due(state, timedelta(hours=1)) is None


def test_send_due_sends_once_and_only_to_leads_who_are_due(outbox):
    leads = [("priya", NOW, lead()), ("rahul", NOW, lead("no email")),
             ("later", NOW, lead(call=CALL + timedelta(days=3)))]
    now = CALL - timedelta(hours=1)
    sent = send_due(DEMO, leads, outbox, now)
    assert [(name, email.to) for name, email in sent] == [("priya", "priya@example.com")]
    assert send_due(DEMO, leads, outbox, now) == []
    outbox.remove(DEMO, "priya")
    assert outbox.sent(DEMO, "priya") == set()


def test_reminder_text():
    email = write_reminder(DEMO, lead())
    assert email.subject == "Reminder: your call with Demo Web Studio, Wed 6 Jan, 3:00 PM IST"
    assert "20-minute call with the studio team" in email.body


def test_whole_flow_hold_cancel_and_rebook(run, outbox, tmp_path):
    ready, pick, other = form(ALL, fit="good_fit"), form(call="pick", number=3), form(call="other")
    business, _, app = run(ready, pick, form(), other, ready, pick, form())
    say = lambda text: send(app, business, "a", text)
    day_before = lambda s: due_reminder(
        DEMO, s, NOW.fromisoformat(s["booking"]) - timedelta(hours=24), outbox.sent(DEMO, "a"))
    say("40k"); _, state = say("3")
    assert state["booked_at"] == NOW.isoformat() and day_before(state) is None  # no email yet
    reply, state = say("priya@example.com")
    assert reply == "reply:booked\n\nReminder: priya@example.com" and day_before(state) == 24
    _, state = say("can we move it?")
    assert state["change_requested"] and day_before(state) is None
    cancel_call(app, business, PracticeCalendar(tmp_path / "calendar.db"), "a")
    give_back(app, business, "a")
    say("another day?"); _, state = say("3")
    assert not state["change_requested"] and day_before(state) == 24  # the email is remembered


@pytest.mark.parametrize("hours", ["[0]", "[-1]", "[soon]", "[500]"])
def test_bad_reminder_hours_are_refused(tmp_path, hours):
    from ybm.config import BUSINESS_DIR, ConfigError
    bad = tmp_path / "bad.yaml"
    bad.write_text((BUSINESS_DIR / "demo.yaml").read_text().replace("[24, 1]", hours))
    with pytest.raises(ConfigError, match="reminder_hours"):
        load_business(str(bad))


def test_a_number_and_an_email_in_one_message(run):
    business, _, app = run(form(ALL, fit="good_fit"), form(call="pick", number=3))
    send(app, business, "a", "40k")
    reply, _ = send(app, business, "a", "3, priya@example.com")
    assert reply.endswith("(20 min)\n\nReminder: priya@example.com")
