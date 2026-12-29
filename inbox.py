"""The human's inbox: chats the agent has handed over.

    uv run inbox.py                                 chats waiting for you
    uv run inbox.py --reply priya "Your message"    answer the lead yourself
    uv run inbox.py --take priya                    silence the agent, then answer in the Instagram app
    uv run inbox.py --give-back priya               let the agent answer again
    uv run inbox.py --good-fit priya                same, and the agent offers a call
    uv run inbox.py --cancel-call priya             free the lead's booked time

For an Instagram lead you can also write @username. ManyChat does not tell us when you answer in the
Instagram app, so use --take first, or the agent may answer too.

Add another business's name to use its inbox: uv run inbox.py demo_coach
"""

import argparse
import sys
import time

from ybm.booking import PracticeCalendar
from ybm.config import ConfigError, load_business
from ybm.graph import build_graph
from ybm.handoff import PracticeAlerts, cancel_call, give_back, human_reply, take_over
from ybm.mailroom import Mailroom
from ybm.manychat import split_text
from ybm.memory import find_lead, list_leads, open_memory


def main() -> None:
    parser = argparse.ArgumentParser(description="Chats the agent has handed to you.")
    parser.add_argument("business", nargs="?", default="demo")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--reply", nargs=2, metavar=("LEAD", "TEXT"), help="answer the lead yourself")
    action.add_argument("--take", metavar="LEAD", help="silence the agent; you answer in the Instagram app")
    action.add_argument("--give-back", metavar="LEAD", help="let the agent answer again")
    action.add_argument("--good-fit", metavar="LEAD", help="give back, and let the agent offer a call")
    action.add_argument("--cancel-call", metavar="LEAD", help="free the lead's booked time")
    args = parser.parse_args()
    try:
        business = load_business(args.business)
    except ConfigError as e:
        sys.exit(str(e))
    calendar, alerts, mailroom = PracticeCalendar(), PracticeAlerts(), Mailroom()

    with open_memory() as memory:
        app = build_graph(business, None, memory, calendar, alerts)  # no Claude needed here
        leads = {lead_id: state for lead_id, _, state in list_leads(memory, business)}

        def find(name: str) -> str:
            if (lead_id := find_lead(leads, name)) is None:
                sys.exit(f"No saved lead called {name} for {business.name}.")
            return lead_id

        if args.reply:
            lead_id, text = find(args.reply[0]), args.reply[1].strip()
            if not text:
                sys.exit("The message is empty.")
            human_reply(app, business, lead_id, text)
            if mailroom.knows(lead_id):  # an Instagram lead: the running server sends it
                mailroom.stop(lead_id)
                mailroom.queue(lead_id, split_text(text), time.time())
                print("server.py will now send it on Instagram, through ManyChat.")
            print(f"Saved in {lead_id}'s chat. The agent stays silent until you give the chat back.")
        elif args.take:
            lead_id = find(args.take)
            take_over(app, business, lead_id, [], "The human is handling this chat")
            mailroom.stop(lead_id)
            print(f"The agent is silent in {lead_id}'s chat. Answer in the Instagram app.")
        elif name := args.give_back or args.good_fit:
            lead_id = find(name)
            if leads[lead_id].get("decision") != "handoff":
                sys.exit(f"The agent already has {lead_id}'s chat.")
            give_back(app, business, lead_id, good_fit=bool(args.good_fit))
            print(f"The agent will answer {lead_id}'s next message.")
        elif args.cancel_call:
            lead_id = find(args.cancel_call)
            if not leads[lead_id].get("booking"):
                sys.exit(f"{lead_id} has no booked call.")
            cancel_call(app, business, calendar, lead_id)
            print(f"{lead_id}'s call is cancelled and the time is free. The lead is not told: "
                  "use --reply for that.")
        else:
            show(business, alerts, leads)


def show(business, alerts: PracticeAlerts, leads: dict) -> None:
    waiting = {lead_id: s for lead_id, s in leads.items() if s.get("decision") == "handoff"}
    print(f"\n{business.name}: {len(waiting)} chat(s) with you\n")
    for lead_id, state in waiting.items():
        briefs = alerts.briefs(business, lead_id)
        print("-" * 60)
        print(briefs[-1] if briefs else f"{lead_id}: you joined this chat yourself")
        new = []
        for turn in reversed(state["chat"]):
            if turn["who"] != "lead":
                break
            new.insert(0, turn["text"])
        print("\nNew since then:" if new else "\nNo new messages since then.")
        for text in new:
            print(f"  Lead: {text}")
        print()


if __name__ == "__main__":
    main()
