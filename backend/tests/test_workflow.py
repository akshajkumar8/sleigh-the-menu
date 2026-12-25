import asyncio
import json

from fastapi.testclient import TestClient

from app import agentmail, complete, dinners, mailbox, retry
from app.guests import parse_budget, parse_guest_entries, parse_headcount, parse_host_name, valid_email
from app.main import app
from app.settings import settings
from app.tools import _complete_hq
from tests.fixtures import ITALIAN_MENU, REPLY_1, REPLY_2

settings.mock_llm = True
settings.mock_delay = 0


def ready_italian_dinner():
    dinner_id = dinners.create()
    dinners.set_meta(dinner_id, title="Christmas Dinner", budget=100, guests=["Jordan"])
    dinners.set_dinner_details(dinner_id, cuisine="Italian", diner_count=2, host_name="Alex", event_date="December 25")
    for course, recipe in ITALIAN_MENU.items():
        dinners.set_course(dinner_id, course, dish=recipe["dish"], minutes=recipe.get("prep_minutes") or 20, cost=5)
        dinners.set_recipe(dinner_id, recipe)
        dinners.set_cart_item(
            dinner_id,
            course,
            recipe["ingredients"][0]["name"],
            recipe["ingredients"][0]["quantity"],
            4.0,
            "Walmart",
            "https://www.walmart.com/ip/example-item/1",
        )
    dinners.set_cart_item(dinner_id, "other", "Salt", "1 canister", None, None, None, "Required seasoning.", price_status="unavailable")
    return dinner_id


def test_guest_parsing_dedupes_and_validates():
    text = "Sarah: sarah@example.com\nJohn at john@example.com\nSarah again sarah@example.com\nbad@"
    guests = parse_guest_entries(text)
    assert [guest["email"] for guest in guests] == ["sarah@example.com", "john@example.com"]
    bare = parse_guest_entries("jordan@example.com, riley@example.com. Dinner at 6:30 PM")
    assert [(guest["name"], guest["email"]) for guest in bare] == [
        ("Jordan", "jordan@example.com"),
        ("Riley", "riley@example.com"),
    ]
    assert guests[0]["name"] == "Sarah"
    assert valid_email("priya@example.com")
    assert not valid_email("not-an-email")
    assert parse_budget("My budget is $150") == 150


def test_guest_names_drop_instruction_words():
    cases = {
        "Please invite Jordan at jordan@example.com.": "Jordan",
        "Invite Sarah at sarah@example.com.": "Sarah",
        "Can you invite John Smith at john@example.com?": "John Smith",
        "Please email Priya at priya@example.com.": "Priya",
        "Send an invitation to Michael at michael@example.com.": "Michael",
        "My friend Alex's email is alex@example.com.": "Alex",
        "Jordan Hale <jordan@example.com>": "Jordan Hale",
        "Sarah: sarah@example.com": "Sarah",
        "John - john@example.com": "John",
        "Italian food. Guests: sarah@example.com and michael@example.com.": "Sarah",
    }
    for text, name in cases.items():
        guests = parse_guest_entries(text)
        assert guests[0]["name"] == name, text
    natural = parse_guest_entries(
        "Christmas dinner on December 25 at 7 PM. Italian food. Guests: sarah@example.com and michael@example.com."
    )
    assert [(guest["name"], guest["email"]) for guest in natural] == [
        ("Sarah", "sarah@example.com"),
        ("Michael", "michael@example.com"),
    ]
    assert parse_host_name("I'm hosting dinner") is None


def test_host_name_extraction_from_natural_language():
    assert parse_host_name("My name is Alex.") == "Alex"
    assert parse_host_name("I'm Alex.") == "Alex"
    assert parse_host_name("Hi, I'm Alex.") == "Alex"
    assert parse_host_name("This is Alex.") == "Alex"
    assert parse_host_name("Alex here.") == "Alex"
    assert parse_host_name("My name is Alex Kumar.") == "Alex Kumar"
    assert parse_host_name("My name is Alex, and I'm hosting Christmas dinner.") == "Alex"
    assert parse_host_name("I'm hosting dinner") is None
    assert parse_host_name("Please invite Jordan at jordan@example.com") is None


def test_headcount_includes_host_when_stated():
    assert parse_headcount("for two people, including myself", invited=1) == 2
    assert parse_headcount("Dinner for four including me.") == 4
    assert parse_headcount("I'm inviting four people.") == 5
    assert parse_headcount("There will be six of us.") == 6
    assert parse_headcount("My wife and I are hosting three friends.") == 5


def test_live_invite_requires_confirmation(monkeypatch):
    settings.mock_llm = False
    sent = []

    async def fake_send(dinner_id, guest, host_name):
        sent.append(guest["email"])
        return {"status": "submitted", "invitation_id": "x"}

    monkeypatch.setattr(mailbox, "send_invitation", fake_send)
    monkeypatch.setattr(mailbox, "live_email_ready", lambda: True)
    monkeypatch.setattr(mailbox, "inbound_ready", lambda: True)
    try:
        workflow_client = TestClient(app)
        dinner = workflow_client.post("/dinners", json={"mode": "live", "host_name": "Riley"}).json()
        workflow_client.post(
            f"/dinners/{dinner['id']}/messages?wait=true",
            json={"content": "Please invite Sarah at sarah@example.com. Budget $150. Dinner at 7 PM."},
        )
        state = workflow_client.get(f"/dinners/{dinner['id']}").json()
        assert sent == []
        assert state["workflow"] == "awaiting_confirmation"
        assert any(guest["email"] == "sarah@example.com" for guest in (state.get("confirmation") or {}).get("guests") or [])
        workflow_client.post(f"/dinners/{dinner['id']}/messages?wait=true", json={"content": "yes"})
        assert sent == ["sarah@example.com"]
    finally:
        settings.mock_llm = True


def test_pending_confirmation_does_not_ask_the_model_or_invent_send(monkeypatch):
    settings.mock_llm = False
    called = []

    async def boom(*_args, **_kwargs):
        called.append(True)
        raise AssertionError("Chef Santa should not invent confirmation instructions")
        yield  # pragma: no cover

    monkeypatch.setattr("app.runner.run_events", boom)
    try:
        workflow_client = TestClient(app)
        dinner = workflow_client.post("/dinners", json={"mode": "live"}).json()
        workflow_client.post(
            f"/dinners/{dinner['id']}/messages?wait=true",
            json={"content": "Please invite Sarah at sarah@example.com and Sarah again at sarah@example.com."},
        )
        follow = workflow_client.post(
            f"/dinners/{dinner['id']}/messages?wait=true",
            json={"content": "Did Datt's check-in go out?"},
        )
        assert follow.status_code == 202
        state = workflow_client.get(f"/dinners/{dinner['id']}").json()
        chat = " ".join(message["text"] for message in state["chat"])
        assert called == []
        assert state["workflow"] == "awaiting_confirmation"
        assert state["status"] == "Waiting for invitation confirmation"
        assert state["confirmation"]["guests"] == [{"name": "Sarah", "email": "sarah@example.com"}]
        assert "Confirm & Send Invitations" in chat
        assert "press Send" not in chat
        dinners.set_status(dinner["id"], "Waiting for you to press Send.")
        assert dinners.public_status(dinner["id"]) == "Waiting for invitation confirmation"
        from app.tools import set_status
        result = set_status({"dinner_id": dinner["id"]}, "Waiting for you to press Send.")
        assert result["status"] == "Waiting for invitation confirmation"
    finally:
        settings.mock_llm = True


def test_nonvegetarian_peanut_allergy_dinner(monkeypatch):
    monkeypatch.setattr(settings, "agentmail_mock", True)
    monkeypatch.setattr(settings, "mock_llm", True)
    agentmail.reset_mock()
    workflow_client = TestClient(app)
    dinner = workflow_client.post("/dinners", json={"mode": "live"}).json()
    dinner_id = dinner["id"]
    host = (
        "Hey Santa! I'm hosting Christmas dinner on December 25 at 7 PM for two people, including myself. "
        "My budget is $100. I'd love to have an Italian Christmas dinner. Please invite Jordan at jordan@example.com "
        "and ask him about his dietary preferences."
    )
    workflow_client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": host})
    state = workflow_client.get(f"/dinners/{dinner_id}").json()
    assert state["workflow"] == "awaiting_confirmation"
    assert state["guests"][0]["name"] == "Jordan"
    assert state["diner_count"] == 2
    assert state["cuisine"] == "Italian"
    assert state["menu"]["budget"] == 100
    assert "Invite Jordan" not in json.dumps(state)
    workflow_client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "yes"})
    guest = dinners.guest_list(dinner_id)[0]
    asyncio.run(mailbox.apply_reply(dinner_id, guest["id"], REPLY_1, message_id="reply-1"))
    profile = dinners.guest_list(dinner_id)[0]["reply"]
    assert profile["diet"] == "non_vegetarian"
    assert [allergy["ingredient"] for allergy in profile["allergies"]] == ["peanuts"]
    assert profile["requires_clarification"] is False
    asyncio.run(mailbox.apply_reply(dinner_id, guest["id"], REPLY_2, message_id="reply-2"))
    profile = dinners.guest_list(dinner_id)[0]["reply"]
    assert profile["diet"] == "non_vegetarian"
    assert [allergy["ingredient"] for allergy in profile["allergies"]] == ["peanuts"]
    assert "tree nuts" in profile["explicitly_denied_allergies"]
    assert "shellfish" not in [allergy["ingredient"] for allergy in profile["allergies"]]
    hq_notes = [
        item["text"]
        for item in dinners.state(dinner_id)["hq"]
        if "Jordan replied" in item["text"] or item["text"].startswith("Jordan confirmed")
    ]
    hq = " ".join(item["text"] for item in dinners.state(dinner_id)["hq"])
    assert "Invite Jordan" not in hq
    assert "Diet: vegetarian" not in hq
    assert hq_notes.count("Jordan replied. They're coming. Diet: non-vegetarian. Allergy: peanuts.") <= 1
    assert asyncio.run(mailbox.apply_reply(dinner_id, guest["id"], REPLY_2, message_id="reply-2")) is False
    assert len(dinners.inbound_replies(dinner_id, guest["id"])) == 2
    for _ in range(40):
        state = workflow_client.get(f"/dinners/{dinner_id}").json()
        if not state["menu"]["is_empty"] and state["cart"]["items"]:
            break
        asyncio.run(asyncio.sleep(0.05))
    state = workflow_client.get(f"/dinners/{dinner_id}").json()
    dishes = " ".join(course["dish"] or "" for course in state["menu"]["courses"]).lower()
    assert "zucchini" not in dishes and "peanut" not in dishes and "chocolate" not in dishes
    assert "kheer" not in dishes and "citrus cake" not in dishes
    assert state["diner_count"] == 2
    assert state["cart"]["items"]
    assert "Invite Jordan" not in json.dumps(state)
    assert state["guests"][0]["reply"]["diet"] == "non_vegetarian"
    assert "vegetarian" not in state["guests"][0]["reply"]["dietary_restrictions"]


def test_successful_recovery_clears_error_banner_state():
    dinner_id = dinners.create()
    dinners.set_course(dinner_id, "starter", dish="Funghi ripieni", minutes=35)
    dinners.set_course(dinner_id, "main", dish="Lasagne", minutes=90)
    dinners.set_course(dinner_id, "side", dish="Broccolini", minutes=15)
    dinners.set_course(dinner_id, "dessert", dish="Panna cotta", minutes=20)
    dinners.emit(dinner_id, "error", {"error": "RateLimitError: Error code: 429"})
    dinners.set_error(dinner_id, "Grocery pricing hit a temporary problem. Your menu is still here.", scope="shopping", retry="retry-cart")
    assert dinners.current_error(dinner_id)["scope"] == "shopping"
    for course in dinners.COURSES:
        dinners.set_cart_item(dinner_id, course, course + " item", "1", 3.5, "Target", "https://www.target.com/s?searchTerm=item")
    dinners.set_workflow(dinner_id, "finding_groceries")
    assert complete.maybe_complete(dinner_id) is True
    state = dinners.state(dinner_id)
    assert state["current_error"] is None
    assert state["status"] == "Dinner ready"
    errors = [event for event in dinners.events_after(dinner_id, 0) if event["type"] == "error"]
    assert errors


def test_rate_limit_classification_and_retry_after():
    class FakeRateLimit(Exception):
        status_code = 429
        response = type("R", (), {"headers": {"retry-after": "2"}, "status_code": 429, "text": "rate limit"})()

    assert retry.classify_model_error(FakeRateLimit("Error code: 429")) == "rate_limit"
    assert retry.retry_after_seconds(FakeRateLimit("Error code: 429")) == 2

    class Quota(Exception):
        status_code = 429
        response = type("R", (), {"headers": {}, "status_code": 429, "text": "insufficient_quota"})()

    assert retry.classify_model_error(Quota("insufficient_quota")) == "quota"


def test_failed_retry_preserves_menu():
    dinner_id = dinners.create()
    dinners.set_course(dinner_id, "main", dish="Lasagne alla Bolognese", minutes=90, cost=28)
    dinners.set_error(dinner_id, "Grocery pricing did not finish. Your menu is still here.", scope="shopping", retry="retry-cart")
    menu = dinners.menu(dinner_id)
    assert menu["courses"][1]["dish"] == "Lasagne alla Bolognese"
    assert dinners.cart_state(dinner_id)["items"] == []


def test_completion_messages_appear_once():
    dinner_id = ready_italian_dinner()
    dinners.set_workflow(dinner_id, "finding_groceries")
    assert complete.maybe_complete(dinner_id) is True
    first = [message["text"] for message in dinners.state(dinner_id)["chat"] if "Merry Christmas" in message["text"]]
    assert len(first) == 1
    assert complete.maybe_complete(dinner_id) is True
    second = [message["text"] for message in dinners.state(dinner_id)["chat"] if "Merry Christmas" in message["text"]]
    assert len(second) == 1
    assert "48.62" not in first[0]
    assert "priced subtotal" in first[0]
    assert "cannot confirm the dinner is within budget" in first[0]
    dinners.set_cart_item(dinner_id, "other", "Salt", "1 canister", 1.28, "Walmart", None, price_status="estimated")
    assert complete.maybe_complete(dinner_id) is True
    updated = [message["text"] for message in dinners.state(dinner_id)["chat"] if "Merry Christmas" in message["text"]]
    assert len(updated) == 1
    assert "cannot confirm the dinner is within budget" not in updated[0]
    assert "estimated at" in updated[0]


def test_refresh_state_has_no_stale_error_after_ready():
    dinner_id = ready_italian_dinner()
    dinners.emit(dinner_id, "error", {"error": "RateLimitError: Error code: 429"})
    complete.maybe_complete(dinner_id)
    state = dinners.state(dinner_id)
    assert state["status"] == "Dinner ready"
    assert state["current_error"] is None
    assert state["recipes"]["dessert"]["chill_minutes"] == 240


def test_retry_helper_retries_transient_failures():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            err = RuntimeError("Error code: 429")
            err.status_code = 429
            raise err
        return "ok"

    retry.BASE_DELAY = 0
    retry.MAX_DELAY = 0
    assert asyncio.run(retry.call_with_retry(flaky, label="test")) == "ok"
    assert calls["n"] == 3


def test_markdown_and_hq_truncation_helpers():
    long = "Chef drafted a menu. " + ("More detail about the courses. " * 40)
    clipped = _complete_hq(long)
    assert clipped.endswith(".")
    assert "**" not in _complete_hq("**Jordan** replied.")
    assert "Jordan" in _complete_hq("**Jordan** replied.")
