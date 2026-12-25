from urllib.parse import parse_qs, unquote_plus, urlparse

from app import dinners, grocery
from app.recipes import grocery_url, retailer_search_url, search_query


def _query(url: str) -> str:
    parsed = urlparse(url)
    values = parse_qs(parsed.query)
    raw = (values.get("q") or values.get("searchTerm") or [""])[0]
    return unquote_plus(raw)


def test_search_query_uses_clean_ingredient_name():
    assert search_query("vegetable broth", "2½ cups vegetable broth") == "vegetable broth"
    assert search_query("yellow onion", "½ yellow onion") == "yellow onion"
    assert search_query("garlic", "3 cloves, minced") == "garlic"
    assert retailer_search_url("Walmart", "vegetable broth", "2½ cups vegetable broth") == (
        "https://www.walmart.com/search?q=vegetable+broth"
    )


def test_unicode_and_ascii_fractions_are_removed_from_search():
    assert search_query("vegetable broth 2½ cups vegetable broth") == "vegetable broth"
    assert search_query("2½ cups vegetable broth") == "vegetable broth"
    assert search_query("2 1/2 cups vegetable broth") == "vegetable broth"
    assert search_query("1/2 yellow onion") == "yellow onion"
    assert search_query("¾ cup jasmine rice") == "jasmine rice"


def test_duplicate_ingredient_names_are_collapsed():
    assert search_query("vegetable broth vegetable broth") == "vegetable broth"
    assert search_query("coconut milk", "1 can coconut milk") == "coconut milk"


def test_preparation_instructions_are_removed_from_search():
    assert search_query("garlic, minced") == "garlic"
    assert search_query("Italian parsley, chopped") == "Italian parsley"
    assert search_query("yellow onion, diced") == "yellow onion"
    assert search_query("lime, juiced") == "lime"
    assert search_query("basil leaves, thinly sliced") == "basil leaves"


def test_product_descriptors_are_preserved():
    assert search_query("extra virgin olive oil", "2 tbsp") == "extra virgin olive oil"
    assert search_query("extra-virgin olive oil") == "extra-virgin olive oil"
    assert search_query("unsalted butter", "4 tbsp unsalted butter") == "unsalted butter"
    assert search_query("gluten-free pasta", "8 oz") == "gluten-free pasta"
    assert search_query("low sodium vegetable broth", "2 cups") == "low sodium vegetable broth"
    assert search_query("coconut milk", "13.5 oz can") == "coconut milk"
    assert search_query("Whole milk", "1 quart") == "Whole milk"
    assert search_query("crushed tomatoes", "1 can") == "crushed tomatoes"


def test_search_urls_are_encoded():
    walmart = retailer_search_url("Walmart", "macaroni & cheese")
    target = retailer_search_url("Target", "crème fraîche")
    assert walmart == "https://www.walmart.com/search?q=macaroni+%26+cheese"
    assert _query(walmart) == "macaroni & cheese"
    assert " " not in target
    assert _query(target) == "crème fraîche"
    assert target.startswith("https://www.target.com/s?searchTerm=")


def test_verified_product_links_are_preserved_and_placeholders_are_not():
    verified = "https://www.walmart.com/ip/Great-Value-Unsalted-Butter-16-oz/10450114"
    assert grocery_url("Walmart", "unsalted butter", "4 tbsp", verified) == verified
    placeholder = grocery_url(
        "Walmart",
        "Whole brown cremini mushrooms",
        "1 package (8 oz)",
        "https://www.walmart.com/ip/example-mushrooms/10001",
    )
    assert placeholder == "https://www.walmart.com/search?q=Whole+brown+cremini+mushrooms"
    mismatched = grocery_url(
        "Walmart",
        "vegetable broth",
        "2 cups",
        "https://www.walmart.com/ip/Great-Value-Unsalted-Butter-16-oz/10450114",
    )
    assert mismatched == "https://www.walmart.com/search?q=vegetable+broth"


def test_existing_saved_carts_rebuild_malformed_search_urls():
    dinner_id = dinners.create()
    dinners.set_cart_item(
        dinner_id,
        "main",
        "vegetable broth",
        "2½ cups vegetable broth",
        None,
        "Walmart",
        "https://www.walmart.com/search?q=vegetable+broth",
        price_status="unavailable",
    )
    dinners._x(
        "UPDATE cart SET url=? WHERE dinner_id=?",
        ("https://www.walmart.com/search?q=vegetable+broth+2½+cups+vegetable+broth", dinner_id),
    )
    item = dinners.cart_state(dinner_id)["items"][0]
    assert item["item"] == "vegetable broth"
    assert item["quantity"] == "2½ cups vegetable broth"
    assert item["url"] == "https://www.walmart.com/search?q=vegetable+broth"
    assert item["link_label"] == "Search Walmart"
    stored = dinners._q("SELECT quantity, url FROM cart WHERE dinner_id=?", (dinner_id,))[0]
    assert stored[0] == "2½ cups vegetable broth"
    assert stored[1] == "https://www.walmart.com/search?q=vegetable+broth"


def test_new_recipe_cart_lines_search_clean_names_and_keep_measurements():
    dinner_id = dinners.create(mode="live")
    dinners.set_recipe(
        dinner_id,
        {
            "course": "main",
            "dish": "Thai soup",
            "ingredients": [
                {"name": "vegetable broth", "item": "vegetable broth", "quantity": "2.5", "unit": "cup", "line": "2½ cups vegetable broth"},
                {"name": "coconut milk", "item": "coconut milk", "quantity": "1", "unit": "can", "line": "1 can coconut milk"},
                {"name": "low sodium soy sauce", "item": "low sodium soy sauce", "quantity": "2", "unit": "tbsp", "line": "2 tbsp low sodium soy sauce"},
            ],
        },
    )
    cart = grocery.fill_cart_from_recipes(dinner_id)
    broth = next(item for item in cart["items"] if item["item"] == "vegetable broth")
    milk = next(item for item in cart["items"] if item["item"] == "coconut milk")
    soy = next(item for item in cart["items"] if item["item"] == "low sodium soy sauce")
    assert broth["quantity"] == "2½ cups vegetable broth"
    assert broth["url"] == "https://www.walmart.com/search?q=vegetable+broth"
    assert milk["url"] == "https://www.walmart.com/search?q=coconut+milk"
    assert soy["url"] == "https://www.walmart.com/search?q=low+sodium+soy+sauce"
    assert all("cup" not in item["url"] and "tbsp" not in item["url"] for item in cart["items"])
