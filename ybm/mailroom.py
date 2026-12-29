"""The safe place between ManyChat and the engine.

Every message is written to a private file before anything else happens. So if the program stops,
Claude is down or ManyChat sends the same message twice, nothing is lost and nothing is answered twice.

    incoming message -> batch (messages sent close together) -> engine -> outgoing message
"""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from .manychat import Message

MAILROOM_FILE = Path(__file__).resolve().parent.parent / "data" / "messages.db"
QUIET = 8       # seconds without a new message before we answer: people write in small pieces
SAME = 15       # the same text again within this time is ManyChat repeating itself, not the lead
LONGEST = 40    # but never keep a lead waiting longer than this
KEEP = 7 * 86400  # finished messages are deleted here after a week (the chat itself is in leads.db)


class Batch(NamedTuple):
    id: str
    lead: str
    tries: int


class Out(NamedTuple):
    n: int
    lead: str
    text: str
    tries: int


def wait_after(tries: int) -> int:
    return min(600, 5 * 2 ** tries)


class Mailroom:
    def __init__(self, path: Path = MAILROOM_FILE):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600)
        with self._open() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS incoming (
                    n INTEGER PRIMARY KEY, id TEXT UNIQUE, lead TEXT, text TEXT,
                    at REAL, batch TEXT);
                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY, lead TEXT, at REAL, tries INTEGER DEFAULT 0,
                    next REAL DEFAULT 0, status TEXT DEFAULT 'open');
                CREATE TABLE IF NOT EXISTS outgoing (
                    n INTEGER PRIMARY KEY, key TEXT UNIQUE, lead TEXT, text TEXT, at REAL,
                    tries INTEGER DEFAULT 0, next REAL DEFAULT 0, status TEXT DEFAULT 'waiting');
                CREATE TABLE IF NOT EXISTS leads (
                    lead TEXT PRIMARY KEY, username TEXT, taken INTEGER DEFAULT 0);""")

    def _open(self):
        return closing(sqlite3.connect(self.path, timeout=10, isolation_level=None))

    # --- in

    def add(self, message: Message, now: float) -> None:
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO incoming (id, lead, text, at) SELECT ?,?,?,? WHERE NOT EXISTS "
                       "(SELECT 1 FROM incoming WHERE lead = ? AND text = ? AND at > ?)",
                       (message.id, message.lead, message.text, now, message.lead, message.text, now - SAME))
            db.execute("INSERT INTO leads (lead, username) VALUES (?,?) ON CONFLICT (lead) DO UPDATE SET username = "
                       "excluded.username WHERE excluded.username != ''", (message.lead, message.username))
            db.execute("COMMIT")

    def make_batches(self, now: float) -> None:
        """Group each lead's messages once they have stopped writing for a moment."""
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            ready = db.execute("""
                SELECT lead, MAX(n) FROM incoming i WHERE batch IS NULL
                AND NOT EXISTS (SELECT 1 FROM batches b WHERE b.lead = i.lead AND b.status = 'open')
                AND NOT EXISTS (SELECT 1 FROM outgoing o WHERE o.lead = i.lead AND o.status = 'waiting')
                GROUP BY lead HAVING MAX(at) <= ? OR MIN(at) <= ?""",
                               (now - QUIET, now - LONGEST)).fetchall()
            for lead, last in ready:
                (batch,) = db.execute("SELECT id FROM incoming WHERE n = ?", (last,)).fetchone()
                db.execute("INSERT INTO batches (id, lead, at) VALUES (?,?,?)", (batch, lead, now))
                db.execute("UPDATE incoming SET batch = ? WHERE lead = ? AND batch IS NULL", (batch, lead))
            db.execute("COMMIT")

    def leads_with_work(self, now: float) -> list[str]:
        with self._open() as db:
            return [lead for (lead,) in db.execute(
                "SELECT lead FROM batches WHERE status = 'open' AND next <= ? UNION "
                "SELECT lead FROM outgoing WHERE status = 'waiting' AND next <= ?", (now, now))]

    def open_batch(self, lead: str, now: float) -> Batch | None:
        with self._open() as db:
            row = db.execute("SELECT id, lead, tries FROM batches WHERE lead = ? AND status = 'open' "
                             "AND next <= ?", (lead, now)).fetchone()
        return Batch(*row) if row else None

    def text(self, batch: Batch) -> str:
        with self._open() as db:
            return "\n".join(text for (text,) in db.execute(
                "SELECT text FROM incoming WHERE batch = ? ORDER BY n", (batch.id,)))

    def finish(self, batch: Batch, replies: list[str], now: float) -> None:
        """Close the batch and queue the replies, in one step."""
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE batches SET status = 'done' WHERE id = ?", (batch.id,))
            for i, text in enumerate(replies):
                db.execute("INSERT OR IGNORE INTO outgoing (key, lead, text, at) VALUES (?,?,?,?)",
                           (f"{batch.id}:{i}", batch.lead, text, now))
            db.execute("COMMIT")

    def batch_failed(self, batch: Batch, now: float, give_up: bool) -> None:
        with self._open() as db:
            db.execute("UPDATE batches SET tries = tries + 1, next = ?, status = ? WHERE id = ?",
                       (now + wait_after(batch.tries), "failed" if give_up else "open", batch.id))

    # --- out

    def queue(self, lead: str, texts: list[str], now: float) -> None:
        """Messages the human wrote in the inbox."""
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            for text in texts:
                db.execute("INSERT INTO outgoing (lead, text, at) VALUES (?,?,?)", (lead, text, now))
            db.execute("COMMIT")

    def stop(self, lead: str) -> None:
        """The human took this chat: drop the agent's replies that have not gone out yet."""
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE outgoing SET status = 'stopped' WHERE lead = ? AND status = 'waiting' "
                       "AND key IS NOT NULL", (lead,))
            db.execute("UPDATE leads SET taken = taken + 1 WHERE lead = ?", (lead,))
            db.execute("COMMIT")

    def taken(self, lead: str) -> int:
        """How often the human took this chat. If it changes while the agent writes, the human wins."""
        with self._open() as db:
            row = db.execute("SELECT taken FROM leads WHERE lead = ?", (lead,)).fetchone()
        return row[0] if row else 0

    def next_out(self, lead: str, now: float) -> Out | None:
        """The oldest unsent message, so a lead always gets them in order."""
        with self._open() as db:
            row = db.execute("SELECT n, lead, text, tries, next FROM outgoing WHERE lead = ? AND "
                             "status = 'waiting' ORDER BY n LIMIT 1", (lead,)).fetchone()
        return Out(*row[:4]) if row and row[4] <= now else None

    def trying(self, out: Out) -> None:
        with self._open() as db:
            db.execute("UPDATE outgoing SET tries = tries + 1 WHERE n = ?", (out.n,))

    def sent(self, out: Out) -> None:
        with self._open() as db:
            db.execute("UPDATE outgoing SET status = 'sent' WHERE n = ?", (out.n,))

    def out_failed(self, out: Out, now: float, give_up: bool) -> None:
        with self._open() as db:
            if give_up:  # later pieces make no sense without this one
                db.execute("UPDATE outgoing SET status = 'failed' WHERE lead = ? AND status = 'waiting'",
                           (out.lead,))
            else:
                db.execute("UPDATE outgoing SET next = ? WHERE n = ?", (now + wait_after(out.tries), out.n))

    # --- leads and housekeeping

    def knows(self, lead: str) -> bool:
        with self._open() as db:
            return db.execute("SELECT 1 FROM leads WHERE lead = ?", (lead,)).fetchone() is not None

    def username(self, lead: str) -> str:
        with self._open() as db:
            row = db.execute("SELECT username FROM leads WHERE lead = ?", (lead,)).fetchone()
        return row[0] if row else ""

    def remove(self, lead: str) -> None:
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("incoming", "batches", "outgoing", "leads"):
                db.execute(f"DELETE FROM {table} WHERE lead = ?", (lead,))
            db.execute("COMMIT")

    def clean(self, now: float) -> None:
        old = now - KEEP
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM incoming WHERE at < ? AND batch IN "
                       "(SELECT id FROM batches WHERE status != 'open')", (old,))
            db.execute("DELETE FROM batches WHERE at < ? AND status != 'open'", (old,))
            db.execute("DELETE FROM outgoing WHERE at < ? AND status != 'waiting'", (old,))
            db.execute("COMMIT")
