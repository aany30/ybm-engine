"""Connect one ManyChat account (and so its Instagram account). Run it once.

    uv run connect.py

It asks for the ManyChat API key (hidden while you paste), checks it with ManyChat, makes a secret
for the way back, and saves both in .env. The steps inside ManyChat are in MANYCHAT_SETUP.md.
"""

import os
import secrets
import sys
from getpass import getpass
from pathlib import Path

from dotenv import load_dotenv, set_key

from ybm.manychat import API, ManyChat, ManyChatError

ENV_FILE = Path(__file__).parent / ".env"


def main() -> None:
    load_dotenv(ENV_FILE)
    print("The key is in ManyChat, under Settings > API.")
    key = getpass("ManyChat API key (hidden): ").strip()
    if not key.isascii() or not key:
        sys.exit("That is not a ManyChat key. Nothing was saved.")
    try:
        name = ManyChat(key, os.getenv("MANYCHAT_API", API)).account()
    except ManyChatError as e:
        sys.exit(f"{e}\nNothing was saved.")
    if input(f'This is the ManyChat account "{name}". Connect it? (yes/no): ').strip().lower() != "yes":
        sys.exit("Nothing was saved.")
    ENV_FILE.touch(mode=0o600)
    set_key(ENV_FILE, "MANYCHAT_API_KEY", key)
    set_key(ENV_FILE, "MANYCHAT_SECRET", os.getenv("MANYCHAT_SECRET") or secrets.token_urlsafe(24))
    print(f'Connected "{name}". The secret for ManyChat is MANYCHAT_SECRET in .env.\n'
          "Next: uv run server.py, then the steps in MANYCHAT_SETUP.md")


if __name__ == "__main__":
    main()
