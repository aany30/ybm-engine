"""Checks that leads are remembered after the program stops. Free: no Claude, no key."""

import stat

import pytest

from tests.test_engine import NOW, FakeBrain, form
from ybm.booking import PracticeCalendar
from ybm.config import load_business
from ybm.graph import build_graph, send
from ybm.handoff import PracticeAlerts
from ybm.memory import forget_lead, list_leads, open_memory


def say(path, lead, text, *forms, business="demo", brain=None):
    """One message in a fresh run: the file is opened, used and closed again."""
    business = load_business(business)
    with open_memory(path) as memory:
        calendar = PracticeCalendar(path.parent / "calendar.db")
        app = build_graph(business, brain or FakeBrain(*forms), memory, calendar,
                          PracticeAlerts(path.parent / "alerts.db"), lambda: NOW)
        return send(app, business, lead, text)


def leads(path, business="demo"):
    with open_memory(path) as memory:
        return list_leads(memory, load_business(business))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "leads.db"


def test_answers_survive_a_restart(path):
    say(path, "rahul", "need a site", form({"need": "site"}))
    say(path, "rahul", "in May", form({"timeline": "May"}))
    _, state = say(path, "rahul", "40k", form({"budget": "₹40k"}, fit="good_fit"))
    assert state["answers"] == {"need": "site", "timeline": "May", "budget": "₹40k"}
    assert state["decision"] == "good_fit"
    assert len(state["chat"]) == 6


def test_silence_after_handoff_survives_a_restart(path):
    say(path, "rahul", "I want a person", form(rule="human"))
    assert say(path, "rahul", "hello?")[0] is None  # reading it would crash the fake


def test_leads_and_businesses_stay_apart(path):
    say(path, "rahul", "a site", form({"need": "site"}))
    say(path, "priya", "a shop", form({"need": "shop"}))
    say(path, "rahul", "a new job", form({"goal": "new job"}), business="demo_coach")
    assert {name: s["answers"] for name, _, s in leads(path)} == {
        "rahul": {"need": "site"}, "priya": {"need": "shop"}}
    assert [s["answers"] for _, _, s in leads(path, "demo_coach")] == [{"goal": "new job"}]


def test_list_is_newest_first_with_the_latest_state(path):
    say(path, "rahul", "one", form({"need": "site"}))
    say(path, "priya", "two", form())
    say(path, "rahul", "three", form({"timeline": "May"}))
    found = leads(path)
    assert [name for name, _, _ in found] == ["rahul", "priya"]
    assert found[0][2]["answers"] == {"need": "site", "timeline": "May"}


def test_forgetting_one_lead_leaves_the_others(path):
    say(path, "rahul", "one", form({"need": "site"}))
    say(path, "priya", "two", form())
    with open_memory(path) as memory:
        forget_lead(memory, load_business("demo"), "rahul")
    assert [name for name, _, _ in leads(path)] == ["priya"]
    _, state = say(path, "rahul", "hi again", form())
    assert state["answers"] == {} and len(state["chat"]) == 2


class FailsOnce(FakeBrain):
    def __init__(self, fail_in, *forms):
        super().__init__(*forms)
        self.fail_in = fail_in

    def _maybe_fail(self, step):
        if self.fail_in == step:
            self.fail_in = None
            raise RuntimeError("Claude is down")

    def understand(self, state):
        self._maybe_fail("understand")
        return super().understand(state)

    def write_reply(self, state, next_question):
        self._maybe_fail("write_reply")
        return super().write_reply(state, next_question)


@pytest.mark.parametrize("step", ["understand", "write_reply"])
def test_resending_after_a_failure_does_not_save_the_message_twice(path, step):
    brain = FailsOnce(step, form({"need": "site"}))
    with pytest.raises(RuntimeError):
        say(path, "rahul", "a site", brain=brain)
    reply, state = say(path, "rahul", "a site", brain=brain)
    assert reply == "reply:ask"
    assert [t["who"] for t in state["chat"]] == ["lead", "agent"]


def test_a_different_message_after_a_failure_keeps_both(path):
    brain = FailsOnce("understand", form({"need": "site"}))
    with pytest.raises(RuntimeError):
        say(path, "rahul", "a site", brain=brain)
    _, state = say(path, "rahul", "are you there?", brain=brain)
    assert [t["text"] for t in state["chat"]] == ["a site", "are you there?", "reply:ask"]


def test_the_file_is_private(path):
    say(path, "rahul", "hi", form())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
