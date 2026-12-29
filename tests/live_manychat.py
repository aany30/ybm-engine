"""The real server and real Claude with a stand-in ManyChat:  uv run tests/live_manychat.py

Works in a temporary copy, so your saved leads are not touched. Costs a little. Read the chats yourself.
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chat import need_key
from tests.fake_manychat import KEY, SECRET, FakeManyChat, contact


def main() -> None:
    need_key()
    fake = FakeManyChat()
    copy = Path(tempfile.mkdtemp()) / "engine"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".env", ".venv", "data", "__pycache__"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "MANYCHAT_API": fake.url, "MANYCHAT_API_KEY": KEY,
           "MANYCHAT_SECRET": SECRET}
    fake.webhook = f"http://127.0.0.1:{port}/manychat"

    def start():
        p = subprocess.Popen([sys.executable, "server.py"], cwd=copy, env=env)
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/health")
                return p
            except httpx.HTTPError:
                time.sleep(0.2)
        sys.exit("The server did not start")

    leads = {"priya": 101, "rahul": 102, "meena": 103}
    names = {str(n): name for name, n in leads.items()}

    def says(lead, text):
        print(f"  {lead}: {text or '(no text)'}  [{fake.post(contact(leads[lead], text, lead))}]")

    def inbox(*args):
        r = subprocess.run([sys.executable, "inbox.py", *args], cwd=copy, env=env, text=True, capture_output=True)
        print("  OWNER inbox.py", *args, "->", (r.stdout + r.stderr).strip())

    def wait_for(n, seconds=75):
        end = time.time() + seconds
        while len(fake.sent) < n and time.time() < end:
            time.sleep(0.3)
        return len(fake.sent)

    server, ok = start(), True
    try:
        print("\n1. Four small messages from one lead, others at the same time")
        for text in ("Hi", "bakery ke liye website chahiye", "4 pages, 2 mahine mein", "budget 40000"):
            says("priya", text)
        says("rahul", "")
        says("meena", "मुझे अपनी दुकान के लिए वेबसाइट चाहिए, कितना खर्च होगा और कितना समय लगेगा?")
        ok &= wait_for(3) == 3
        print("\n2. The server is killed right after a message arrives, then started again")
        offer = next(text for lead, text in fake.sent if names[lead] == "priya")
        second = next((line[3:] for line in offer.splitlines() if line.startswith("2. ")), "no offer")
        says("priya", "2")
        server.kill(); server.wait()
        server = start()
        ok &= wait_for(4) == 4 and second in fake.sent[-1][1]
        print("\n3. The owner takes one chat (--take) and answers another (--reply)")
        inbox("--take", "@meena")
        says("meena", "अच्छा, धन्यवाद")
        inbox("--reply", "@rahul", "Hi Rahul, Meera here from the studio. What did you send?")
        ok &= wait_for(5) == 5
        time.sleep(13)
        ok &= len(fake.sent) == 5
    finally:
        server.terminate(); server.wait(30)
    print("\nWhat each lead received:")
    for lead, text in fake.sent:
        print(f"\n[{names[lead]}] ({len(text.encode())} bytes)\n{text}")
    print(f"\n{'PASS' if ok else 'FAIL'}")
    sys.exit(not ok)


if __name__ == "__main__":
    main()
