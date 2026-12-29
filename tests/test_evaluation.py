"""Checks labelling and scoring. Free: no Claude. It never plays the 30 real test chats."""

import pytest

import evaluation.labels as labels
from evaluate import play, report, score
from tests.test_engine import ALL, FakeBrain, form

CHATS = [{"id": f"x{i}", "business": "demo", "lead": [f"hello {i}"]} for i in range(3)]


def label(folder, name, *given):
    for chat, answer in zip(CHATS, given):
        labels.save_label(name, chat, answer, folder)


def test_the_30_chats_are_complete():
    chats = labels.load_chats()
    assert len({c["id"] for c in chats}) == len(chats) == 30
    assert all(set(c) == {"id", "business", "lead"} and c["lead"] for c in chats)  # no hint of an answer
    assert all(labels.fingerprint(c) for c in chats)


def test_two_people_must_finish_and_settle(tmp_path):
    state = lambda: labels.compare(CHATS, tmp_path)
    label(tmp_path, "aanya", "good_fit", "ask", "handoff")
    assert not state()["ready"]  # one person is not enough
    label(tmp_path, "bhanu", "good_fit", "not_fit")
    assert state()["left"] == {"aanya": [], "bhanu": ["x2"]} and not state()["ready"]
    label(tmp_path, "bhanu", "good_fit", "not_fit", "handoff")
    assert state()["differ"] == ["x1"] and state()["agreed"] == 2 and not state()["ready"]
    labels.save_label(labels.SETTLED, CHATS[1], "ask", tmp_path)
    assert state()["ready"] and state()["agreed"] == 2
    assert state()["final"] == {"x0": "good_fit", "x1": "ask", "x2": "handoff"}


def test_an_answer_does_not_survive_a_changed_chat(tmp_path):
    label(tmp_path, "aanya", "ask")
    changed = [{**CHATS[0], "lead": ["something else"]}]
    assert labels.load_labels("aanya", CHATS, tmp_path) == {"x0": "ask"}
    assert labels.load_labels("aanya", changed, tmp_path) == {}


def test_only_the_rules_that_matter_make_an_answer_old(monkeypatch):
    business, before = labels.load_business("demo"), labels.fingerprint(CHATS[0])
    monkeypatch.setattr(labels, "load_business", lambda _: business)
    business.booking.minutes = 45
    assert labels.fingerprint(CHATS[0]) == before
    business.faqs[0].answer = "Now ₹50,000"
    assert labels.fingerprint(CHATS[0]) != before


def test_play_and_booked_counts_as_good_fit():
    two = {**CHATS[0], "lead": ["40k", "1"]}
    ready, pick = form(ALL, fit="good_fit"), form(call="pick", number=1)
    assert play(two, FakeBrain(ready, pick))["decision"] == "good_fit"
    assert play(CHATS[0], FakeBrain(form(rule="human")))["decision"] == "handoff"
    assert play(CHATS[0], FakeBrain())["decision"] == "error"  # a crash is wrong, not lost


def test_score_and_report():
    final = {"x0": "good_fit", "x1": "not_fit", "x2": "handoff"}
    result = lambda i, d: {"id": i, "decision": d, "reason": "r", "lines": ["Lead: hi", "Agent: a\n\nb"]}
    results = [result("x0", "good_fit"), result("x1", "good_fit"), result("x2", "handoff"),
               result("x0", "good_fit"), result("x1", "not_fit"), result("x2", "error")]
    s = score(results, final)
    assert s["accuracy"] == pytest.approx(4 / 6) and s["always_right"] == 1 and s["wrong_calls"] == 1
    assert s["per_label"] == {"good_fit": (2, 2), "not_fit": (1, 2), "handoff": (1, 2)}
    assert set(s["wrong"]) == {"x1", "x2"}
    text = report(s, {"answers": {"aanya": {}, "bhanu": {}}, "agreed": 2, "final": final}, 2, "m")
    assert "Score: 67%" in text and "not reached" in text and "### x1" in text and "### x0" not in text
