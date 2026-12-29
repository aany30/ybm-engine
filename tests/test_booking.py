"""Checks finding free times and booking calls. Free: no Claude, no key."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from tests.test_engine import ALL, NOW, form, run  # noqa: F401  (run is a fixture)
from ybm.booking import PracticeCalendar, free_times, pick_times, say_time
from ybm.config import load_business
from ybm.graph import send

DEMO = load_business("demo")  # Mon-Fri 11-1 and 3-6, Sat 11-1, 20 min calls, 10 min gap
READY = form(ALL, fit="good_fit")


def at(day, hour, minute=0):
    return NOW.replace(day=day, hour=hour, minute=minute)


def free(busy=(), now=NOW):
    return free_times(DEMO, list(busy), now)


@pytest.fixture
def calendar(tmp_path):
    return PracticeCalendar(tmp_path / "calendar.db")  # the same file the run fixture uses


def test_free_times_follow_opening_hours_and_notice():
    monday = [t for t in free() if t.day == 4]  # 9:00 now + 3 hours notice
    assert monday[0] == at(4, 12) and monday[-1] == at(4, 17, 30)
    assert at(4, 13) not in monday  # lunch
    assert not [t for t in free() if t.weekday() == 6]  # Sunday is closed
    assert max(free()) < NOW + timedelta(days=15)


def test_busy_time_and_the_gap_around_it_are_not_offered():
    times = free([(at(5, 15), at(5, 16))])
    assert not [t for t in times if at(5, 14, 30) < t < at(5, 16, 10)]
    assert at(5, 16, 30) in times


@pytest.mark.parametrize("wish, expected, fits", [
    ({}, [at(4, 12), at(5, 15), at(6, 17, 30)], True),  # three days, early to late
    ({"from_date": "2027-01-05", "to_date": "2027-01-05"}, [at(5, 11), at(5, 15), at(5, 17, 30)], True),
    ({"from_time": "17:00"}, [at(4, 17), at(5, 17), at(6, 17, 30)], True),
    ({"from_date": "2027-01-06", "to_date": "2027-01-06", "from_time": "16:00", "to_time": "16:00"},
     [at(6, 16)], True),
    ({"from_date": "2027-01-10", "to_date": "2027-01-10"}, [at(9, 11), at(9, 11, 30), at(9, 12)], False),  # Sunday -> Saturday
    ({"from_date": "2027-01-05", "to_date": "2027-01-05", "from_time": "20:00"},
     [at(5, 16, 30), at(5, 17), at(5, 17, 30)], False),
    ({"from_date": "nonsense", "from_time": "25:99"}, [at(4, 12), at(5, 15), at(6, 17, 30)], True),
])
def test_offered_times_follow_the_wish(wish, expected, fits):
    assert pick_times(free(), wish) == (expected, fits)


def test_nothing_free_gives_nothing():
    assert pick_times([], {"from_time": "17:00"}) == ([], False)


def test_offer_then_book(run, calendar):
    business, _, app = run(READY, form(call="pick", number=2), form())
    reply, state = send(app, business, "rahul", "40k")
    assert reply == ("reply:good_fit\n\n1. Mon 4 Jan, 12:00 PM IST\n2. Tue 5 Jan, 3:00 PM IST\n"
                     "3. Wed 6 Jan, 5:30 PM IST")
    assert state["offer"] == "first" and calendar.entries(DEMO) == []
    reply, state = send(app, business, "rahul", "the second one")
    assert state["decision"] == "booked"
    assert reply == "reply:booked\n\nTue 5 Jan, 3:00 PM IST (20 min)"
    assert calendar.entries(DEMO) == [("rahul", at(5, 15), at(5, 15, 20))]
    reply, state = send(app, business, "rahul", "thanks")
    assert (reply, state["decision"]) == ("reply:booked", "booked")
    assert len(calendar.entries(DEMO)) == 1


@pytest.mark.parametrize("choice", [
    form(call="pick", number=0), form(call="pick", number=9), form(call="none", number=1), form(fit="unsure")])
def test_an_unclear_choice_books_nothing_and_keeps_the_list(run, calendar, choice):
    business, _, app = run(READY, choice)
    _, before = send(app, business, "a", "40k")
    reply, after = send(app, business, "a", "yes")
    assert after["decision"] == "good_fit" and after["offer"] == "unchanged"
    assert after["offered"] == before["offered"] and reply == "reply:good_fit"
    assert calendar.entries(DEMO) == []


def test_no_booking_before_every_answer_is_in(run, calendar):
    business, _, app = run(form({"need": "site"}, fit="good_fit", call="pick", number=1))
    assert send(app, business, "a", "book 1")[1]["decision"] == "ask"
    assert calendar.entries(DEMO) == []


def test_a_time_taken_meanwhile_is_not_double_booked(run, calendar):
    business, _, app = run(READY, form(call="pick", number=1))
    _, first = send(app, business, "a", "40k")
    assert calendar.book(DEMO, "someone", datetime.fromisoformat(first["offered"][0]))
    _, state = send(app, business, "a", "1")
    assert state["decision"] == "good_fit" and state["offer"] == "taken"
    assert first["offered"][0] not in state["offered"] and "booking" not in state


def test_other_times(run):
    business, _, app = run(READY, form(call="other"), form(call="other", from_date="2027-01-10", to_date="2027-01-10"))
    _, first = send(app, business, "a", "40k")
    _, second = send(app, business, "a", "any other time?")
    assert second["offer"] == "new" and not set(first["offered"]) & set(second["offered"])
    _, third = send(app, business, "a", "Sunday?")
    assert third["offer"] == "closest" and len(third["offered"]) == 3


@pytest.mark.parametrize("change", [form(call="other"), form(call="pick", number=3)])
def test_changing_a_booked_call_goes_to_the_human(run, calendar, change):
    business, _, app = run(READY, form(call="pick", number=1), change)
    for text in ("40k", "1", "can we move it?"):
        _, state = send(app, business, "a", text)
    assert state["decision"] == "handoff"
    assert len(calendar.entries(DEMO)) == 1  # the human decides what happens to it


def test_question_outside_the_faqs_does_not_lose_the_booking(run):
    business, _, app = run(READY, form(call="pick", number=1, question="not_in_faqs"))
    send(app, business, "a", "40k")
    assert send(app, business, "a", "1, and do you do logos?")[1]["decision"] == "booked"


def test_a_full_calendar_goes_to_the_human(run, calendar):
    calendar.block(DEMO, NOW, NOW + timedelta(days=30))
    business, _, app = run(READY)
    _, state = send(app, business, "a", "40k")
    assert state["decision"] == "handoff" and "no free" in state["reason"]


def test_calendar_repeats_are_safe_and_leads_can_be_removed(calendar):
    assert calendar.book(DEMO, "a", at(5, 11)) and calendar.book(DEMO, "a", at(5, 11))
    assert not calendar.book(DEMO, "b", at(5, 11))
    assert not calendar.book(DEMO, "b", at(5, 11, 25))  # inside the 10 minute gap
    assert calendar.book(DEMO, "b", at(5, 11, 30))
    assert calendar.book(load_business("demo_coach"), "c", at(5, 11))  # another business
    calendar.remove(DEMO, "a")
    assert [lead for lead, _, _ in calendar.entries(DEMO)] == ["b"]


def test_many_leads_at_the_same_moment_get_one_booking(calendar):
    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(lambda i: calendar.book(DEMO, f"lead{i}", at(5, 11)), range(16)))
    assert sum(won) == 1 and len(calendar.entries(DEMO)) == 1


def test_noon_is_written_correctly():
    assert say_time(DEMO, at(5, 12)) == "Tue 5 Jan, 12:00 PM IST"


def test_a_new_wish_looks_in_the_calendar_even_if_claude_does_not_mark_it(run):
    evening = {"from_time": "17:00", "question": "call_time"}
    business, _, app = run(READY, form(**evening), form(**evening), form(from_time="17:00"))
    send(app, business, "a", "40k")
    _, state = send(app, business, "a", "after 5?")
    assert state["offer"] == "fits" and all("T17:" in t for t in state["offered"])
    for text in ("how long is the call?", "thanks"):  # the same wish again changes nothing
        _, again = send(app, business, "a", text)
        assert again["offer"] == "unchanged" and again["offered"] == state["offered"]
