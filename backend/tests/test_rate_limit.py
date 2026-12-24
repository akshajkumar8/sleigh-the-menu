import asyncio

from fastapi.testclient import TestClient

from app import agent, complete, dinners, grocery, planner, retry, runner
from app.main import app
from app.settings import settings
from tests.fixtures import ITALIAN_MENU


def _save_italian_menu(dinner_id: str) -> None:
    dinners.set_dinner_details(dinner_id, cuisine="Italian", diner_count=2, host_name="Alex", event_date="December 25")
    dinners.set_meta(dinner_id, budget=100)
    for course, recipe in ITALIAN_MENU.items():
        dinners.set_course(dinner_id, course, dish=recipe["dish"], minutes=recipe.get("prep_minutes") or 20)
        dinners.set_recipe(dinner_id, recipe)


def test_openai_client_disables_sdk_retries(monkeypatch):
    monkeypatch.setattr(settings, "xai_api_key", "test-key-not-real")
    agent._client = None
    client = agent.client()
    try:
        assert client.max_retries == 0
    finally:
        agent._client = None


def test_retry_after_header_is_honored(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(retry, "wait_for_cooldown", lambda: asyncio.sleep(0))
    calls = {"n": 0}

    class Limited(Exception):
        status_code = 429
        request_id = "req_test_429"
        response = type("R", (), {"headers": {"retry-after": "2", "x-ratelimit-remaining-requests": "0"}, "status_code": 429})()

    async def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise Limited("Error code: 429")
        return type("Resp", (), {"usage": type("U", (), {"input_tokens": 11, "output_tokens": 3, "total_tokens": 14})()})()

    result = asyncio.run(retry.call_with_retry(flaky, label="test.responses"))
    assert calls["n"] == 2
    assert any(delay >= 2 for delay in slept)
    assert result.usage.total_tokens == 14
    assert retry.request_id(Limited("Error code: 429")) == "req_test_429"
    assert retry.rate_limit_headers(Limited("Error code: 429"))["retry-after"] == "2"


def test_recipe_grocery_list_never_invents_prices():
    dinner_id = dinners.create(mode="live")
    _save_italian_menu(dinner_id)
    cart = grocery.fill_cart_from_recipes(dinner_id)
    assert cart["items"]
    assert all(item["price"] is None for item in cart["items"])
    assert all(item["price_status"] == "unavailable" for item in cart["items"])
    assert complete.cart_ready(dinner_id) is True
    names = {item["item"].lower() for item in cart["items"]}
    assert "salt" in names


def test_shopper_429_preserves_menu_recipes_and_grocery_list(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    calls = []

    async def fake_run(did, bot_id, prompt):
        calls.append(bot_id)
        if bot_id == "chef":
            raise AssertionError("chef should not run when the menu is already saved")
        return {"error": "RateLimitError: Error code: 429"}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_italian_menu(dinner_id)
    dinners.set_workflow(dinner_id, "finding_groceries")
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    state = dinners.state(dinner_id)
    assert calls == ["shopper"]
    assert state["menu"]["courses"][1]["dish"]
    assert state["recipes"]["main"]["ingredients"]
    assert state["cart"]["items"]
    assert all(item["price_status"] != "verified" for item in state["cart"]["items"])
    assert any(item["price"] is not None and item["price_status"] == "estimated" for item in state["cart"]["items"])
    assert all(
        item["price"] is None or "fallback price catalog" in (item.get("note") or "").lower()
        for item in state["cart"]["items"]
    )
    assert state["status"] == "Dinner ready"
    monkeypatch.setattr(settings, "mock_llm", True)


def test_retry_shopping_only_retries_grocery_work(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    calls = []

    async def fake_run(did, bot_id, prompt):
        calls.append(bot_id)
        assert bot_id == "shopper"
        assert "existing cart" in prompt.lower() or "grocery list already" in prompt.lower()
        for item in dinners.cart_state(did)["items"]:
            dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], 1.5, "Walmart", item.get("url"))
        return {"bot_id": "shopper", "answer": "Priced the saved grocery list."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    client = TestClient(app)
    dinner = client.post("/dinners", json={"mode": "live"}).json()
    dinner_id = dinner["id"]
    _save_italian_menu(dinner_id)
    grocery.fill_cart_from_recipes(dinner_id)
    dinners.set_error(dinner_id, "Grocery pricing hit a temporary problem. Your menu and grocery list are still here.", scope="shopping", retry="retry-cart")
    response = client.post(f"/dinners/{dinner_id}/retry-cart?wait=true")
    assert response.status_code == 202
    state = client.get(f"/dinners/{dinner_id}").json()
    assert calls == ["shopper"]
    assert state["current_error"] is None
    assert state["status"] == "Dinner ready"
    assert all(item["price"] == 1.5 for item in state["cart"]["items"])
    monkeypatch.setattr(settings, "mock_llm", True)


def test_plan_job_calls_chef_then_shopper_without_chef_santa(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    calls = []

    async def fake_run(did, bot_id, prompt):
        calls.append(bot_id)
        if bot_id == "chef":
            _save_italian_menu(did)
            return {"bot_id": "chef", "answer": "Four courses are saved."}
        grocery.fill_cart_from_recipes(did)
        for item in dinners.cart_state(did)["items"]:
            dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], 2.0, "Target", item.get("url"))
        return {"bot_id": "shopper", "answer": "Cart priced."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    asyncio.run(runner.submit(dinner_id, "Plan the Christmas menu.", wait=True, job="plan"))
    assert calls == ["chef", "shopper"]
    state = dinners.state(dinner_id)
    assert state["status"] == "Dinner ready"
    assert state["cart"]["items"]
    monkeypatch.setattr(settings, "mock_llm", True)


def test_guest_extraction_does_not_multiply_rate_limit_retries(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "xai_api_key", "test-key-not-real")
    calls = {"n": 0}

    class Limited(Exception):
        status_code = 429

    class FakeResponses:
        async def create(self, **kwargs):
            calls["n"] += 1
            raise Limited("Error code: 429")

    class FakeClient:
        max_retries = 0
        responses = FakeResponses()

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(retry.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(retry, "wait_for_cooldown", lambda: asyncio.sleep(0))
    monkeypatch.setattr(agent, "client", lambda: FakeClient())
    from app.dietary import extract_guest_reply

    reply = asyncio.run(extract_guest_reply("I am allergic to peanuts."))
    assert calls["n"] == retry.MAX_ATTEMPTS
    assert reply.extraction_method == "fallback"
    retry._cooldown_until = 0.0
    monkeypatch.setattr(settings, "mock_llm", True)


def test_429_recovery_then_successful_retry(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    attempts = {"shopper": 0}

    async def fake_run(did, bot_id, prompt):
        if bot_id != "shopper":
            raise AssertionError(bot_id)
        attempts["shopper"] += 1
        grocery.fill_cart_from_recipes(did)
        if attempts["shopper"] == 1:
            return {"error": "RateLimitError: Error code: 429"}
        for item in dinners.cart_state(did)["items"]:
            dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], 1.1, "Walmart", item.get("url"))
        return {"bot_id": "shopper", "answer": "Recovered."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_italian_menu(dinner_id)
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    first = dinners.state(dinner_id)
    assert first["menu"]["courses"][0]["dish"]
    assert first["cart"]["items"]
    assert all(item["price_status"] != "verified" for item in first["cart"]["items"])
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    assert attempts["shopper"] == 2
    assert dinners.current_error(dinner_id) is None
    assert dinners.menu(dinner_id)["courses"][0]["dish"]
    monkeypatch.setattr(settings, "mock_llm", True)
