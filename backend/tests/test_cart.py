import asyncio
import json

from fastapi.testclient import TestClient

from app import dinners, tools
from app.dinners import _present_note, _present_quantity
from app.main import app
from app.recipes import grocery_url, retailer_search_url
from app.settings import settings
from tests.fixtures import GUEST_MSG, ITALIAN_MENU
from tests.helpers import parse_sse

settings.mock_llm = True
settings.mock_delay = 0
client = TestClient(app)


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


def test_new_dinner_has_empty_cart():
    dinner = client.post("/dinners").json()
    assert dinner["cart"]["items"] == [] and dinner["cart"]["total"] == 0.0


def test_mock_run_builds_cart_consistent_with_budget():
    dinner_id = client.post("/dinners").json()["id"]
    client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": GUEST_MSG})
    client.post(f"/dinners/{dinner_id}/messages?wait=true", json={"content": "yes"})
    state = client.get(f"/dinners/{dinner_id}").json()
    cart = state["cart"]
    assert len(cart["items"]) == 10 and cart["total"] == 20.44
    for item in cart["items"]:
        assert {"id", "course", "item", "quantity", "price", "store", "url", "note"} <= set(item)
        assert item["url"].startswith(("https://www.target.com/s?searchTerm=", "https://www.walmart.com/search?q="))
        assert item["store"] in ("Target", "Walmart") and "Example price" in item["note"]
    by_course = {}
    for item in cart["items"]:
        by_course[item["course"]] = round(by_course.get(item["course"], 0) + item["price"], 2)
    assert by_course == {"starter": 4.62, "main": 7.21, "side": 4.34, "dessert": 4.27}
    menu = state["menu"]
    assert (menu["total"], menu["remaining"], menu["budget"]) == (20.44, 64.56, 85.0)
    events = parse_sse(client.get(f"/dinners/{dinner_id}/events?after=0&follow=false").text)
    carts = [event for event in events if event[1] == "cart.updated"]
    assert carts and carts[-1][2] == cart
    assert len(carts[-1][2]["items"]) == 10 and len(carts[0][2]["items"]) == 1


def test_budget_uses_cart_total_when_cart_has_items():
    dinner_id = dinners.create()
    dinners.set_meta(dinner_id, budget=50)
    dinners.set_course(dinner_id, "main", dish="Stew", cost=10)
    assert dinners.menu(dinner_id)["total"] == 10 and dinners.menu(dinner_id)["remaining"] == 40
    dinners.set_cart_item(dinner_id, "main", "Chickpeas", "2 cans", 3.5, "Target", "https://www.target.com/s?searchTerm=chickpeas")
    menu = dinners.menu(dinner_id)
    assert (menu["total"], menu["remaining"]) == (3.5, 46.5)
    assert next(course for course in menu["courses"] if course["course"] == "main")["cost"] == 3.5
    dinners.set_cart_item(dinner_id, "main", "chickpeas", "3 cans", 4.5, "Target", "https://www.target.com/s?searchTerm=chickpeas")
    assert len(dinners.cart_state(dinner_id)["items"]) == 1 and dinners.menu(dinner_id)["total"] == 4.5
    dinners.clear_cart(dinner_id)
    assert dinners.menu(dinner_id)["total"] == 10


def test_set_cart_item_tool_validates_url():
    dinner_id = dinners.create()
    ctx = {"dinner_id": dinner_id, "bot_id": "shopper"}
    bad = json.loads(
        asyncio.run(
            tools.run_tool(
                "set_cart_item",
                {"course": "main", "item": "x", "quantity": "1", "price": 1, "url": "not-a-url"},
                ctx,
            )
        )
    )
    assert "error" in bad and dinners.cart_state(dinner_id)["items"] == []
    ok = json.loads(
        asyncio.run(
            tools.run_tool(
                "set_cart_item",
                {
                    "course": "main",
                    "item": "x",
                    "quantity": "1",
                    "price": 1.25,
                    "store": "Kroger",
                    "url": "https://www.kroger.com/p/x/1",
                },
                ctx,
            )
        )
    )
    assert ok["ok"] and ok["cart_total"] == 1.25
    assert json.loads(asyncio.run(tools.run_tool("clear_cart", {}, ctx)))["cart_total"] == 0


def test_duplicate_grocery_items_are_merged():
    dinner_id = dinners.create()
    dinners.set_cart_item(dinner_id, "main", "Ground beef", "1 lb", 6.43, "Walmart", "https://www.walmart.com/ip/example-beef/1")
    dinners.set_cart_item(dinner_id, "main", "ground beef", "1 lb", 6.43, "Walmart", "https://www.walmart.com/ip/example-beef/1")
    dinners.set_cart_item(dinner_id, "starter", "Ground beef", "1 lb", 6.43, "Walmart", "https://www.walmart.com/ip/example-beef/1")
    assert len(dinners.cart_state(dinner_id)["items"]) == 1


def test_cart_covers_all_courses_and_required_pantry():
    dinner_id = ready_italian_dinner()
    cart = dinners.cart_state(dinner_id)
    courses = {item["course"] for item in cart["items"]}
    assert {"starter", "main", "side", "dessert"} <= courses
    names = " ".join(item["item"].lower() for item in cart["items"])
    assert "salt" in names
    assert cart["unpriced_count"] == 1
    assert dinners.menu(dinner_id)["within_budget"] is False


def test_already_have_recalculates_and_persists():
    dinner_id = ready_italian_dinner()
    item = next(row for row in dinners.cart_state(dinner_id)["items"] if row["course"] == "main")
    before = dinners.cart_state(dinner_id)["purchase_total"]
    dinners.set_owned(dinner_id, item["id"], True)
    after = dinners.cart_state(dinner_id)
    assert after["purchase_total"] == round(before - item["price"], 2)
    assert after["owned_count"] == 1
    restored = dinners.state(dinner_id)["cart"]
    assert any(row["owned"] for row in restored["items"])
    dinners.set_owned(dinner_id, item["id"], False)
    assert dinners.cart_state(dinner_id)["purchase_total"] == before


def test_menu_change_invalidates_course_cart():
    dinner_id = ready_italian_dinner()
    dinners.set_course(dinner_id, "dessert", dish="Tiramisu", minutes=30)
    cart = dinners.cart_state(dinner_id)
    assert all(item["course"] != "dessert" for item in cart["items"])
    assert dinners.get_recipe(dinner_id, "dessert") is None


def test_unverified_product_urls_become_search_links():
    dinner_id = dinners.create()
    dinners.set_cart_item(
        dinner_id,
        "starter",
        "Whole brown cremini mushrooms",
        "1 package (8 oz)",
        2.04,
        "Walmart",
        "https://www.walmart.com/ip/example-mushrooms/10001",
    )
    item = dinners.cart_state(dinner_id)["items"][0]
    assert item["link_kind"] == "search"
    assert item["link_label"] == "Search Walmart"
    assert item["url"].startswith("https://www.walmart.com/search?q=")
    assert "10001" not in item["url"]
    assert "Whole" in item["url"] or "mushrooms" in item["url"].lower()
    assert "package" not in item["url"].lower()
    assert "8" not in item["url"]
    target = grocery_url("Target", "Broccolini", "1 bunch", "https://www.target.com/p/example-broccolini/1")
    assert target.startswith("https://www.target.com/s?searchTerm=")
    assert retailer_search_url("Walmart", "Whole milk", "1 quart") == grocery_url("Walmart", "Whole milk", "1 quart")


def test_milk_gallon_listing_becomes_quart():
    dinner_id = dinners.create()
    dinners.set_cart_item(
        dinner_id,
        "main",
        "Whole milk",
        "1 gallon jug (recipe uses about 1.5 cups)",
        2.64,
        "Walmart",
        "https://www.walmart.com/ip/example-milk-gallon/10002",
        price_status="estimated",
    )
    item = dinners.cart_state(dinner_id)["items"][0]
    assert "quart" in item["quantity"]
    assert "gallon" not in item["quantity"]
    assert item["price"] == 2.64
    assert item["price_status"] == "estimated"
    assert "gallon" not in item["url"].lower()


def test_pantry_accounting_covers_owned_unpriced_shared_and_restore():
    dinner_id = dinners.create()
    dinners.set_meta(dinner_id, budget=100)
    dinners.set_course(dinner_id, "starter", dish="Mushrooms", minutes=35, cost=5)
    dinners.set_course(dinner_id, "main", dish="Lasagne", minutes=90, cost=20)
    dinners.set_recipe(dinner_id, ITALIAN_MENU["starter"])
    dinners.set_cart_item(dinner_id, "starter", "Whole brown cremini mushrooms", "1 package (8 oz)", 2.04, "Walmart", None)
    dinners.set_cart_item(dinner_id, "main", "Fresh garlic", "1 bulb (use 3 cloves)", 0.72, "Walmart", None)
    dinners.set_cart_item(dinner_id, "other", "Salt", "1 canister", None, "Walmart", None, price_status="unavailable")
    before = dinners.cart_state(dinner_id)
    mushrooms = next(item for item in before["items"] if "mushroom" in item["item"].lower())
    salt = next(item for item in before["items"] if item["item"] == "Salt")
    starter_before = next(course["cost"] for course in dinners.menu(dinner_id)["courses"] if course["course"] == "starter")
    dinners.set_owned(dinner_id, mushrooms["id"], True)
    after = dinners.cart_state(dinner_id)
    assert after["purchase_total"] == round(before["purchase_total"] - 2.04, 2)
    assert after["unpriced_count"] == 1
    starter_after = next(course["cost"] for course in dinners.menu(dinner_id)["courses"] if course["course"] == "starter")
    assert starter_before == 2.04
    assert starter_after == 0
    recipe = dinners.get_recipe(dinner_id, "starter")
    assert any("mushroom" in item["name"].lower() for item in recipe["ingredients"])
    dinners.set_owned(dinner_id, salt["id"], True)
    owned_unpriced = dinners.cart_state(dinner_id)
    assert owned_unpriced["purchase_total"] == after["purchase_total"]
    assert owned_unpriced["unpriced_count"] == 1
    dinners.set_owned(dinner_id, mushrooms["id"], False)
    dinners.set_owned(dinner_id, salt["id"], False)
    restored = dinners.cart_state(dinner_id)
    assert restored["purchase_total"] == before["purchase_total"]
    assert restored["owned_count"] == 0
    names = [item["item"].lower() for item in restored["items"]]
    assert names.count("fresh garlic") == 1


def test_cart_notes_drop_duplicate_prices_and_unsupported_assurances():
    note = _present_note(
        "Roma tomatoes",
        "Loose Roma tomatoes, about 92 cents/lb. Not a peanut product. Check the produce bag if prepacked.",
    )
    assert "92 cents" not in note
    assert "Not a peanut product" not in note
    assert "Check the produce bag if prepacked" in note
    oil = _present_note(
        "Extra virgin olive oil",
        "Shared across starter, main, and side. About 6 tbsp total. Not peanut oil. Read the bottle for peanut or shared-facility warnings.",
    )
    assert "Not peanut oil" in oil
    assert "shared-facility warnings" in oil
    assert _present_quantity("Whole milk", "1 quart (recipe uses about 1.5 cups)") == "1 quart"
