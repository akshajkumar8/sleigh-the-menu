import asyncio

from app import complete, dinners, grocery, planner, price_catalog, runner
from app.settings import settings
from tests.fixtures import ITALIAN_MENU


def _save_menu(dinner_id: str, cost: float = 6.5) -> None:
    dinners.set_dinner_details(dinner_id, cuisine="Italian", diner_count=2, host_name="Alex", event_date="December 25")
    dinners.set_meta(dinner_id, budget=100)
    for course, recipe in ITALIAN_MENU.items():
        dinners.set_course(dinner_id, course, dish=recipe["dish"], minutes=recipe.get("prep_minutes") or 20, cost=cost)
        dinners.set_recipe(dinner_id, recipe)


def test_catalog_matches_common_ingredients_and_leaves_unknowns():
    assert price_catalog.lookup("Salt")["package"] == "26 oz canister"
    assert price_catalog.lookup("Fresh garlic")["name"] == "garlic"
    assert price_catalog.lookup("Whole milk mozzarella")["name"] == "mozzarella"
    assert price_catalog.lookup("Crushed red pepper flakes")["name"] == "red pepper flakes"
    assert price_catalog.lookup("Black pepper")["name"] == "black pepper"
    assert price_catalog.lookup("Saffron threads") is None
    assert price_catalog.lookup("Salt")["price"] > 0
    assert price_catalog.lookup("vegetable broth")["name"] == "vegetable broth"
    assert price_catalog.lookup("2½ cups vegetable broth")["name"] == "vegetable broth"
    assert price_catalog.lookup("low sodium vegetable broth")["name"] == "vegetable broth"
    assert price_catalog.lookup("coconut milk")["name"] == "coconut milk"
    assert price_catalog.lookup("jasmine rice")["name"] == "jasmine rice"
    assert price_catalog.lookup("rice noodles")["name"] == "rice noodles"
    assert price_catalog.lookup("oat milk") is None
    assert price_catalog.lookup("peanut butter") is None
    assert price_catalog.lookup("rice flour") is None


def test_fill_cart_still_leaves_prices_empty():
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    cart = grocery.fill_cart_from_recipes(dinner_id)
    assert cart["items"]
    assert all(item["price"] is None for item in cart["items"])
    assert all(item["price_status"] == "unavailable" for item in cart["items"])


def test_fallback_catalog_prices_known_items_and_keeps_unknowns():
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    grocery.fill_cart_from_recipes(dinner_id)
    dinners.set_cart_item(dinner_id, "other", "Saffron threads", "1 pinch", None, "Walmart", None, price_status="unavailable")
    cart = grocery.apply_fallback_prices(dinner_id)
    salt = next(item for item in cart["items"] if item["item"].lower() == "salt")
    saffron = next(item for item in cart["items"] if item["item"] == "Saffron threads")
    assert salt["price"] == price_catalog.lookup("Salt")["price"]
    assert salt["price_status"] == "estimated"
    assert "fallback price catalog" in (salt["note"] or "").lower()
    assert "26 oz canister" in (salt["note"] or "")
    assert saffron["price"] is None
    assert saffron["price_status"] == "unavailable"
    assert cart["unpriced_count"] == 1
    assert all(item["price_status"] != "verified" for item in cart["items"])


def test_fallback_does_not_overwrite_live_shopper_prices():
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    grocery.fill_cart_from_recipes(dinner_id)
    salt = next(item for item in dinners.cart_state(dinner_id)["items"] if item["item"].lower() == "salt")
    dinners.set_cart_item(dinner_id, salt["course"], salt["item"], salt["quantity"], 9.99, "Target", salt.get("url"), "Live shopper estimate.")
    grocery.apply_fallback_prices(dinner_id)
    updated = next(item for item in dinners.cart_state(dinner_id)["items"] if item["item"].lower() == "salt")
    assert updated["price"] == 9.99
    assert updated["price_status"] == "estimated"
    assert "fallback price catalog" not in (updated.get("note") or "").lower()


def test_incomplete_shopper_results_use_catalog_estimates(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)

    async def fake_run(did, bot_id, prompt):
        grocery.fill_cart_from_recipes(did)
        salt = next(item for item in dinners.cart_state(did)["items"] if item["item"].lower() == "salt")
        dinners.set_cart_item(did, salt["course"], salt["item"], salt["quantity"], 1.05, "Walmart", salt.get("url"))
        return {"bot_id": "shopper", "answer": "Priced salt only."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    cart = dinners.cart_state(dinner_id)
    salt = next(item for item in cart["items"] if item["item"].lower() == "salt")
    garlic = next(item for item in cart["items"] if "garlic" in item["item"].lower())
    assert salt["price"] == 1.05
    assert garlic["price"] == price_catalog.lookup("Fresh garlic")["price"]
    assert garlic["price_status"] == "estimated"
    assert dinners.state(dinner_id)["status"] == "Dinner ready"
    monkeypatch.setattr(settings, "mock_llm", True)


def test_shopper_timeout_applies_catalog_and_completes(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)
    monkeypatch.setattr(settings, "grocery_price_timeout_seconds", 0.05)

    async def fake_run(did, bot_id, prompt):
        grocery.fill_cart_from_recipes(did)
        await asyncio.sleep(1)
        return {"bot_id": "shopper", "answer": "Too late."}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    state = dinners.state(dinner_id)
    assert state["status"] == "Dinner ready"
    assert complete.cart_ready(dinner_id) is True
    assert any(item["price"] is not None for item in state["cart"]["items"])
    assert all(item["price_status"] != "verified" for item in state["cart"]["items"])
    assert all(course["cost"] not in (None, 0, 0.0) for course in state["menu"]["courses"])
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "grocery_price_timeout_seconds", 50)


def test_unknown_prices_stay_unavailable_after_failed_search(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", False)

    async def fake_run(did, bot_id, prompt):
        grocery.fill_cart_from_recipes(did)
        return {"error": "RateLimitError: Error code: 429"}

    monkeypatch.setattr(planner, "_run_bot", fake_run)
    dinner_id = dinners.create(mode="live")
    _save_menu(dinner_id)
    grocery.fill_cart_from_recipes(dinner_id)
    dinners.set_cart_item(dinner_id, "other", "Saffron threads", "1 pinch", None, "Walmart", None, price_status="unavailable")
    asyncio.run(runner.submit(dinner_id, "Retry grocery pricing from the current menu.", wait=True, job="shop"))
    state = dinners.state(dinner_id)
    saffron = next(item for item in state["cart"]["items"] if item["item"] == "Saffron threads")
    assert saffron["price"] is None
    assert saffron["price_status"] == "unavailable"
    assert state["status"] == "Dinner ready"
    assert state["current_error"] is None
    assert all(course["cost"] not in (0, 0.0) for course in state["menu"]["courses"])
    chat = " ".join(message["text"] for message in state["chat"])
    hq = " ".join(item["text"] for item in state["hq"])
    assert "priced subtotal" in chat.lower()
    assert "cannot confirm the dinner is within budget" in chat
    assert "unavailable prices" in hq.lower()
    monkeypatch.setattr(settings, "mock_llm", True)
