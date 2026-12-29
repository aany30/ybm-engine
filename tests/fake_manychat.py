"""A stand-in for ManyChat on this computer, for tests. It never talks to the real one."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

KEY, SECRET = "test-key", "test-secret"


class FakeManyChat:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []   # (lead, text) that reached the lead
        self.fail: list[tuple[int, dict]] = []  # answers to give instead, one per send
        self.lose_answer = 0                    # deliver the message, but break the answer
        self.webhook = ""                       # our server's address
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                if self.headers.get("Authorization") == f"Bearer {KEY}":
                    return True
                self.answer(401, {"status": "error", "message": "Wrong token"})

            def do_GET(self):
                if self.allowed():
                    self.answer(200, {"status": "success", "data": {"id": 1, "name": "Demo Studio"}})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.allowed():
                    return
                if fake.fail:
                    return self.answer(*fake.fail.pop(0))
                content = data["data"]["content"]
                text = content["messages"][0]["text"]
                if (self.path != "/fb/sending/sendContent" or type(data["subscriber_id"]) is not int
                        or data["data"]["version"] != "v2" or content["type"] != "instagram"
                        or not 0 < len(text.encode()) <= 1000):
                    return self.answer(400, {"status": "error", "message": "Validation error"})
                fake.sent.append((str(data["subscriber_id"]), text))
                if fake.lose_answer:
                    fake.lose_answer -= 1
                    return self.connection.close()
                self.answer(200, {"status": "success"})

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def post(self, body, secret=SECRET) -> int:
        return httpx.post(self.webhook, json=body, headers={"X-YBM-Secret": secret}, timeout=10).status_code


def contact(lead, text, username="priya_bakes") -> dict:
    """ManyChat's Full Contact Data, with the fields we do not use left short."""
    return {"id": str(lead), "page_id": "1", "name": "Priya", "last_input_text": text,
            "ig_username": username, "ig_id": 6384638, "custom_fields": [], "tags": []}
