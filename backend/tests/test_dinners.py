from fastapi.testclient import TestClient

from app.main import app
from app import mailbox
from app.settings import settings
from tests.fixtures import GUEST_MSG
from tests.helpers import parse_sse

settings.mock_llm = True
settings.mock_delay = 0
client = TestClient(app)


def test_empty_dinner_starts_with_seeded_chat_and_blank_menu():
    dinner = client.post("/dinners").json()
    assert dinner["status"] == "Waiting on the wish list" and dinner["running"] is False
    assert [message["author"] for message in dinner["chat"]] == ["Chef Santa"]
    assert [item["bot_display"] for item in dinner["hq"]] == ["Communicator", "Chef", "Shopper"]
    menu = dinner["menu"]
    assert menu["is_empty"] and [course["course"] for course in menu["courses"]] == ["starter", "main", "side", "dessert"]
    assert [course["label"] for course in menu["courses"]] == ["Starter", "Main", "Side", "Dessert"]
    assert all(course["dish"] is None for course in menu["courses"]) and menu["total"] == 0
    assert (menu["serve_time"], menu["serve_time_24h"], menu["budget"], menu["remaining"]) == ("6:30 PM", "18:30", None, None)


def test_full_mock_flow_emits_menu_chat_and_status_events():
    dinner_id = client.post("/dinners").json()["id"]
    pending = client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": GUEST_MSG})
    assert pending.status_code == 202
    waiting = client.get(f"/dinners/{dinner_id}").json()
    assert waiting["workflow"] == "awaiting_confirmation"
    assert waiting["menu"]["is_empty"]
    response = client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "yes"})
    assert response.status_code == 202
    events = parse_sse(client.get(f"/dinners/{dinner_id}/events?after=0&follow=false").text)
    types = [event[1] for event in events]
    assert types[-1] == "done"
    assert {"chat.message", "hq.message", "menu.updated", "status.updated"} <= set(types)
    assert "chat.token" not in types
    assert [event[0] for event in events] == sorted(event[0] for event in events)

    state = client.get(f"/dinners/{dinner_id}").json()
    menu = state["menu"]
    assert menu["guests"] == ["Jordan", "Riley"] and menu["serve_time"] == "6:30 PM" and menu["title"] == "Christmas Dinner"
    assert [(course["dish"], course["minutes"], course["cost"]) for course in menu["courses"]] == [
        ("Citrus fennel salad", 20, 4.62),
        ("Chickpea tomato stew", 40, 7.21),
        ("Cranberry rice pilaf", 30, 4.34),
        ("Olive oil citrus cake", 55, 4.27),
    ]
    assert (menu["total"], menu["budget"], menu["remaining"], menu["over_budget"]) == (20.44, 85.0, 64.56, False)
    assert state["status"] == "Dinner ready"
    assert [item["role"] for item in state["chat"]] == ["assistant", "user", "assistant", "user", "assistant", "assistant", "assistant"]
    assert "invitation details" in state["chat"][2]["text"].lower()
    assert any(guest["email"] == "jordan@example.com" for guest in (waiting.get("confirmation") or {}).get("guests") or [])
    assert state["chat"][4]["text"].startswith("Wish received. I'll have Communicator email Jordan, Riley,")
    assert state["chat"][-1]["author"] == "Chef Santa" and "Merry Christmas" in state["chat"][-1]["text"] and "$20.44" in state["chat"][-1]["text"]
    assert {item["bot"] for item in state["hq"]} == {"communicator", "chef", "shopper", "chef_santa"}
    assert all(item["bot_display"] and item["ts"] for item in state["hq"])
    assert any("Chickpea tomato stew is about $7.21" in item["text"] for item in state["hq"])
    assert [event for event in events if event[1] == "menu.updated"][-1][2] == menu
    assert parse_sse(client.get(f"/dinners/{dinner_id}/events?after={state['last_event_id']}&follow=false").text) == []
    assert parse_sse(
        client.get(
            f"/dinners/{dinner_id}/events?after=0&follow=false",
            headers={"Last-Event-ID": str(state["last_event_id"])},
        ).text
    ) == []


def test_guest_names_time_and_budget_are_parsed_from_chat():
    dinner_id = client.post("/dinners").json()["id"]
    client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "Maya, Theo and Nana at 7pm, budget of $60"})
    state = client.get(f"/dinners/{dinner_id}").json()
    assert state["menu"]["guests"] == ["Maya", "Theo", "Nana"] and state["menu"]["serve_time"] == "7 PM" and state["menu"]["serve_time_24h"] == "19:00"
    assert state["menu"]["budget"] == 60.0 and state["menu"]["remaining"] == 39.56 and state["menu"]["over_budget"] is False
    assert state["status"] == "Dinner ready"
    events = parse_sse(client.get(f"/dinners/{dinner_id}/events?after=0&follow=false").text)
    statuses = [event[2]["text"] for event in events if event[1] == "status.updated"]
    assert statuses[0] == "Emailing Maya, Theo, Nana" and statuses[-1] == "Dinner ready"


def test_missing_guests_asks_again_without_planning():
    dinner_id = client.post("/dinners").json()["id"]
    client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "hello there?"})
    state = client.get(f"/dinners/{dinner_id}").json()
    assert state["menu"]["is_empty"] and state["chat"][-1]["text"].startswith("Share the guest email addresses")


def test_demo_mode_is_labeled_and_sends_no_email(monkeypatch):
    calls = []

    async def boom(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("demo must not send email")

    monkeypatch.setattr(mailbox, "deliver", boom)
    demo_client = TestClient(app)
    dinner = demo_client.post("/dinners", json={"mode": "demo"}).json()
    assert dinner["mode"] == "demo"
    demo_client.post(f"/dinners/{dinner['id']}/messages?wait=true", json={"content": "Start the demo"})
    state = demo_client.get(f"/dinners/{dinner['id']}").json()
    assert state["menu"]["courses"][0]["dish"]
    chat = " ".join(message["text"] for message in state["chat"]).lower()
    assert "demonstration" in chat
    assert calls == []
    assert state["menu"]["budget"] == 150
