"""See the practice calendar.

    uv run calls.py                                      booked calls of the demo business
    uv run calls.py demo --busy "2027-01-04 15:00" 60    block 60 minutes, as if in a meeting
"""

import argparse
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ybm.booking import PracticeCalendar, say_time
from ybm.config import ConfigError, load_business


def main() -> None:
    parser = argparse.ArgumentParser(description="See the practice calendar.")
    parser.add_argument("business", nargs="?", default="demo")
    parser.add_argument("--busy", nargs=2, metavar=("START", "MINUTES"), help="block some time")
    args = parser.parse_args()
    try:
        business = load_business(args.business)
    except ConfigError as e:
        sys.exit(str(e))
    calendar = PracticeCalendar()

    if args.busy:
        try:
            start = datetime.fromisoformat(args.busy[0]).replace(
                tzinfo=ZoneInfo(business.booking.timezone))
            minutes = int(args.busy[1])
        except ValueError:
            sys.exit('Write it like this: --busy "2027-01-04 15:00" 60')
        if minutes < 1:
            sys.exit("Minutes must be 1 or more.")
        calendar.block(business, start, start + timedelta(minutes=minutes))

    entries = calendar.entries(business)
    print(f"\n{business.name}: {len(entries)} calendar entr{'y' if len(entries) == 1 else 'ies'}\n")
    for lead_id, start, end in entries:
        minutes = int((end - start).total_seconds() // 60)
        print(f"  {say_time(business, start)}  ({minutes} min)  {'call with ' + lead_id if lead_id else 'busy'}")
    print()


if __name__ == "__main__":
    main()
