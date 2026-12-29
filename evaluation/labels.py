"""The people's answers for the test chats: saving them, comparing them, settling differences."""

import hashlib
import json
from pathlib import Path

import yaml

from ybm.config import load_business

FOLDER = Path(__file__).resolve().parent
LABELS = {
    "good_fit": "good fit: offer a call",
    "not_fit": "not a fit: say so kindly",
    "handoff": "give it to the human",
    "ask": "keep talking: something is still to find out",
}
SETTLED = "_settled"  # where the answers you agreed on together are kept


def load_chats(path: Path = FOLDER / "chats.yaml") -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def fingerprint(chat: dict) -> str:
    """Changes if the chat or its business rules change, so an old answer is not reused."""
    rules = load_business(chat["business"]).model_dump(
        include={"about", "faqs", "questions", "fit_rules", "handoff_when"})
    return hashlib.sha256(json.dumps([chat["lead"], rules], sort_keys=True).encode()).hexdigest()[:12]


def load_labels(name: str, chats: list[dict], folder: Path = FOLDER / "labels") -> dict[str, str]:
    """chat id -> answer. Answers to chats that have changed since are left out."""
    path = folder / f"{name}.json"
    if not path.is_file():
        return {}
    saved = json.loads(path.read_text(encoding="utf-8"))
    return {c["id"]: saved[c["id"]]["label"] for c in chats
            if c["id"] in saved and saved[c["id"]]["for"] == fingerprint(c)}


def save_label(name: str, chat: dict, label: str, folder: Path = FOLDER / "labels") -> None:
    assert label in LABELS
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    saved[chat["id"]] = {"label": label, "for": fingerprint(chat)}
    path.write_text(json.dumps(saved, indent=1, sort_keys=True), encoding="utf-8")


def people(folder: Path = FOLDER / "labels") -> list[str]:
    return sorted(p.stem for p in folder.glob("*.json") if p.stem != SETTLED)


def compare(chats: list[dict], folder: Path = FOLDER / "labels") -> dict:
    """Put everyone's answers together."""
    answers = {name: load_labels(name, chats, folder) for name in people(folder)}
    settled = load_labels(SETTLED, chats, folder)
    left = {name: [c["id"] for c in chats if c["id"] not in given] for name, given in answers.items()}
    final, differ, agreed = {}, [], 0
    for chat in chats:
        given = {a[chat["id"]] for a in answers.values() if chat["id"] in a}
        if len(given) == 1:
            final[chat["id"]] = given.pop()
            agreed += 1
        elif chat["id"] in settled:
            final[chat["id"]] = settled[chat["id"]]
        elif given:
            differ.append(chat["id"])
    ready = len(answers) >= 2 and not any(left.values()) and not differ
    return {"answers": answers, "left": left, "final": final, "differ": differ,
            "agreed": agreed, "ready": ready}
