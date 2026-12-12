"""Exercises the real (non-mock) agent loop with a fake Responses API client: tools drive menu/HQ state."""
import json
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import app.agent as agent
from app import dinners
from app.main import app
from app.settings import settings


class FakeStream:
    def __init__(self, events):
        self.events = events

    def __aiter__(self):
        async def g():
            for e in self.events:
                yield e
        return g()


def fc(name, args, cid):
    return NS(type="response.output_item.done", item=NS(type="function_call", name=name, arguments=json.dumps(args), call_id=cid))


def text(t):
    return NS(type="response.output_text.delta", delta=t)


class FakeClient:
    """Chef Santa: set meta -> ask chef -> final text. Chef: set_course + final text."""
    def __init__(self):
        self.responses = self

    async def create(self, **kw):
        last = kw["input"][-1]
        is_chef = "Pick four courses" in kw["instructions"]
        if is_chef:
            if last.get("type") == "function_call_output":
                return FakeStream([text("Main is set.")])
            return FakeStream([fc("set_course", {"course": "main", "dish": "Stew", "minutes": 40, "cost": 7.0}, "c1")])
        if last.get("type") == "function_call_output" and "chef" in last["output"]:
            return FakeStream([text("Menu is cooking. "), text("Hang tight.")])
        if last.get("type") == "function_call_output":
            return FakeStream([fc("ask_bot", {"bot_id": "chef", "question": "plan a main"}, "c3")])
        return FakeStream([fc("set_menu_meta", {"guests": ["Ann"], "budget": 50, "serve_time": "7 PM"}, "c2")])


def test_real_loop_with_fake_client(monkeypatch):
    monkeypatch.setattr(agent, "client", lambda: FakeClient())
    settings.mock_llm = False
    try:
        c = TestClient(app)
        did = c.post("/dinners").json()["id"]
        assert c.post(f"/dinners/{did}/messages?wait=true", json={"content": "go"}).status_code == 202
        s = c.get(f"/dinners/{did}").json()
        assert s["menu"]["guests"] == ["Ann"] and s["menu"]["budget"] == 50
        main = next(x for x in s["menu"]["courses"] if x["course"] == "main")
        assert main["dish"] == "Stew" and s["menu"]["total"] == 7.0 and s["menu"]["remaining"] == 43.0
        # ask_bot handoff produced an HQ entry (chef answered without post_to_hq -> backend posts its answer)
        assert any(h["bot"] == "chef" and "Main is set." in h["text"] for h in s["hq"])
        assert s["chat"][-1]["author"] == "Chef Santa" and s["chat"][-1]["text"] == "Menu is cooking. Hang tight."
        evs = c.get(f"/dinners/{did}/events?after=0&follow=false").text
        assert "event: done" in evs and "event: menu.updated" in evs and "event: error" not in evs
        assert any(i.get("type") == "function_call_output" for i in dinners.load_items(did))
    finally:
        settings.mock_llm = True
