"""See the leads the agent remembers.

    uv run leads.py                          every lead of the demo business
    uv run leads.py demo_coach               every lead of another business
    uv run leads.py demo --forget rahul      delete one lead: the chat, their call, the briefs and the emails
"""

import argparse
import sys

from ybm.booking import PracticeCalendar, say_time
from ybm.config import ConfigError, load_business
from ybm.handoff import PracticeAlerts
from ybm.mailroom import Mailroom
from ybm.memory import find_lead, forget_lead, list_leads, open_memory
from ybm.reminders import PracticeOutbox, lead_email


def main() -> None:
    parser = argparse.ArgumentParser(description="See the leads the agent remembers.")
    parser.add_argument("business", nargs="?", default="demo")
    parser.add_argument("--forget", metavar="LEAD", help="delete everything saved about this lead")
    args = parser.parse_args()
    try:
        business = load_business(args.business)
    except ConfigError as e:
        sys.exit(str(e))

    with open_memory() as memory:
        leads = list_leads(memory, business)
        if args.forget:
            lead_id = find_lead({lead_id: state for lead_id, _, state in leads}, args.forget)
            if lead_id is None:
                sys.exit(f"No saved lead called {args.forget} for {business.name}.")
            for store in (PracticeCalendar(), PracticeAlerts(), PracticeOutbox()):
                store.remove(business, lead_id)
            Mailroom().remove(lead_id)
            forget_lead(memory, business, lead_id)
            print(f"Deleted everything saved about {args.forget}.")
            return

    print(f"\n{business.name}: {len(leads)} saved lead(s)\n")
    for lead_id, when, state in leads:
        name = f"@{state['username']} ({lead_id})" if state.get("username") else lead_id
        print(f"{name}  |  {state.get('decision', 'no reply yet')}  |  {when:%d %b %Y, %H:%M}")
        for question_id, answer in state.get("answers", {}).items():
            print(f"    {question_id}: {answer}")
        if state.get("booking"):
            print(f"    call: {say_time(business, state['booking'])}")
        if email := lead_email(state):
            print(f"    email: {email}")
        if state.get("reason"):
            print(f"    why: {state['reason']}")
        print()


if __name__ == "__main__":
    main()
