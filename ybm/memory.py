"""Where the engine keeps every lead's chat, so nothing is lost when the program stops.

For now this is one private file on this computer. When the agent goes online, only
open_memory() changes (to Supabase); the rest of the engine stays the same.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver

from .config import Business
from .state import LeadState

MEMORY_FILE = Path(__file__).resolve().parent.parent / "data" / "leads.db"


def thread_id(business: Business, lead_id: str) -> str:
    """The name a chat is saved under. It keeps businesses and leads apart."""
    return f"{business.id}:{lead_id}"


@contextmanager
def open_memory(path: Path = MEMORY_FILE) -> Iterator[BaseCheckpointSaver]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)  # real people's chats: only this user may read them
    with SqliteSaver.from_conn_string(str(path)) as memory:
        yield memory


def list_leads(memory: BaseCheckpointSaver, business: Business) -> list[tuple[str, datetime, LeadState]]:
    """Every saved lead of one business as (lead id, last activity, state), newest first."""
    prefix = thread_id(business, "")
    latest = {}
    for saved in memory.list(None):
        thread = saved.config["configurable"]["thread_id"]
        if not thread.startswith(prefix):
            continue
        when = datetime.fromisoformat(saved.checkpoint["ts"]).astimezone()
        lead_id = thread.removeprefix(prefix)
        if lead_id not in latest or when > latest[lead_id][0]:
            latest[lead_id] = (when, saved.checkpoint["channel_values"])
    leads = [(lead_id, when, state) for lead_id, (when, state) in latest.items()]
    return sorted(leads, key=lambda lead: lead[1], reverse=True)


def find_lead(leads: dict[str, LeadState], name: str) -> str | None:
    """The id of a lead given by id or by @username."""
    if name in leads:
        return name
    wanted = name.lstrip("@").lower()
    found = [i for i, state in leads.items() if wanted and state.get("username", "").lower() == wanted]
    return found[0] if len(found) == 1 else None


def forget_lead(memory: BaseCheckpointSaver, business: Business, lead_id: str) -> None:
    """Delete everything saved about one lead."""
    memory.delete_thread(thread_id(business, lead_id))
