"""The LangGraph flow. It runs once for every message a lead sends:

    message -> understand (Claude) -> decide (code) -> reply (Claude)
                                          |               ^
                                          +-> calendar ---+    only for a good fit
                                          +-> alert ------+    only for a handoff

After a handoff the agent stays silent, so it never talks over the human.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from .booking import Calendar, free_times, now_in, pick_times, say_time
from .brain import Understanding
from .config import Business
from .handoff import Alerts, write_brief
from .memory import thread_id
from .reminders import find_email, reminder_times
from .state import Decision, LeadState


WANTS_CHANGE = "Wants to change or cancel the booked call"


class Brain(Protocol):
    def understand(self, state: LeadState) -> Understanding: ...
    def write_reply(self, state: LeadState, next_question: str | None) -> str: ...


def missing_questions(business: Business, answers: dict[str, str]) -> list:
    return [q for q in business.questions if not answers.get(q.id)]


def picked_time(understanding: dict, offered: list[str]) -> str | None:
    """The offered time the lead chose, if they chose one that was really offered."""
    number = understanding["picked_number"]
    if understanding["call"] == "pick" and 1 <= number <= len(offered):
        return offered[number - 1]
    return None


def decide(business: Business, state: LeadState) -> tuple[Decision, str]:
    """Choose what happens next. Claude suggests; these rules have the last word."""
    u, missing = state["understanding"], missing_questions(business, state["answers"])
    offered, booking = state.get("offered", []), state.get("booking")
    approved = state.get("approved", False)
    picked = picked_time(u, offered)
    if u["handoff_rule_id"]:
        return "handoff", f"Handoff rule: {u['handoff_rule_id']}"
    if booking and (u["call"] == "other" or (picked and picked != booking)):
        return "handoff", WANTS_CHANGE
    if u["fit"] == "not_fit" and not booking and not approved:
        return "not_fit", u["reason"]
    if u["question_type"] == "not_in_faqs" and not picked:
        return "handoff", f"Not in the FAQs: {u['latest_question']}"
    if booking:
        return "booked", f"Call booked: {say_time(business, booking)}"
    if approved:
        return "good_fit", "The human said this is a good fit"
    if missing:  # never a good fit until every question is answered
        return "ask", "Still to find out: " + ", ".join(q.id for q in missing)
    if u["fit"] == "good_fit" or offered:  # once times are offered, the fit is settled
        return "good_fit", u["reason"]
    return "handoff", f"Unsure: {u['reason']}"


def build_graph(
    business: Business,
    brain: Brain,
    memory: BaseCheckpointSaver,
    calendar: Calendar,
    alerts: Alerts,
    clock: Callable[[], datetime] | None = None,
):
    question_ids = {q.id for q in business.questions}
    clock = clock or (lambda: now_in(business))

    def lead_of(config: RunnableConfig) -> str:
        return config["configurable"]["thread_id"].removeprefix(thread_id(business, ""))

    def understand_node(state: LeadState) -> dict:
        u = brain.understand(state)
        new = {
            question_id: answer.strip()
            for question_id, answer in u.answers.items()
            if question_id in question_ids and answer.strip()
        }
        return {
            "understanding": u.model_dump(),
            "answers": {**state.get("answers", {}), **new},
        }

    def decide_node(state: LeadState) -> dict:
        decision, reason = decide(business, state)
        return {"decision": decision, "reason": reason, "change_requested": reason == WANTS_CHANGE}

    def calendar_node(state: LeadState, config: RunnableConfig) -> dict:
        u, offered = state["understanding"], state.get("offered", [])
        picked = picked_time(u, offered)
        if picked:
            start = datetime.fromisoformat(picked)
            in_time = start >= clock() + timedelta(hours=business.booking.notice_hours)
            if in_time and calendar.book(business, lead_of(config), start):
                return {"booking": picked, "booked_at": clock().isoformat(), "decision": "booked",
                        "reason": f"Call booked: {say_time(business, start)}"}

        free = free_times(business, calendar.busy(business), clock())
        wish = {k: u[k] for k in ("from_date", "to_date", "from_time", "to_time")}
        # Claude does not always mark "after 5?" as wanting another time, so a new wish counts too.
        new_wish = u["question_type"] == "call_time" and any(wish.values()) and wish != state.get("wish")
        wants_other = u["call"] == "other" or new_wish
        still_free = {t.isoformat() for t in free} & set(offered)
        if still_free and not picked and not wants_other:
            return {"offer": "unchanged"}

        if u["call"] == "other" and not any(wish.values()):  # "any other time?": show new ones
            free = [t for t in free if t.isoformat() not in offered] or free
        times, fits_wish = pick_times(free, wish)
        if not times:
            return {"decision": "handoff", "reason": "Good fit, but no free call times"}
        if picked or (offered and not still_free):
            offer = "taken"
        elif not fits_wish:
            offer = "closest"
        else:
            offer = "first" if not offered else "fits" if any(wish.values()) else "new"
        return {"offered": [t.isoformat() for t in times], "offer": offer, "wish": wish}

    def alert_node(state: LeadState, config: RunnableConfig) -> dict:
        # Before the reply, so the human is told even if Claude then fails to answer the lead.
        lead_id = lead_of(config)
        alerts.send(business, lead_id, len(state["chat"]), write_brief(business, lead_id, state))
        return {}

    def reply_node(state: LeadState) -> dict:
        missing = missing_questions(business, state["answers"])
        text = brain.write_reply(state, missing[0].ask if missing else None)
        # Code writes the days and times, so Claude can never get one wrong.
        if state["decision"] == "good_fit" and state["offer"] != "unchanged":
            times = [say_time(business, t) for t in state["offered"]]
            text += "\n\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(times, 1))
        elif state["decision"] == "booked" and state["understanding"]["call"] == "pick":
            when = say_time(business, state["booking"])
            text += f"\n\n{when} ({business.booking.minutes} min)"
        email = find_email(state["chat"][-1]["text"])
        if state["decision"] == "booked" and email and reminder_times(business, state):
            text += f"\n\nReminder: {email}"  # shown back, so the lead can spot a typing mistake
        return {"chat": [{"who": "agent", "text": text}]}

    def human_has_taken_over(state: LeadState) -> str:
        return END if state.get("decision") == "handoff" else "understand"

    def after_decide(state: LeadState) -> str:
        return {"good_fit": "calendar", "handoff": "alert"}.get(state["decision"], "reply")

    def after_calendar(state: LeadState) -> str:
        return "alert" if state["decision"] == "handoff" else "reply"  # no free times left

    graph = StateGraph(LeadState)
    graph.add_node("understand", understand_node)
    graph.add_node("decide", decide_node)
    graph.add_node("calendar", calendar_node)
    graph.add_node("alert", alert_node)
    graph.add_node("reply", reply_node)
    graph.add_conditional_edges(START, human_has_taken_over, ["understand", END])
    graph.add_edge("understand", "decide")
    graph.add_conditional_edges("decide", after_decide, ["calendar", "alert", "reply"])
    graph.add_conditional_edges("calendar", after_calendar, ["alert", "reply"])
    graph.add_edge("alert", "reply")
    graph.add_edge("reply", END)
    return graph.compile(checkpointer=memory)


def send(
    app, business: Business, lead_id: str, text: str, message_id: str = "", username: str = ""
) -> tuple[str | None, LeadState]:
    """Give the engine one message from a lead. The reply is None if a human has taken over.

    With a message_id, giving the same message again is safe: it is never saved or acted on twice.
    """
    config = {"configurable": {"thread_id": thread_id(business, lead_id)}}
    saved = app.get_state(config)
    message = {"who": "lead", "text": text}
    if message_id:
        seen = saved.values.get("last_message_id") == message_id
    else:  # in the terminal: Claude failed after this message was saved, and it is sent again
        seen = bool(saved.next) and saved.values["chat"][-1] == message
    if not seen:
        new = {"chat": [message], "last_message_id": message_id}
        state = app.invoke({**new, "username": username} if username else new, config)
    elif saved.next:
        state = app.invoke(None, config)  # finish what was started
    else:
        state = saved.values
    last = state["chat"][-1]
    return (last["text"] if last["who"] == "agent" else None), state
