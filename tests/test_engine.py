"""Checks the rules with a stand-in for Claude, so these tests are free and need no key."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from ybm.booking import PracticeCalendar
from ybm.brain import Understanding, form_for
from ybm.config import ConfigError, load_business
from ybm.graph import build_graph, send
from ybm.handoff import PracticeAlerts

ALL = {"need": "bakery website", "timeline": "2 months", "budget": "₹40,000"}


# Monday morning, so the tests never depend on today's date.
NOW = datetime(2027, 1, 4, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def form(answers=None, fit="not_known_yet", question="none", rule="", call="none", number=0, **wish):
    return Understanding(
        answers=answers or {},
        latest_question="q", question_type=question, handoff_rule_id=rule, fit=fit, reason="because",
        call=call, picked_number=number,
        **{k: wish.get(k, "") for k in ("from_date", "to_date", "from_time", "to_time")},
    )


class FakeBrain:
    def __init__(self, *forms):
        self.forms, self.asked = list(forms), []

    def understand(self, state):
        return self.forms.pop(0)

    def write_reply(self, state, next_question):
        self.asked.append(next_question)
        return f"reply:{state['decision']}"


@pytest.fixture
def run(tmp_path):
    def start(*forms):
        business, brain = load_business("demo"), FakeBrain(*forms)
        calendar = PracticeCalendar(tmp_path / "calendar.db")
        return business, brain, build_graph(business, brain, InMemorySaver(), calendar,
                                            PracticeAlerts(tmp_path / "alerts.db"), lambda: NOW)
    return start


@pytest.mark.parametrize("understanding, expected", [
    (form(fit="good_fit"), "ask"),
    (form({"need": "site", "budget": "50k"}, fit="good_fit"), "ask"),
    (form({**ALL, "budget": "  "}, fit="good_fit"), "ask"),
    (form({"need": "site", "invented": "x"}, fit="unsure"), "ask"),
    (form(ALL, fit="good_fit"), "good_fit"),
    (form(ALL, fit="unsure"), "handoff"),
    (form(ALL, fit="not_known_yet"), "handoff"),
    (form({"need": "mobile app"}, fit="not_fit"), "not_fit"),
    (form(ALL, fit="good_fit", rule="discount"), "handoff"),
    (form(rule="complaint"), "handoff"),
    (form(ALL, fit="good_fit", question="not_in_faqs"), "handoff"),
    (form({"need": "app"}, fit="not_fit", question="not_in_faqs"), "not_fit"),
    (form(ALL, fit="not_fit", rule="human"), "handoff"),
    (form(question="about_fit", fit="unsure"), "ask"),
])
def test_decision(run, understanding, expected):
    business, _, app = run(understanding)
    reply, state = send(app, business, "a", "hello")
    assert state["decision"] == expected
    assert reply.startswith(f"reply:{expected}")


def test_answers_add_up_and_only_the_next_question_is_asked(run):
    business, brain, app = run(
        form({"need": "site"}), form({"timeline": "May"}), form({"budget": "₹40k"}, fit="good_fit"))
    for text in ("one", "two", "three"):
        _, state = send(app, business, "a", text)
    assert state["answers"] == {"need": "site", "timeline": "May", "budget": "₹40k"}
    assert state["decision"] == "good_fit"
    assert brain.asked == [business.questions[1].ask, business.questions[2].ask, None]
    assert len(state["chat"]) == 6


def test_agent_is_silent_after_handoff(run):
    business, brain, app = run(form(rule="human"))
    assert send(app, business, "a", "I want a person")[0] == "reply:handoff"
    reply, state = send(app, business, "a", "hello?")  # a second read would crash the fake
    assert reply is None
    assert [t["text"] for t in state["chat"]] == ["I want a person", "reply:handoff", "hello?"]


def test_two_leads_do_not_mix(run):
    business, _, app = run(form({"need": "bakery"}), form({"budget": "₹1 lakh"}))
    _, first = send(app, business, "a", "bakery site")
    _, second = send(app, business, "b", "1 lakh")
    assert first["answers"] == {"need": "bakery"}
    assert second["answers"] == {"budget": "₹1 lakh"}
    assert len(second["chat"]) == 2


@pytest.mark.parametrize("name", ["demo", "demo_coach"])
def test_business_files_load(name):
    assert load_business(name).questions


@pytest.mark.parametrize("old, new, message", [
    ("tone:", "tonne:", "tonne"),
    ("id: time\n", "id: price\n", "price is used more than once"),
    ("name: Demo Web Studio", "name: ''", "name"),
    ("faqs:", "faqs: [", "not valid YAML"),
    ("Asia/Kolkata", "India", "not a time zone"),
    ('sat: ["11:00-13:00"]', 'sat: ["13:00-11:00"]', "ends before it starts"),
    ('sat: ["11:00-13:00"]', 'sat: ["11 to 1"]', "should look like"),
    ("    sat:", "    saturday:", "is not a day"),
])
def test_mistakes_in_a_business_file_are_explained(tmp_path, old, new, message):
    from ybm.config import BUSINESS_DIR
    text = (BUSINESS_DIR / "demo.yaml").read_text(encoding="utf-8")
    assert old in text
    bad = tmp_path / "bad.yaml"
    bad.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_business(str(bad))


@pytest.mark.parametrize("name", ["demo", "demo_coach"])
def test_the_form_has_a_required_box_for_every_question(name):
    business = load_business(name)
    schema = form_for(business).model_json_schema()
    boxes = schema["$defs"]["Answers"]
    assert boxes["required"] == list(boxes["properties"]) == [q.id for q in business.questions]
    assert "answers" in schema["required"]


def test_unknown_business_lists_the_available_ones():
    with pytest.raises(ConfigError, match="demo_coach"):
        load_business("nope")
