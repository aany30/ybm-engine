"""Checks handing a chat to the human and back. Free: no Claude, no key."""

import pytest

from tests.test_engine import ALL, form, run  # noqa: F401  (run is a fixture)
from tests.test_memory import FailsOnce, path, say  # noqa: F401  (path is a fixture)
from ybm.booking import PracticeCalendar
from ybm.config import load_business
from ybm.graph import send
from ybm.handoff import PracticeAlerts, cancel_call, give_back, human_reply

DEMO = load_business("demo")
READY = form(ALL, fit="good_fit")


@pytest.fixture
def alerts(tmp_path):
    return PracticeAlerts(tmp_path / "alerts.db")  # the same file the run fixture uses


def test_brief_has_the_reason_the_facts_and_the_chat(run, alerts):
    business, _, app = run(form({"need": "bakery website"}, rule="discount"))
    send(app, business, "priya", "20% off?")
    assert alerts.briefs(DEMO, "priya") == ["""priya needs you (Demo Web Studio)

Why: They ask for a discount, a special price or changed payment terms.

What we know:
  need: bakery website
  timeline: not known yet
  budget: not known yet

Last messages:
  Lead: 20% off?"""]


def test_brief_shows_the_booked_call(run, alerts):
    business, _, app = run(READY, form(call="pick", number=1), form(call="other"))
    for text in ("40k", "1", "move it?"):
        send(app, business, "a", text)
    brief = alerts.briefs(DEMO, "a")[0]
    assert "Why: Wants to change or cancel" in brief and "call: Mon 4 Jan, 12:00 PM IST" in brief


def test_only_handoffs_alert_and_only_once(run, alerts):
    business, _, app = run(form(), form(rule="human"))
    send(app, business, "a", "hi")
    assert alerts.briefs(DEMO, "a") == []
    for text in ("a person please", "hello?", "anyone?"):
        send(app, business, "a", text)
    assert len(alerts.briefs(DEMO, "a")) == 1


def test_a_full_calendar_also_alerts(run, alerts, tmp_path):
    from datetime import timedelta
    from tests.test_engine import NOW
    PracticeCalendar(tmp_path / "calendar.db").block(DEMO, NOW, NOW + timedelta(days=30))
    business, _, app = run(READY)
    send(app, business, "a", "40k")
    assert "no free call times" in alerts.briefs(DEMO, "a")[0]


def test_human_is_alerted_once_even_if_the_reply_fails(path):
    brain = FailsOnce("write_reply", form(rule="human"))
    alerts = PracticeAlerts(path.parent / "alerts.db")
    with pytest.raises(RuntimeError):
        say(path, "a", "a person", brain=brain)
    assert len(alerts.briefs(DEMO, "a")) == 1
    assert say(path, "a", "a person", brain=brain)[0] == "reply:handoff"
    assert len(alerts.briefs(DEMO, "a")) == 1


def test_human_replies_then_gives_back(run, alerts):
    business, _, app = run(form(rule="human"), form({"need": "site"}), form(rule="discount"))
    send(app, business, "a", "a person")
    human_reply(app, business, "a", "Hi, I'm here")
    assert send(app, business, "a", "great")[0] is None
    give_back(app, business, "a")
    reply, state = send(app, business, "a", "I need a site")
    assert reply == "reply:ask"
    assert [t["who"] for t in state["chat"]] == ["lead", "agent", "human", "lead", "lead", "agent"]
    send(app, business, "a", "discount?")  # a second handoff sends a second brief
    assert len(alerts.briefs(DEMO, "a")) == 2 and "You: Hi, I'm here" in alerts.briefs(DEMO, "a")[1]


def test_human_can_join_a_chat_the_agent_has(run):
    business, _, app = run(form())
    send(app, business, "a", "hi")
    human_reply(app, business, "a", "I'll take this one")
    assert send(app, business, "a", "ok")[0] is None


@pytest.mark.parametrize("later", [form(ALL, fit="unsure"), form(ALL, fit="not_fit"), form({"need": "x"})])
def test_an_approved_lead_is_offered_a_call(run, later):
    business, _, app = run(form(ALL, fit="unsure"), later)
    assert send(app, business, "a", "22k")[1]["decision"] == "handoff"
    give_back(app, business, "a", good_fit=True)
    _, state = send(app, business, "a", "so?")
    assert state["decision"] == "good_fit" and len(state["offered"]) == 3


def test_approval_does_not_switch_off_the_handoff_rules(run):
    business, _, app = run(form(ALL, fit="unsure"), form(rule="complaint"))
    send(app, business, "a", "22k")
    give_back(app, business, "a", good_fit=True)
    assert send(app, business, "a", "this is bad")[1]["decision"] == "handoff"


def test_cancelled_call_frees_the_time_and_can_be_rebooked(run, tmp_path):
    calendar = PracticeCalendar(tmp_path / "calendar.db")
    business, _, app = run(READY, form(call="pick", number=1), form(call="other"),
                           form(fit="good_fit"), form(call="pick", number=2))
    for text in ("40k", "1", "move it?"):
        send(app, business, "a", text)
    cancel_call(app, business, calendar, "a")
    assert calendar.entries(DEMO) == []
    assert send(app, business, "a", "hello?")[0] is None  # cancelling alone does not give back
    give_back(app, business, "a")
    assert send(app, business, "a", "another day?")[1]["offer"] == "first"
    _, state = send(app, business, "a", "2")
    assert state["decision"] == "booked" and len(calendar.entries(DEMO)) == 1


def test_forgetting_removes_only_that_leads_briefs(alerts):
    alerts.send(DEMO, "a", 1, "x")
    alerts.send(DEMO, "b", 1, "y")
    alerts.remove(DEMO, "a")
    assert alerts.briefs(DEMO, "a") == [] and alerts.briefs(DEMO, "b") == ["y"]
