"""Send the call reminders that are due.

    uv run remind.py                               check once, and show what comes next
    uv run remind.py --watch                       keep checking every minute
    uv run remind.py --preview "2027-01-04 15:00"  show what would go out at that time; sends nothing

For now "sending" saves the email on this computer. No real email leaves it.
"""

import argparse
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ybm.booking import now_in, say_time
from ybm.config import ConfigError, load_business
from ybm.memory import list_leads, open_memory
from ybm.reminders import (PracticeOutbox, due_reminder, key_for, lead_email, reminder_times,
                           send_due, write_reminder)


def show_email(lead_id: str, email) -> None:
    print(f"\n--- {lead_id}\nTo: {email.to}\nSubject: {email.subject}\n\n{email.body}\n---")


def main() -> None:
    parser = argparse.ArgumentParser(description="Send the call reminders that are due.")
    parser.add_argument("business", nargs="?", default="demo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--watch", action="store_true", help="keep checking every minute")
    mode.add_argument("--preview", metavar="TIME", help="show what would go out then; sends nothing")
    args = parser.parse_args()
    try:
        business = load_business(args.business)
    except ConfigError as e:
        sys.exit(str(e))
    outbox = PracticeOutbox()

    with open_memory() as memory:
        if args.preview:
            try:
                now = datetime.fromisoformat(args.preview).replace(
                    tzinfo=ZoneInfo(business.booking.timezone))
            except ValueError:
                sys.exit('Write it like this: --preview "2027-01-04 15:00"')
            found = 0
            for lead_id, _, state in list_leads(memory, business):
                if due_reminder(business, state, now, outbox.sent(business, lead_id)) is not None:
                    show_email(lead_id, write_reminder(business, state))
                    found += 1
            print(f"\nPreview for {say_time(business, now)}: {found} reminder(s). Nothing was sent.")
            return

        while True:
            leads = list_leads(memory, business)
            for lead_id, email in send_due(business, leads, outbox, now_in(business)):
                show_email(lead_id, email)
                print("Saved in the practice outbox (no real email was sent).")
            if not args.watch:
                break
            try:
                time.sleep(60)
            except KeyboardInterrupt:
                return
    show_next(business, leads, outbox)


def show_next(business, leads, outbox) -> None:
    print(f"\n{business.name}: upcoming reminders\n")
    now, lines = now_in(business), []
    for lead_id, _, state in leads:
        call = state.get("booking")
        if not call or datetime.fromisoformat(call) <= now:
            continue
        if not lead_email(state):
            lines.append(f"  {lead_id}: no email address, so no reminder")
        elif state.get("change_requested"):
            lines.append(f"  {lead_id}: on hold, the lead asked to change the call")
        else:
            sent = outbox.sent(business, lead_id)
            for hours, when in reminder_times(business, state).items():
                if when > now and key_for(state, hours) not in sent:
                    lines.append(f"  {lead_id}: {say_time(business, when)} to {lead_email(state)}")
    print("\n".join(lines) or "  none")
    print()


if __name__ == "__main__":
    main()
