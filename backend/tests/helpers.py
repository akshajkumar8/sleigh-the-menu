import json
import time

from app import agentmail
from app.settings import settings


def parse_sse(text):
    out = []
    for block in text.strip().split("\n\n"):
        ev = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in ev:
            out.append((int(ev["id"]), ev["event"], json.loads(ev["data"])))
    return out


def wait_until(fn, secs=10):
    end = time.time() + secs
    while time.time() < end:
        value = fn()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


def enable_agentmail_mock(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", True)
    monkeypatch.setattr(settings, "agentmail_api_key", None)
    monkeypatch.setattr(settings, "agentmail_inbox_id", None)
    monkeypatch.setattr(settings, "agentmail_username", "chefsanta")
    monkeypatch.setattr(settings, "mock_llm", True)
    agentmail.reset_mock()
