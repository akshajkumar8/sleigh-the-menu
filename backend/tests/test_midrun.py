import asyncio
import json
import threading
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import app.agent as agent
from app import dinners
from app.main import app
from app.runner import MID_RUN_PREFIX
from app.settings import settings
from tests.helpers import wait_until


class FakeStream:
    def __init__(self, events):
        self.events = events

    def __aiter__(self):
        async def generate():
            for event in self.events:
                yield event

        return generate()


def function_call(name, args, call_id):
    return NS(
        type="response.output_item.done",
        item=NS(type="function_call", name=name, arguments=json.dumps(args), call_id=call_id),
    )


def text_delta(text):
    return NS(type="response.output_text.delta", delta=text)


def test_mock_mid_run_message_gets_reply_and_is_not_dropped(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "mock_delay", 0.05)
    with TestClient(app) as client:
        dinner_id = client.post("/dinners").json()["id"]
        pending = client.post(
            f"/dinners/{dinner_id}/messages?wait=true",
            json={"content": "jordan@example.com, riley@example.com. 6:30 PM"},
        )
        assert pending.status_code == 202
        first = client.post(f"/dinners/{dinner_id}/messages", json={"content": "yes"})
        assert first.status_code == 202 and first.json()["queued"] is False
        wait_until(lambda: client.get(f"/dinners/{dinner_id}").json()["running"])
        second = client.post(f"/dinners/{dinner_id}/messages", json={"content": "How is it going?"})
        assert second.status_code == 202 and second.json()["queued"] is True
        third = client.post(f"/dinners/{dinner_id}/messages", json={"content": "make it vegetarian please"})
        assert third.status_code == 202 and third.json()["queued"] is True
        state = wait_until(
            lambda: (
                lambda current: current
                if sum(1 for message in current["chat"] if message["role"] == "assistant") >= 2 and current["running"]
                else None
            )(client.get(f"/dinners/{dinner_id}").json())
        )
        texts = [message["text"] for message in state["chat"]]
        assert any(text.startswith("Still cooking") for text in texts) and any("passed that to the team" in text for text in texts)
        assert state["status"] != "Dinner ready"
        final = wait_until(lambda: (lambda current: current if not current["running"] else None)(client.get(f"/dinners/{dinner_id}").json()))
        assert final["status"] == "Dinner ready"
        hq = " ".join(item["text"] for item in final["hq"])
        assert "make it vegetarian please" in hq
        events = client.get(f"/dinners/{dinner_id}/events?after=0&follow=false").text
        assert '"quick": true' in events and "event: run.state" in events and events.rstrip().endswith("data: {}")


def test_real_mode_mid_run_message_is_injected_between_tool_rounds(monkeypatch):
    gate = threading.Event()
    inputs = []

    class Fake:
        def __init__(self):
            self.responses = self

        async def create(self, **kwargs):
            if "warm, brief assistant" in kwargs["instructions"]:
                assert not kwargs.get("stream") and "Dinner state" in kwargs["instructions"]
                return NS(output_text="Still working on it. I'll add the vegetarian request.")
            inputs.append([dict(item) for item in kwargs["input"]])
            if len(inputs) == 1:
                while not gate.is_set():
                    await asyncio.sleep(0.01)
                return FakeStream([function_call("set_status", {"text": "Cooking"}, "c1")])
            return FakeStream([text_delta("Updated for vegetarians.")])

    monkeypatch.setattr(agent, "client", lambda: Fake())
    monkeypatch.setattr(settings, "mock_llm", False)
    import app.runner as runner

    monkeypatch.setattr(runner, "client", lambda: Fake())
    with TestClient(app) as client:
        dinner_id = client.post("/dinners").json()["id"]
        assert client.post(f"/dinners/{dinner_id}/messages", json={"content": "Ann, Bo"}).status_code == 202
        wait_until(lambda: client.get(f"/dinners/{dinner_id}").json()["running"])
        response = client.post(f"/dinners/{dinner_id}/messages", json={"content": "make it vegetarian"})
        assert response.status_code == 202 and response.json()["queued"] is True
        wait_until(lambda: any("vegetarian request" in message["text"] for message in client.get(f"/dinners/{dinner_id}").json()["chat"]))
        assert client.get(f"/dinners/{dinner_id}").json()["running"] is True
        gate.set()
        wait_until(lambda: not client.get(f"/dinners/{dinner_id}").json()["running"])
        state = client.get(f"/dinners/{dinner_id}").json()
    assert state["status"] == "Cooking" and state["chat"][-1]["text"] == "Updated for vegetarians."
    last = inputs[1][-1]
    assert last["role"] == "user" and last["content"].startswith(MID_RUN_PREFIX) and "make it vegetarian" in last["content"]
    assert "Still working on it" in last["content"]
    assert any(
        item.get("content", "").startswith(MID_RUN_PREFIX)
        for item in dinners.load_items(dinner_id)
        if isinstance(item.get("content"), str)
    )


def test_message_arriving_during_the_final_round_is_not_dropped(monkeypatch):
    rounds = []

    class Fake:
        def __init__(self):
            self.responses = self

        async def create(self, **kwargs):
            rounds.append(len(kwargs["input"]))
            return FakeStream([text_delta("ok" if len(rounds) == 1 else "handled the late message")])

    monkeypatch.setattr(agent, "client", lambda: Fake())
    late = [[{"role": "user", "content": MID_RUN_PREFIX + " one more thing"}], []]

    async def drain():
        return late.pop(0) if late else []

    async def run():
        events = [event async for event in agent.run_events("chef_santa", [{"role": "user", "content": "hi"}], {"drain": drain})]
        return [event["text"] for event in events if event["type"] == "text"]

    assert asyncio.run(run()) == ["ok", "handled the late message"]
    assert rounds == [1, 3]


def test_sub_bots_do_not_drain_the_host_inbox(monkeypatch):
    seen = {}

    async def fake_run_events(bot_id, items, ctx):
        seen.update(ctx)
        yield {"type": "text", "text": "hi"}

    monkeypatch.setattr(agent, "run_events", fake_run_events)
    asyncio.run(agent.run_bot_once("chef", "q", {"dinner_id": "x", "drain": lambda: None}))
    assert seen["drain"] is None


class FakeOrchestrator:
    def __init__(self):
        self.responses = self

    async def create(self, **kwargs):
        last = kwargs["input"][-1]
        is_chef = "Pick four courses" in kwargs["instructions"]
        if is_chef:
            if last.get("type") == "function_call_output":
                return FakeStream([text_delta("Main is set.")])
            return FakeStream([function_call("set_course", {"course": "main", "dish": "Stew", "minutes": 40, "cost": 7.0}, "c1")])
        if last.get("type") == "function_call_output" and "chef" in last["output"]:
            return FakeStream([text_delta("Menu is cooking. "), text_delta("Hang tight.")])
        if last.get("type") == "function_call_output":
            return FakeStream([function_call("ask_bot", {"bot_id": "chef", "question": "plan a main"}, "c3")])
        return FakeStream([function_call("set_menu_meta", {"guests": ["Ann"], "budget": 50, "serve_time": "7 PM"}, "c2")])


def test_orchestrator_runs_tools_and_hands_off_to_chef(monkeypatch):
    monkeypatch.setattr(agent, "client", lambda: FakeOrchestrator())
    settings.mock_llm = False
    try:
        client = TestClient(app)
        dinner_id = client.post("/dinners").json()["id"]
        assert client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "go"}).status_code == 202
        state = client.get(f"/dinners/{dinner_id}").json()
        assert state["menu"]["guests"] == ["Ann"] and state["menu"]["budget"] == 50
        main = next(course for course in state["menu"]["courses"] if course["course"] == "main")
        assert main["dish"] == "Stew" and state["menu"]["total"] == 7.0 and state["menu"]["remaining"] == 43.0
        assert any(item["bot"] == "chef" and "Main is set." in item["text"] for item in state["hq"])
        assert state["chat"][-1]["author"] == "Chef Santa" and state["chat"][-1]["text"] == "Menu is cooking. Hang tight."
        events = client.get(f"/dinners/{dinner_id}/events?after=0&follow=false").text
        assert "event: done" in events and "event: menu.updated" in events and "event: error" not in events
        assert any(item.get("type") == "function_call_output" for item in dinners.load_items(dinner_id))
    finally:
        settings.mock_llm = True
