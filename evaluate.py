"""Run the agent on the 30 labelled chats and score it against the people's answers.

    uv run evaluate.py               3 rounds (Claude's answers vary a little, so one is not enough)
    uv run evaluate.py --rounds 1    a quick look

Needs both people's labels first. Uses real Claude and costs a little.
The report is saved in evaluation/results/.
"""

import argparse
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from chat import need_key
from evaluation.labels import FOLDER, LABELS, compare, load_chats
from ybm.booking import PracticeCalendar
from ybm.brain import ClaudeBrain
from ybm.config import load_business
from ybm.graph import build_graph, send
from ybm.handoff import PracticeAlerts

TARGET = 0.85


def play(chat: dict, brain=None) -> dict:
    """One whole chat with a fresh agent and an empty calendar."""
    business = load_business(chat["business"])
    brain = brain or ClaudeBrain(business)
    lines, decision, reason = [], "error", ""
    try:
        with tempfile.TemporaryDirectory() as folder:
            app = build_graph(business, brain, InMemorySaver(),
                              PracticeCalendar(Path(folder) / "calendar.db"),
                              PracticeAlerts(Path(folder) / "alerts.db"))
            for text in chat["lead"]:
                reply, state = send(app, business, "test", text)
                lines += [f"Lead: {text}", f"Agent: {reply or '[silent: a human has this chat]'}"]
            decision, reason = state["decision"], state["reason"]
    except Exception as e:  # one broken chat must not lose the other results; it counts as wrong
        reason = f"{type(e).__name__}: {e}"
    if decision == "booked":  # only a good fit can be booked
        decision = "good_fit"
    return {"id": chat["id"], "decision": decision, "reason": reason, "lines": lines,
            "tokens": getattr(brain, "tokens", {"input": 0, "output": 0})}


def score(results: list[dict], final: dict[str, str]) -> dict:
    """results holds one entry per chat per round."""
    by_chat: dict[str, list[dict]] = {}
    for r in results:
        by_chat.setdefault(r["id"], []).append(r)
    right = {i: sum(r["decision"] == final[i] for r in rs) for i, rs in by_chat.items()}
    per_label = {}
    for label in LABELS:
        ids = [i for i in by_chat if final[i] == label]
        if ids:
            per_label[label] = (sum(right[i] for i in ids), sum(len(by_chat[i]) for i in ids))
    return {
        "accuracy": sum(right.values()) / len(results),
        "right": sum(right.values()), "total": len(results),
        "always_right": sum(right[i] == len(rs) for i, rs in by_chat.items()), "chats": len(by_chat),
        "per_label": per_label,
        # The costliest mistake: a call offered to someone the people would not have offered one.
        "wrong_calls": sum(r["decision"] == "good_fit" != final[r["id"]] for r in results),
        "wrong": {i: rs for i, rs in by_chat.items() if right[i] < len(rs)},
    }


def report(s: dict, labels: dict, rounds: int, model: str) -> str:
    n = s["chats"]
    lines = [
        "# Agent test report", "",
        f"{datetime.now():%d %b %Y, %H:%M}. Model: {model}. {n} chats, {rounds} round(s).", "",
        f"**Score: {s['accuracy']:.0%}** ({s['right']} of {s['total']} decisions match the people's). "
        f"Target {TARGET:.0%}: **{'reached' if s['accuracy'] >= TARGET else 'not reached'}**.", "",
        f"- Right in every round: {s['always_right']} of {n} chats",
        f"- Calls offered to someone who should not get one: {s['wrong_calls']} of {s['total']}",
        f"- {' and '.join(x.title() for x in labels['answers'])} gave the same answer on "
        f"{labels['agreed']} of {n} chats before discussing the rest", "",
        "| What the people decided | Agent agreed |", "|---|---|",
    ]
    lines += [f"| {LABELS[label]} | {a} of {b} |" for label, (a, b) in s["per_label"].items()]
    lines += ["", f"{n} chats is a small test, and the leads are made up. Real leads may differ.", "",
              "## Where the agent differed", ""]
    if not s["wrong"]:
        lines.append("Nowhere.")
    for chat_id, rs in sorted(s["wrong"].items()):
        want = labels["final"][chat_id]
        got = ", ".join(f"{LABELS.get(d, d)} ({k}x)" for d, k in Counter(r["decision"] for r in rs).items())
        bad = next(r for r in rs if r["decision"] != want)
        lines += [f"### {chat_id}", f"- People: {LABELS[want]}", f"- Agent: {got}",
                  f"- Its reason: {bad['reason']}", ""]
        lines += [f"> {line}".replace("\n", "\n> ") + "\n>" for line in bad["lines"]] + [""]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the agent on the labelled chats.")
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 11), metavar="1-10")
    args = parser.parse_args()
    chats = load_chats()
    labels = compare(chats)
    if not labels["ready"]:
        for name, left in labels["left"].items():
            print(f"{name}: {len(chats) - len(left)} of {len(chats)} labelled")
        if len(labels["answers"]) >= 2 and not any(labels["left"].values()):
            sys.exit(f"{len(labels['differ'])} chat(s) to settle first: uv run label.py --settle")
        sys.exit("Two people must label all the chats first: uv run label.py YOUR_NAME")
    need_key()
    print(f"Running {len(chats)} chats x {args.rounds}. This takes about a minute.")
    with ThreadPoolExecutor(16) as pool:
        results = list(pool.map(play, chats * args.rounds))
    model = ClaudeBrain(load_business("demo")).llm.model
    text = report(score(results, labels["final"]), labels, args.rounds, model)
    folder = FOLDER / "results"
    folder.mkdir(exist_ok=True)
    path = folder / f"{datetime.now():%Y-%m-%d_%H%M%S}.md"
    path.write_text(text, encoding="utf-8")
    print("\n" + text.split("## Where")[0])
    if model == "claude-haiku-5-5":  # $0.10 in, $0.50 out per million tokens
        cost = sum(r["tokens"]["input"] * 0.10 + r["tokens"]["output"] * 0.50 for r in results) / 1e6
        print(f"Cost: about ${cost:.3f}")
    print(f"Full report, with every chat that went wrong: evaluation/results/{path.name}")


if __name__ == "__main__":
    main()
