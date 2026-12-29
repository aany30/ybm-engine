"""Everything that is particular to ManyChat, which stands between Instagram and our engine.

In: a ManyChat automation sends us each new message (its "External Request" step).
Out: we send the reply through ManyChat's API. The rest of the engine does not know about ManyChat.

Docs: api.manychat.com/swagger and manychat.github.io/dynamic_block_docs/channels
"""

import hmac
import uuid
from typing import NamedTuple

import httpx

API = "https://api.manychat.com"
MAX_BYTES = 1000  # Instagram's limit for one text message. A Hindi letter takes 3 bytes.
NO_TEXT = "[message without text sent; it cannot be opened here]"


class Message(NamedTuple):
    id: str        # made by us: ManyChat does not give messages an id
    lead: str      # ManyChat's contact id
    username: str  # the lead's Instagram name, if ManyChat knows it
    text: str


class ManyChatError(Exception):
    """permanent: trying again will not help (24 hours passed, wrong key, contact deleted...).
    unsure: the message may have arrived, but we got no answer."""

    def __init__(self, message: str, permanent: bool = False, unsure: bool = False):
        super().__init__(message)
        self.permanent, self.unsure = permanent, unsure


def is_ours(secret: str, given: str | None) -> bool:
    """Only our own ManyChat automation knows the secret."""
    return bool(secret) and hmac.compare_digest(secret.encode(), (given or "").encode())


def read_message(contact: dict) -> Message:
    """ManyChat's "Full Contact Data" as one message. ValueError if it is something else."""
    lead = str(contact.get("id") or "") if isinstance(contact, dict) else ""
    if not (lead.isascii() and lead.isdigit()):
        raise ValueError("No contact id")
    text = str(contact.get("last_input_text") or "").strip()
    username = str(contact.get("ig_username") or "").strip().lstrip("@")
    return Message(uuid.uuid4().hex, lead, username, text or NO_TEXT)


def split_text(text: str, limit: int = MAX_BYTES) -> list[str]:
    """Cut a long message into pieces Instagram accepts, at a line or word end where possible."""
    pieces, rest = [], text.strip()
    while len(rest.encode()) > limit:
        head = rest.encode()[:limit].decode(errors="ignore")
        cut = max(head.rfind("\n"), head.rfind(" "))
        if cut < len(head) // 2:
            cut = len(head)
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return pieces + [rest] if rest else pieces


class ManyChat:
    def __init__(self, key: str, base: str = API):
        self.base = base
        self.http = httpx.Client(timeout=20, headers={"Authorization": f"Bearer {key}"})

    def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            r = self.http.request(method, f"{self.base}/fb/{path}", **kwargs)
        except httpx.HTTPError as e:
            reached = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            raise ManyChatError(f"No answer from ManyChat ({type(e).__name__})", unsure=reached) from None
        try:
            data = r.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        if r.is_success and data.get("status") == "success":
            return data
        code = f" (code {data['code']})" if data.get("code") else ""
        raise ManyChatError(f"ManyChat said: {data.get('message') or f'HTTP {r.status_code}'}{code}",
                            permanent=r.status_code != 429 and r.status_code < 500 and bool(data),
                            unsure=not data and r.status_code != 429)

    def send(self, lead: str, text: str) -> None:
        self._call("POST", "sending/sendContent", json={"subscriber_id": int(lead), "data": {
            "version": "v2", "content": {"type": "instagram", "messages": [{"type": "text", "text": text}]}}})

    def account(self) -> str:
        """The name of the ManyChat account this key belongs to."""
        return str((self._call("GET", "page/getInfo").get("data") or {}).get("name") or "(no name)")
