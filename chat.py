"""Talk to the agent in the terminal, playing the lead.

    uv run chat.py               the demo business
    uv run chat.py demo_coach    another business, same engine
    uv run chat.py --lead rahul  play a lead called rahul

Chats are saved: stop, start again with the same lead name, and the agent remembers.
"""

import argparse
import os
import sys
from getpass import getpass
from pathlib import Path

import anthropic
from dotenv import load_dotenv, set_key

from ybm.booking import PracticeCalendar
from ybm.brain import BrainError, ClaudeBrain
from ybm.config import Business, ConfigError, load_business
from ybm.graph import build_graph, send
from ybm.handoff import PracticeAlerts
from ybm.memory import list_leads, open_memory

ENV_FILE = Path(__file__).parent / ".env"
LABEL = {
    "ask": "Still asking",
    "good_fit": "GOOD FIT -> offering call times",
    "booked": "CALL BOOKED",
    "not_fit": "NOT A FIT",
    "handoff": "HANDED OVER -> the human has a brief (uv run inbox.py)",
}


def need_key() -> None:
    load_dotenv(ENV_FILE)
    if os.getenv("ANTHROPIC_API_KEY"):
        return
    print("Paste your Claude API key and press Return. It stays hidden and is saved only in .env.")
    key = getpass("Key: ").strip()
    if not key:
        sys.exit("No key entered.")
    ENV_FILE.touch(mode=0o600)
    set_key(ENV_FILE, "ANTHROPIC_API_KEY", key)
    os.environ["ANTHROPIC_API_KEY"] = key


def show_past(state: dict) -> None:
    print("The agent remembers this lead. Last messages:")
    for turn in state["chat"][-4:]:
        print(f"  {turn['who']}: {turn['text']}")
    if state.get("decision") == "handoff":
        print("  [A human has this chat, so the agent stays silent. See: uv run inbox.py]")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Talk to the agent, playing the lead.")
    parser.add_argument("business", nargs="?", default="demo")
    parser.add_argument("--lead", default="terminal", help="the lead's name (default: terminal)")
    args = parser.parse_args()
    try:
        business = load_business(args.business)
    except ConfigError as e:
        sys.exit(str(e))
    need_key()
    brain = ClaudeBrain(business)
    with open_memory() as memory:
        app = build_graph(business, brain, memory, PracticeCalendar(), PracticeAlerts())
        print(f"\n{business.name}. Write as the lead '{args.lead}'. Type 'exit' to stop.\n")
        past = {lead_id: state for lead_id, _, state in list_leads(memory, business)}
        if past.get(args.lead, {}).get("chat"):
            show_past(past[args.lead])
        talk(app, business, args.lead)
    print(f"\nTokens used: {brain.tokens['input']} in, {brain.tokens['output']} out")


def talk(app, business: Business, lead_id: str) -> None:
    while True:
        try:
            text = input("Lead:  ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() == "exit":
            break
        if not text:
            continue
        try:
            reply, state = send(app, business, lead_id, text)
        except anthropic.AuthenticationError:
            sys.exit("Claude refused the API key. Fix ANTHROPIC_API_KEY in .env and try again.")
        except (anthropic.APIError, BrainError) as e:
            print(f"       [Claude could not answer: {e}. Send the message again.]\n")
            continue
        print(f"Agent: {reply}" if reply else "       [The agent is silent: a human has this chat.]")
        print(f"       [{LABEL[state['decision']]} | {state['reason']}]\n")


if __name__ == "__main__":
    main()
