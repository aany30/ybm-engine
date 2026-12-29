"""What the engine remembers about one lead."""

from operator import add
from typing import Annotated, Literal, TypedDict

Decision = Literal["ask", "good_fit", "booked", "not_fit", "handoff"]
# What just happened with call times, so the reply can say it.
Offer = Literal["first", "fits", "new", "closest", "taken", "unchanged"]


class Turn(TypedDict):
    who: Literal["lead", "agent", "human"]  # human: the business owner, writing personally
    text: str


class LeadState(TypedDict, total=False):
    chat: Annotated[list[Turn], add]  # new messages are added, old ones are kept
    username: str                     # the lead's Instagram name, if known
    last_message_id: str              # id of the last message we took in, so none is used twice
    answers: dict[str, str]           # question id -> what the lead said
    understanding: dict               # Claude's latest reading of the chat
    decision: Decision
    reason: str
    offered: list[str]                # call times shown to the lead, as ISO dates
    offer: Offer
    wish: dict[str, str]              # the days and times the lead asked for, behind that offer
    booking: str                      # the booked call time; missing or empty if there is none
    booked_at: str                    # when the lead booked it
    change_requested: bool            # wants to move or cancel it; reminders wait
    approved: bool                    # the human said this lead is a good fit
