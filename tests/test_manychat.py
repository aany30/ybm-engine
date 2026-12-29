"""Checks the ManyChat side against a stand-in. Free: no Claude, no key, no real ManyChat."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from server import make_app
from tests.fake_manychat import KEY, SECRET, FakeManyChat, contact
from tests.test_engine import ALL, NOW, FakeBrain, form
from ybm.booking import PracticeCalendar
from ybm.config import load_business
from ybm.graph import build_graph
from ybm.handoff import PracticeAlerts, give_back, take_over
from ybm.mailroom import LONGEST, QUIET, SAME, Mailroom
from ybm.manychat import NO_TEXT, ManyChat, ManyChatError, read_message, split_text
from ybm.memory import list_leads, open_memory
from ybm.reminders import PracticeOutbox
from ybm.worker import ENGINE_TRIES, SEND_TRIES, Worker

DEMO = load_business("demo")
NOTICE = "You are chatting with our AI assistant.\n\n"


class World:
    """A worker with a clock we move by hand, a stand-in ManyChat, and files in a test folder."""

    def __init__(self, folder, memory, brain):
        self.now = 1_000_000.0
        self.folder, self.memory = folder, memory
        self.fake = FakeManyChat()
        self.restart(brain)

    def restart(self, brain):
        self.brain, self.mail = brain, Mailroom(self.folder / "messages.db")
        self.alerts = PracticeAlerts(self.folder / "alerts.db")
        self.app = build_graph(DEMO, brain, self.memory, PracticeCalendar(self.folder / "calendar.db"),
                               self.alerts, lambda: NOW)
        self.worker = Worker(DEMO, self.app, self.mail, ManyChat(KEY, self.fake.url), self.alerts,
                             PracticeOutbox(self.folder / "outbox.db"), self.memory, lambda: self.now)

    def says(self, text, lead="111", username="priya_bakes"):
        self.mail.add(read_message(contact(lead, text, username)), self.now)

    def takes(self, lead="111"):  # what inbox.py --take does
        take_over(self.app, DEMO, lead, [], "The human is handling this chat")
        self.mail.stop(lead)

    def wait(self, seconds=QUIET):
        self.now += seconds
        self.worker.step()

    def state(self, lead="111"):
        return {i: s for i, _, s in list_leads(self.memory, DEMO)}[lead]

    @property
    def sent(self):
        return [text for _, text in self.fake.sent]


@pytest.fixture
def world(tmp_path):
    with open_memory(tmp_path / "leads.db") as memory:
        yield lambda *forms, brain=None: World(tmp_path, memory, brain or FakeBrain(*forms))


# --- the web address ManyChat calls

@pytest.fixture
def web(tmp_path):
    mail = Mailroom(tmp_path / "messages.db")
    return TestClient(make_app(mail, SECRET)), mail


def test_only_our_manychat_is_accepted(web):
    client, mail = web
    for bad in ({}, {"X-YBM-Secret": ""}, {"X-YBM-Secret": "guess"}):
        assert client.post("/manychat", json=contact(111, "hi"), headers=bad).status_code == 403
    assert not mail.knows("111")
    assert client.post("/manychat", json=contact(111, "hi"), headers={"X-YBM-Secret": SECRET}).status_code == 200
    assert mail.knows("111") and client.get("/health").status_code == 200


def test_without_a_secret_nobody_gets_in(tmp_path):
    client = TestClient(make_app(Mailroom(tmp_path / "m.db"), ""))
    assert client.post("/manychat", json=contact(111, "hi"), headers={"X-YBM-Secret": ""}).status_code == 403


@pytest.mark.parametrize("body", [b"not json", b"[]", b'"x"', b"{}", b'{"id": "../x", "last_input_text": "hi"}',
                                  b"\xff\xfe", b"[" * 100_000])
def test_an_unreadable_request_does_not_break_anything(web, body):
    assert web[0].post("/manychat", content=body, headers={"X-YBM-Secret": SECRET}).status_code == 400


def test_a_huge_request_is_refused(web):
    assert web[0].post("/manychat", content=b"x" * 2_100_000, headers={"X-YBM-Secret": SECRET}).status_code == 413


# --- reading and cutting messages

def test_reading_a_message():
    m = read_message(contact(111, " hi ", "@priya"))
    assert (m.lead, m.username, m.text) == ("111", "priya", "hi")
    assert read_message({"id": 5, "last_input_text": None, "ig_username": None})[1:] == ("5", "", NO_TEXT)


@pytest.mark.parametrize("text", ["short", "word " * 700, "नमस्ते दुनिया " * 90, "x" * 2500, "😀" * 600])
def test_split_text(text):
    pieces = split_text(text)
    assert all(0 < len(p.encode()) <= 1000 for p in pieces)
    assert "".join("".join(pieces).split()) == "".join(text.split())


# --- the whole way

def test_small_pieces_get_one_answer(world):
    w = world(form({"need": "site"}))
    for text in ("hi", "I need", "a website"):
        w.says(text)
        w.wait(QUIET - 1)
        assert w.sent == []
    w.wait(1)
    assert w.sent == [NOTICE + "reply:ask"]
    assert w.state()["chat"][0]["text"] == "hi\nI need\na website"
    assert w.state()["username"] == "priya_bakes"


def test_nobody_waits_longer_than_the_limit(world):
    w = world(form())
    for _ in range(LONGEST // 5 + 1):
        w.says("typing...")
        w.wait(5)
    assert len(w.sent) == 1


def test_the_same_message_twice_is_answered_once(world):
    w = world(form(), form())
    w.says("hi"); w.wait()
    w.says("hi"); w.wait()
    assert len(w.sent) == 1
    w.now += SAME
    w.says("hi"); w.wait()  # much later it is the lead who says it again
    assert len(w.sent) == 2


def test_ai_notice_only_at_the_start(world):
    w = world(form(), form())
    w.says("hi"); w.wait()
    w.says("next"); w.wait()
    assert w.sent == [NOTICE + "reply:ask", "reply:ask"]


def test_the_owner_can_take_a_chat(world):
    w = world(form(), form())
    w.says("hi"); w.wait()
    w.takes()
    w.says("oh hello"); w.wait()
    assert len(w.sent) == 1 and w.state()["decision"] == "handoff"
    give_back(w.app, DEMO, "111")
    w.says("hello?"); w.wait()
    assert len(w.sent) == 2


def test_the_owner_takes_the_chat_while_the_agent_writes(world):
    class Slow(FakeBrain):
        def write_reply(self, state, next_question):
            w.mail.stop("111")
            return super().write_reply(state, next_question)
    w = world(brain=Slow(form()))
    w.says("hi"); w.wait()
    assert w.sent == [] and w.state()["decision"] == "handoff"


def test_taking_a_chat_drops_a_waiting_reply_but_not_the_owners(world):
    w = world(form())
    w.fake.fail = [(500, {"status": "error"})]
    w.says("hi"); w.wait()
    w.takes()
    w.mail.queue("111", ["Hello, Meera here"], w.now); w.wait(60)
    assert w.sent == ["Hello, Meera here"]


def test_leads_do_not_mix(world):
    w = world(form(), form())
    w.says("hi", lead="111"); w.says("hey", lead="222"); w.wait()
    assert sorted(lead for lead, _ in w.fake.sent) == ["111", "222"]


# --- when things go wrong

class Broken(FakeBrain):
    def __init__(self, times, *forms):
        super().__init__(*forms)
        self.times = times

    def write_reply(self, state, next_question):
        if self.times:
            self.times -= 1
            raise RuntimeError("Claude is down")
        return super().write_reply(state, next_question)


def test_claude_down_for_a_moment(world):
    w = world(brain=Broken(2, form()))
    w.says("hi"); w.wait()
    assert w.sent == []
    for _ in range(4):
        w.wait(60)
    assert w.sent == [NOTICE + "reply:ask"] and len(w.state()["chat"]) == 2


def test_claude_down_for_long_tells_the_human(world):
    w = world(brain=Broken(99, form()))
    w.says("hi"); w.wait()
    for _ in range(ENGINE_TRIES + 3):
        w.wait(700)
    assert w.sent == [] and w.state()["decision"] == "handoff" and len(w.state()["chat"]) == 1
    brief, = w.alerts.briefs(DEMO, "111")
    assert "technical problem" in brief and "@priya_bakes" in brief


def test_program_stopped_before_sending(world, monkeypatch):
    w = world(form(ALL, fit="good_fit"))
    monkeypatch.setattr(w.mail, "finish", lambda *a: (_ for _ in ()).throw(SystemExit))
    w.says("40k")
    with pytest.raises(SystemExit):
        w.wait()  # the engine has answered, but nothing was written down here
    w.restart(FakeBrain())  # reading the message again would crash this one
    w.wait()
    assert len(w.sent) == 1 and "1. Mon 4 Jan" in w.sent[0] and len(w.state()["chat"]) == 2


def test_manychat_down_for_a_moment(world):
    w = world(form())
    w.fake.fail = [(500, {"status": "error"}), (429, {}), (503, {"status": "error"})]
    w.says("hi"); w.wait()
    for _ in range(5):
        w.wait(60)
    assert len(w.sent) == 1


@pytest.mark.parametrize("lost, sent, decision", [(1, 2, "ask"), (9, 2, "handoff")])
def test_a_lost_answer_is_tried_only_once_more(world, lost, sent, decision):
    w = world(form())
    w.fake.lose_answer = lost
    w.says("hi"); w.wait()
    for _ in range(6):
        w.wait(700)
    assert len(w.sent) == sent and w.state()["decision"] == decision


@pytest.mark.parametrize("answers", [
    [(400, {"status": "error", "message": "last interaction was over 24h ago", "code": 3011})],
    [(200, {"status": "error", "message": "no"})], [(500, {"status": "error"})] * SEND_TRIES])
def test_a_message_that_cannot_be_sent_tells_the_human(world, answers):
    w = world(form())
    w.fake.fail = list(answers)
    w.says("hi"); w.wait()
    for _ in range(SEND_TRIES + 2):
        w.wait(700)
    assert w.sent == [] and w.fake.fail == [] and w.state()["decision"] == "handoff"
    assert "could not be delivered" in w.alerts.briefs(DEMO, "111")[0]


def test_errors_never_show_the_key():
    for base in ("http://127.0.0.1:1", FakeManyChat().url):
        with pytest.raises(ManyChatError) as e:
            ManyChat("very-secret-value", base).account()
        assert "very-secret-value" not in str(e.value) and e.value.__cause__ is None


# --- housekeeping

def test_forget_and_clean(world):
    w = world(form(), form())
    w.says("hi"); w.says("hi", lead="222"); w.wait()
    w.mail.remove("111")
    assert not w.mail.knows("111") and w.mail.knows("222")
    w.now += 8 * 86400
    w.mail.clean(w.now)
    with sqlite3.connect(w.mail.path) as db:
        assert [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("incoming", "batches", "outgoing")] == [0, 0, 0]


def test_many_leads_at_once(world):
    w = world(*[form() for _ in range(30)])
    for i in range(30):
        w.says("hi", lead=str(500 + i))
    w.now += QUIET
    with ThreadPoolExecutor(8) as pool:
        for _ in range(3):  # the worker looks again while leads are still being handled
            w.worker.step(pool.submit)
    assert sorted(lead for lead, _ in w.fake.sent) == sorted(str(500 + i) for i in range(30))
