"""The program that connects the agent to Instagram, through ManyChat. It must keep running.

    uv run server.py

ManyChat sends each new message to /manychat. It is checked, saved and confirmed at once, because
ManyChat waits only about 10 seconds; the worker answers a little later through ManyChat's API.
Set up the account first with: uv run connect.py
"""

import json
import logging
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response

from ybm.booking import PracticeCalendar
from ybm.brain import ClaudeBrain
from ybm.config import ConfigError, load_business
from ybm.graph import build_graph
from ybm.handoff import PracticeAlerts
from ybm.mailroom import Mailroom
from ybm.manychat import API, ManyChat, is_ours, read_message
from ybm.memory import open_memory
from ybm.reminders import PracticeOutbox
from ybm.worker import Worker

NEEDED = ("ANTHROPIC_API_KEY", "MANYCHAT_API_KEY", "MANYCHAT_SECRET")
MAX_BODY = 2_000_000
log = logging.getLogger("ybm")


def make_app(mailroom: Mailroom, secret: str, lifespan=None) -> FastAPI:
    web = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @web.get("/health")
    def health():
        return {"ok": True}

    @web.post("/manychat")
    async def receive(request: Request):
        if not is_ours(secret, request.headers.get("X-YBM-Secret")):
            return Response(status_code=403)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return Response(status_code=413)
        try:
            message = read_message(json.loads(body))
        except (ValueError, RecursionError):
            log.warning("A request from ManyChat could not be read. Is its body Full Contact Data?")
            return Response(status_code=400)
        mailroom.add(message, time.time())
        return {"status": "received"}

    return web


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    log.setLevel(logging.INFO)
    load_dotenv(Path(__file__).parent / ".env")
    if missing := [name for name in NEEDED if not os.getenv(name)]:
        sys.exit(f"Missing in .env: {', '.join(missing)}. Run: uv run connect.py "
                 "(or uv run chat.py for the Claude key)")
    try:
        business = load_business(os.getenv("YBM_BUSINESS", "demo"))
    except ConfigError as e:
        sys.exit(str(e))
    mailroom, alerts, outbox = Mailroom(), PracticeAlerts(), PracticeOutbox()
    manychat = ManyChat(os.environ["MANYCHAT_API_KEY"], os.getenv("MANYCHAT_API", API))

    @asynccontextmanager
    async def lifespan(_):
        stop = threading.Event()
        with open_memory() as memory:
            engine = build_graph(business, ClaudeBrain(business), memory, PracticeCalendar(), alerts)
            worker = Worker(business, engine, mailroom, manychat, alerts, outbox, memory)
            thread = threading.Thread(target=worker.run, args=(stop,))
            thread.start()
            log.info("%s is ready for messages from ManyChat", business.name)
            yield
            stop.set()  # finish the replies already being written, then close
            thread.join()

    web = make_app(mailroom, os.environ["MANYCHAT_SECRET"], lifespan)
    uvicorn.run(web, host=os.getenv("YBM_HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")),
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
