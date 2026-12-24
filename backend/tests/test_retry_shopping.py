import asyncio

import httpx

from app import complete, dinners, grocery, planner, runner
from app.main import app
from app.settings import settings
from tests.fixtures import ITALIAN_MENU


def _save_menu(dinner_id: str, cost: float = 6.5) -> None:
    dinners.set_dinner_details(dinner_id, cuisine="Italian", diner_count=2, host_name="Alex", event_date="December 25")
    dinners.set_meta(dinner_id, budget=100)
    for course, recipe in ITALIAN_MENU.items():
        dinners.set_course(dinner_id, course, dish=recipe["dish"], minutes=recipe.get("prep_minutes") or 20, cost=cost)
        dinners.set_recipe(dinner_id, recipe)


def test_unpriced_cart_keeps_chef_course_estimates():
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id, cost=7.25)
    grocery.fill_cart_from_recipes(dinner_id)
    menu = dinners.menu(dinner_id)
    assert all(course["cost"] == 7.25 for course in menu["courses"])
    assert all(course["cost_status"] == "unavailable" for course in menu["courses"])
    assert dinners.cart_state(dinner_id)["purchase_total"] == 0
    assert dinners.cart_state(dinner_id)["unpriced_count"] > 0


def test_rapid_retry_cart_starts_one_shopping_job(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    calls = []
    release = asyncio.Event()

    async def fake_run(did, bot_id, prompt):
        calls.append(bot_id)
        await release.wait()
        grocery.fill_cart_from_recipes(did)
        for item in dinners.cart_state(did)["items"]:
            dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], 1.25, "Walmart", item.get("url"))
        return {"bot_id": "shopper", "answer": "Priced."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            dinner = (await client.post("/dinners", json={"mode": "live"})).json()
            dinner_id = dinner["id"]
            _save_menu(dinner_id)
            grocery.fill_cart_from_recipes(dinner_id)
            dinners.set_error(dinner_id, "Grocery pricing hit a temporary problem. Your menu and grocery list are still here.", scope="shopping", retry="retry-cart")
            responses = [await client.post(f"/dinners/{dinner_id}/retry-cart") for _ in range(11)]
            assert all(response.status_code == 202 for response in responses)
            assert responses[0].json()["deduped"] is False
            assert all(response.json()["deduped"] is True for response in responses[1:])
            await asyncio.sleep(0.05)
            assert calls == ["shopper"]
            release.set()
            for _ in range(50):
                if not runner.is_running(dinner_id):
                    break
                await asyncio.sleep(0.02)
            state = (await client.get(f"/dinners/{dinner_id}")).json()
            assert calls == ["shopper"]
            assert state["current_error"] is None
            assert state["status"] == "Dinner ready"

    asyncio.run(scenario())
    monkeypatch.setattr(settings, "mock_llm", True)


def test_concurrent_retry_cart_requests_are_deduped(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    calls = []
    release = asyncio.Event()

    async def fake_run(did, bot_id, prompt):
        calls.append(bot_id)
        await release.wait()
        grocery.fill_cart_from_recipes(did)
        for item in dinners.cart_state(did)["items"]:
            dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], 1.1, "Target", item.get("url"))
        return {"bot_id": "shopper", "answer": "Priced."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            dinner = (await client.post("/dinners", json={"mode": "live"})).json()
            dinner_id = dinner["id"]
            _save_menu(dinner_id)
            grocery.fill_cart_from_recipes(dinner_id)
            responses = await asyncio.gather(*[client.post(f"/dinners/{dinner_id}/retry-cart") for _ in range(6)])
            bodies = [response.json() for response in responses]
            assert all(response.status_code == 202 for response in responses)
            assert sum(1 for item in bodies if not item.get("deduped")) == 1
            assert sum(1 for item in bodies if item.get("deduped")) == 5
            await asyncio.sleep(0.05)
            assert calls == ["shopper"]
            release.set()
            for _ in range(50):
                if not runner.is_running(dinner_id):
                    break
                await asyncio.sleep(0.02)
            assert calls == ["shopper"]

    asyncio.run(scenario())
    monkeypatch.setattr(settings, "mock_llm", True)


def test_provider_failure_keeps_retry_available(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)

    async def fake_run(did, bot_id, prompt):
        grocery.fill_cart_from_recipes(did)
        return {"error": "RateLimitError: Error code: 429"}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    owned_before = []
    grocery.fill_cart_from_recipes(dinner_id)
    first = dinners.cart_state(dinner_id)["items"][0]
    dinners.set_owned(dinner_id, first["id"], True)
    owned_before = [item["id"] for item in dinners.cart_state(dinner_id)["items"] if item["owned"]]
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    state = dinners.state(dinner_id)
    assert state["menu"]["courses"][0]["dish"]
    assert state["recipes"]["main"]["ingredients"]
    assert state["cart"]["items"]
    assert [item["id"] for item in state["cart"]["items"] if item["owned"]] == owned_before
    assert all(course["cost"] not in (None, 0) for course in state["menu"]["courses"])
    assert all(item["price_status"] != "verified" for item in state["cart"]["items"])
    monkeypatch.setattr(settings, "mock_llm", True)


def test_interrupted_shopping_job_recovers_after_restart():
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id, cost=8)
    grocery.fill_cart_from_recipes(dinner_id)
    dinners.set_workflow(dinner_id, "finding_groceries")
    dinners.set_status(dinner_id, "Finding groceries")
    assert dinners.claim_shop_job(dinner_id) is True
    recovered = planner.recover_interrupted_jobs()
    assert recovered >= 1
    assert dinners.shop_job_locked(dinner_id) is False
    state = dinners.state(dinner_id)
    assert state["cart"]["items"]
    assert state["recipes"]["dessert"]["ingredients"]
    assert all(course["cost"] not in (None, 0) for course in state["menu"]["courses"])
    assert all(item["price_status"] != "verified" for item in state["cart"]["items"])
    assert complete.cart_ready(dinner_id) is True
    assert state["status"] == "Dinner ready"
    assert state["current_error"] is None


def test_missing_grocery_list_keeps_pricing_error_visible(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)

    async def fake_run(did, bot_id, prompt):
        return {"error": "RateLimitError: Error code: 429"}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    dinners.set_course(dinner_id, "starter", dish="Salad", minutes=20, cost=5)
    dinners.set_course(dinner_id, "main", dish="Pasta", minutes=30, cost=8)
    dinners.set_course(dinner_id, "side", dish="Beans", minutes=15, cost=4)
    dinners.set_course(dinner_id, "dessert", dish="Cake", minutes=25, cost=6)
    dinners.set_workflow(dinner_id, "finding_groceries")
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    state = dinners.state(dinner_id)
    assert state["cart"]["items"] == []
    assert state["current_error"]["scope"] == "shopping"
    assert state["current_error"]["retry"] == "retry-cart"
    monkeypatch.setattr(settings, "mock_llm", True)
