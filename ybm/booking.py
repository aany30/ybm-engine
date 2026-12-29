"""Finds free call times and books calls.

The rules (opening hours, notice, gaps) are plain code. PracticeCalendar is a private file on
this computer; Google Calendar will later replace it with the same three functions: busy, book
and remove.
"""

import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from .config import DAYS, Business

CALENDAR_FILE = Path(__file__).resolve().parent.parent / "data" / "calendar.db"
OFFER = 3  # how many times to show a lead at once

Period = tuple[datetime, datetime]


class Calendar(Protocol):
    def busy(self, business: Business) -> list[Period]: ...
    def book(self, business: Business, lead_id: str, start: datetime) -> bool: ...
    def remove(self, business: Business, lead_id: str) -> None: ...


def now_in(business: Business) -> datetime:
    return datetime.now(ZoneInfo(business.booking.timezone))


def say_time(business: Business, start: datetime | str) -> str:
    """Thu 31 Dec, 4:00 PM IST. Takes a time or a saved ISO date."""
    if isinstance(start, str):
        start = datetime.fromisoformat(start)
    start = start.astimezone(ZoneInfo(business.booking.timezone))
    return f"{start:%a} {start.day} {start:%b}, {start.hour % 12 or 12}:{start:%M %p %Z}"


def free_times(business: Business, busy: list[Period], now: datetime) -> list[datetime]:
    """Every time a call could start, soonest first."""
    b = business.booking
    zone = ZoneInfo(b.timezone)
    length, gap = timedelta(minutes=b.minutes), timedelta(minutes=b.gap_minutes)
    earliest = now + timedelta(hours=b.notice_hours)
    free = []
    for offset in range(b.days_ahead + 1):
        day = now.astimezone(zone).date() + timedelta(days=offset)
        for opens, closes in b.hours_on(DAYS[day.weekday()]):
            start = datetime.combine(day, opens, zone)
            while start + length <= datetime.combine(day, closes, zone):
                clash = any(start < e + gap and s < start + length + gap for s, e in busy)
                if start >= earliest and not clash:
                    free.append(start)
                start += length + gap
    return free


def _read(kind, text: str):
    """A date or time written by Claude, or None if it is empty or wrong."""
    try:
        return kind.fromisoformat(text) if text else None
    except ValueError:
        return None


def _outside(value: int, low: int | None, high: int | None) -> int:
    """How far a value is from a range. 0 means inside it."""
    if low is not None and value < low:
        return low - value
    if high is not None and value > high:
        return value - high
    return 0


def pick_times(free: list[datetime], wish: dict) -> tuple[list[datetime], bool]:
    """Choose up to 3 times to offer. False means nothing fitted the wish: these are the closest."""
    days = [d.toordinal() if d else None
            for d in (_read(date, wish.get(k, "")) for k in ("from_date", "to_date"))]
    minutes = [t.hour * 60 + t.minute if t else None
               for t in (_read(time, wish.get(k, "")) for k in ("from_time", "to_time"))]

    def distance(t: datetime) -> tuple[int, int]:
        far_days = _outside(t.toordinal(), *days)
        far_minutes = _outside(t.hour * 60 + t.minute, *minutes)
        # With no day in mind, the time of day matters most.
        return (far_days, far_minutes) if any(days) else (far_minutes, far_days)

    fitting = [t for t in free if distance(t) == (0, 0)]
    if not fitting:
        return sorted(sorted(free, key=distance)[:OFFER]), False

    by_day: dict[date, list[datetime]] = {}
    for t in fitting:
        by_day.setdefault(t.date(), []).append(t)
    if len(by_day) >= OFFER:  # three days: one early, one midday, one late
        groups = list(by_day.values())[:OFFER]
        return [g[i * (len(g) - 1) // (OFFER - 1)] for i, g in enumerate(groups)], True
    if len(fitting) <= OFFER:
        return fitting, True
    return [fitting[i * (len(fitting) - 1) // (OFFER - 1)] for i in range(OFFER)], True


class PracticeCalendar:
    def __init__(self, path: Path = CALENDAR_FILE):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS calls "
                       "(business TEXT, lead TEXT, start INTEGER, end INTEGER)")

    def _open(self):
        # isolation_level=None: each statement is saved at once, unless we BEGIN ourselves.
        return closing(sqlite3.connect(self.path, timeout=10, isolation_level=None))

    def entries(self, business: Business) -> list[tuple[str, datetime, datetime]]:
        """Everything in the calendar as (lead id, start, end). An empty lead id is a busy block."""
        zone = ZoneInfo(business.booking.timezone)
        with self._open() as db:
            rows = db.execute("SELECT lead, start, end FROM calls WHERE business = ? ORDER BY start",
                              (business.id,)).fetchall()
        return [(lead, datetime.fromtimestamp(s, zone), datetime.fromtimestamp(e, zone))
                for lead, s, e in rows]

    def busy(self, business: Business) -> list[Period]:
        return [(start, end) for _, start, end in self.entries(business)]

    def book(self, business: Business, lead_id: str, start: datetime) -> bool:
        """Book the call. False if someone else took the time first."""
        b = business.booking
        s, gap = int(start.timestamp()), b.gap_minutes * 60
        e = s + b.minutes * 60
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")  # two leads cannot check and book at the same moment
            clash = db.execute(
                "SELECT lead, start FROM calls WHERE business = ? AND start < ? AND end > ?",
                (business.id, e + gap, s - gap)).fetchall()
            if not clash:
                db.execute("INSERT INTO calls VALUES (?, ?, ?, ?)", (business.id, lead_id, s, e))
            db.execute("COMMIT")
        return not clash or clash == [(lead_id, s)]  # already theirs: a repeat after a failure

    def block(self, business: Business, start: datetime, end: datetime) -> None:
        """Mark time as busy, as if the human had another meeting."""
        with self._open() as db:
            db.execute("INSERT INTO calls VALUES (?, '', ?, ?)",
                       (business.id, int(start.timestamp()), int(end.timestamp())))

    def remove(self, business: Business, lead_id: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM calls WHERE business = ? AND lead = ?", (business.id, lead_id))
