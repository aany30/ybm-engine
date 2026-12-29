"""Say what the agent should do in each of the 30 test chats, before seeing what it does.

    uv run label.py aanya       your own answers (stop any time; it continues where you left off)
    uv run label.py bhanu       the second person, without looking at the first one's answers
    uv run label.py --settle    after both are done: agree on the chats where you differ
"""

import argparse
import re
import sys

from evaluation.labels import LABELS, SETTLED, compare, load_chats, load_labels, save_label
from ybm.config import load_business

KEYS = {"g": "good_fit", "n": "not_fit", "h": "handoff", "k": "ask"}


def show_rules(business) -> None:
    print(f"\n{'=' * 70}\n{business.name}: {business.about}")
    print("\nThe agent knows only these facts:")
    for faq in business.faqs:
        print(f"  - {faq.question} {faq.answer}")
    print("It must find out:")
    for question in business.questions:
        print(f"  - {question.ask}")
    print("Good fit, if all are true:\n  - " + "\n  - ".join(business.fit_rules.good_fit))
    print("Not a fit, if any is true:\n  - " + "\n  - ".join(business.fit_rules.not_fit))
    print("Always to the human:\n  - " + "\n  - ".join(r.when for r in business.handoff_when))
    print("Also to the human: a question the facts do not answer, or a fit the rules do not settle.")
    print("=" * 70)


def ask(chat: dict, note: str = "") -> str | None:
    print(f"\n[{chat['id']}] {load_business(chat['business']).name}\n")
    for text in chat["lead"]:
        print(f"  Lead: {text}")
    print(f"\n{note}After the last message, what should the agent do?")
    for key, label in KEYS.items():
        print(f"  {key} = {LABELS[label]}")
    while True:
        try:
            key = input("Your answer (q = stop for now): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        if key == "q":
            return None
        if key in KEYS:
            return KEYS[key]
        print("Type g, n, h, k or q.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Label the test chats.")
    parser.add_argument("name", nargs="?", help="your name, e.g. aanya")
    parser.add_argument("--settle", action="store_true", help="agree on the chats where you differ")
    args = parser.parse_args()
    chats = load_chats()
    state = compare(chats)

    if args.settle:
        if len(state["answers"]) < 2 or any(state["left"].values()):
            sys.exit("Both people must finish their own answers first.")
        todo, name = [c for c in chats if c["id"] in state["differ"]], SETTLED
    elif args.name and re.fullmatch(r"[a-z]+", args.name.lower()):
        name = args.name.lower()
        done = load_labels(name, chats)
        todo = [c for c in chats if c["id"] not in done]
    else:
        sys.exit("Write your name (letters only), like this: uv run label.py aanya")

    todo.sort(key=lambda c: c["business"])  # one business at a time, so the rules stay in mind
    shown = None
    for i, chat in enumerate(todo, 1):
        if chat["business"] != shown:
            show_rules(load_business(chat["business"]))
            shown = chat["business"]
        note = "" if not args.settle else "".join(
            f"{who} said: {LABELS[given[chat['id']]]}\n" for who, given in state["answers"].items())
        print(f"\n({i} of {len(todo)})", end="")
        label = ask(chat, note)
        if label is None:
            print(f"\nSaved. {len(todo) - i + 1} left. Run the same command to continue.")
            return
        save_label(name, chat, label)

    state = compare(chats)
    print("\nAll done, thank you.")
    if state["ready"]:
        print("Everything is ready. Next: uv run evaluate.py")
    elif len(state["answers"]) < 2 or any(state["left"].values()):
        print("Next: the other person runs uv run label.py with their own name.")
    else:
        print(f"You differ on {len(state['differ'])} chat(s). Next: uv run label.py --settle")


if __name__ == "__main__":
    main()
