"""Menu and recipe PDF export, privacy filtering, and session isolation."""
from io import BytesIO

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import cookbook, dinners
from app.main import app
from app.recipes import recipe_payload


COURSES = ("starter", "main", "side", "dessert")


def _client():
    return TestClient(app)


def _demo_ready(client=None):
    client = client or _client()
    dinner = client.post("/dinners", json={"mode": "demo"}).json()
    client.post(f"/dinners/{dinner['id']}/messages?wait=true", json={"content": "Start the demo"})
    return client, dinner["id"]


def _pdf_text(data: bytes) -> str:
    reader = PdfReader(BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _set_recipe(did, course, dish, **kwargs):
    payload = recipe_payload(
        course,
        dish,
        description=kwargs.get("description", f"{dish} for this dinner."),
        servings=kwargs.get("servings", 4),
        prep_minutes=kwargs.get("prep_minutes", 10),
        cook_minutes=kwargs.get("cook_minutes", 20),
        rest_minutes=kwargs.get("rest_minutes"),
        chill_minutes=kwargs.get("chill_minutes"),
        ingredients=kwargs.get("ingredients") or [
            {"name": "olive oil", "quantity": "2", "unit": "tbsp"},
            {"name": "salt", "quantity": "to taste"},
        ],
        steps=kwargs.get("steps") or ["Prepare the ingredients.", "Cook and serve."],
        dietary_notes=kwargs.get("dietary_notes") or ["Verify ingredients, packaging, and cross-contact before serving."],
    )
    if kwargs.get("source_url"):
        payload["source_url"] = kwargs["source_url"]
        payload["source_name"] = kwargs.get("source_name") or "Example Kitchen"
        payload["description"] = kwargs.get("description") or payload["description"]
    dinners.set_course(did, course, dish=dish, minutes=kwargs.get("minutes", 30))
    dinners.set_recipe(did, payload)
    return payload


def _complete_custom_dinner(client, dishes, cuisine=None, event_date=None, **recipe_kwargs):
    dinner = client.post("/dinners", json={"mode": "demo"}).json()
    did = dinner["id"]
    if cuisine or event_date:
        dinners.set_dinner_details(did, cuisine=cuisine, event_date=event_date, diner_count=4)
    dinners.set_meta(did, title="Christmas Dinner", serve_time="7 PM")
    for course, dish in dishes.items():
        _set_recipe(did, course, dish, **recipe_kwargs)
    return did


def test_incomplete_dinner_cannot_export_pdf():
    client = _client()
    dinner = client.post("/dinners", json={"mode": "demo"}).json()
    response = client.get(f"/dinners/{dinner['id']}/menu.pdf")
    assert response.status_code == 409
    assert "not ready" in response.json()["detail"].lower()


def test_demo_pdf_contains_menu_and_four_recipes():
    client, did = _demo_ready()
    before = dinners.list_recipes_readonly(did)
    response = client.get(f"/dinners/{did}/menu.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert "attachment;" in response.headers["content-disposition"]
    assert "Sleigh-the-Menu-" in response.headers["content-disposition"]
    assert "no-store" in response.headers["cache-control"]
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) >= 5
    text = _pdf_text(response.content)
    assert "Christmas Dinner" in text
    assert "Citrus fennel salad" in text
    assert "Tomato chickpea stew" in text
    assert "Cranberry rice pilaf" in text
    assert "Olive oil citrus cake" in text
    assert "Ingredients" in text
    assert "Instructions" in text
    assert "Fennel" in text or "fennel" in text
    assert "Sarah" not in text
    assert "john@example.com" not in text
    assert "sarah@example.com" not in text
    assert did not in text
    metadata = reader.metadata or {}
    blob = " ".join(str(value) for value in metadata.values())
    assert "Sleigh the Menu" in blob
    assert "example.com" not in blob
    assert did not in blob
    assert "/Users/" not in blob
    after = dinners.list_recipes_readonly(did)
    assert after == before


def test_pdf_export_is_limited_to_the_owning_session():
    owner, did = _demo_ready()
    other = _client()
    other.post("/dinners", json={"mode": "demo"})
    assert other.get(f"/dinners/{did}/menu.pdf").status_code == 404
    stranger = TestClient(app)
    assert stranger.get(f"/dinners/{did}/menu.pdf").status_code == 404
    assert owner.get(f"/dinners/{did}/menu.pdf").status_code == 200


def test_italian_thai_mexican_and_vegetarian_exports():
    client = _client()
    cases = [
        ("Italian", {
            "starter": "Tomato Basil Bruschetta",
            "main": "Lemon Rosemary Chicken",
            "side": "Garlic Parmesan Roasted Potatoes",
            "dessert": "Vanilla Panna Cotta",
        }),
        ("Thai", {
            "starter": "Vegetarian Tom Yum with Coconut",
            "main": "Thai Basil Tofu",
            "side": "Steamed Jasmine Rice",
            "dessert": "Mango Sticky Rice",
        }),
        ("Mexican", {
            "starter": "Roasted Poblano Soup",
            "main": "Chile-Lime Chicken",
            "side": "Cilantro Lime Rice",
            "dessert": "Cinnamon Churros",
        }),
        ("Vegetarian", {
            "starter": "Shaved Fennel Salad",
            "main": "Wild Mushroom Risotto",
            "side": "Honeyed Carrots",
            "dessert": "Olive Oil Cake",
        }),
    ]
    for cuisine, dishes in cases:
        did = _complete_custom_dinner(client, dishes, cuisine=cuisine, event_date="December 25, 2026")
        response = client.get(f"/dinners/{did}/menu.pdf")
        assert response.status_code == 200, cuisine
        text = _pdf_text(response.content)
        assert cuisine in text
        for dish in dishes.values():
            assert dish in text
        filename = response.headers["content-disposition"]
        assert cuisine in filename
        assert "2026-12-25" in filename


def test_long_names_unicode_and_multipage_recipes_are_preserved():
    client = _client()
    long_main = "Slow-Roasted Chile-Braised Short Ribs with Charred Scallion Salsa Verde"
    steps = [
        "Season the vegetables and roast them until the edges are deeply browned and fragrant.",
        "Simmer the sauce for 45 minutes at 325°F, then rest the dish for 10 minutes before serving.",
    ] + [f"Continue with carefully timed step {index} so the recipe remains complete." for index in range(3, 24)]
    did = _complete_custom_dinner(
        client,
        {
            "starter": "Citrus-Marinated Heirloom Tomato and Burrata Salad with Basil Oil",
            "main": long_main,
            "side": "Saffron Rice with Toasted Almonds",
            "dessert": "Cardamom Poached Pears",
        },
        cuisine="Mediterranean",
        ingredients=[
            {"name": "olive oil", "quantity": "½", "unit": "cup"},
            {"name": "butter", "quantity": "¼", "unit": "cup"},
            {"name": "flour", "quantity": "¾", "unit": "cup"},
            {"name": "salt", "quantity": "⅛", "unit": "tsp"},
            {"name": "stock", "quantity": "1½", "unit": "cups"},
        ],
        steps=steps,
        source_url="https://www.simplyrecipes.com/example-braise",
        source_name="Simply Recipes",
    )
    response = client.get(f"/dinners/{did}/menu.pdf")
    assert response.status_code == 200
    reader = PdfReader(BytesIO(response.content))
    assert len(reader.pages) > 5
    text = _pdf_text(response.content)
    assert long_main in text
    assert "½" in text or "1/2" in text
    assert "¼" in text or "1/4" in text
    assert "325°F" in text or "325" in text
    assert "Simply Recipes" in text
    assert "https://www.simplyrecipes.com/example-braise" not in text or "Simply Recipes" in text


def test_unavailable_prices_do_not_block_export_or_appear_in_pdf():
    client, did = _demo_ready()
    cart = dinners.cart_state(did)
    item = cart["items"][0]
    dinners.set_cart_item(did, item["course"], item["item"], item["quantity"], None, item.get("store"), item.get("url"), "Price unavailable")
    response = client.get(f"/dinners/{did}/menu.pdf")
    assert response.status_code == 200
    text = _pdf_text(response.content)
    assert "Estimated grocery" not in text
    assert "Walmart" not in text
    assert "Target" not in text
    assert "$" not in text


def test_saved_and_modified_recipes_export_the_latest_text():
    client, did = _demo_ready()
    recipe = dinners.list_recipes_readonly(did)["main"]
    recipe["dish"] = "Tomato chickpea stew with lemon"
    recipe["steps"] = list(recipe["steps"]) + ["Finish with a squeeze of lemon."]
    dinners.set_recipe(did, recipe)
    restored = client.get(f"/dinners/{did}").json()
    assert restored["recipes"]["main"]["dish"] == "Tomato chickpea stew with lemon"
    response = client.get(f"/dinners/{did}/menu.pdf")
    text = _pdf_text(response.content)
    assert "Tomato chickpea stew with lemon" in text
    assert "Finish with a squeeze of lemon." in text


def test_private_guest_details_are_stripped_from_pdf_and_metadata():
    client, did = _demo_ready()
    dinners.set_dinner_details(did, host_name="Jordan Hale")
    recipe = dinners.list_recipes_readonly(did)["starter"]
    recipe["description"] = "A salad Sarah asked for, adapted from the original."
    recipe["dietary_notes"] = [
        "John has a peanut allergy. Verify ingredients, packaging, and cross-contact before serving.",
        "Email priya@example.com if needed.",
    ]
    recipe["steps"] = list(recipe["steps"]) + ["Serve while Michael is not mentioned in the cooking steps."]
    dinners.set_recipe(did, recipe)
    response = client.get(f"/dinners/{did}/menu.pdf")
    text = _pdf_text(response.content)
    for private in ("Sarah", "John", "Priya", "Michael", "Jordan Hale", "priya@example.com", "sarah@example.com", did):
        assert private not in text
    assert "peanut" in text.lower() or "allergy" in text.lower() or "Verify ingredients" in text
    metadata = " ".join(str(value) for value in (PdfReader(BytesIO(response.content)).metadata or {}).values())
    for private in ("Sarah", "Jordan Hale", "example.com", did):
        assert private not in metadata


def test_copy_recipe_text_keeps_cooking_details_and_omits_private_data():
    recipe = recipe_payload(
        "main",
        "Thai Basil Tofu",
        description="Crisp tofu with Thai basil.",
        servings=2,
        prep_minutes=10,
        cook_minutes=17,
        ingredients=[
            {"name": "extra-firm tofu", "quantity": "14", "unit": "oz"},
            {"name": "garlic", "quantity": "2", "unit": "clove", "notes": "minced"},
            {"name": "Thai basil", "quantity": "1", "unit": "cup"},
            {"name": "soy sauce", "quantity": "2", "unit": "tbsp"},
        ],
        steps=["Drain and press the tofu.", "Cut the tofu into evenly sized cubes."],
        dietary_notes=["Verify ingredients, packaging, and cross-contact before serving."],
    )
    recipe["source_url"] = "https://www.simplyrecipes.com/thai-basil-tofu"
    text = cookbook.copy_recipe_text(recipe, tokens=["Sarah", "sarah@example.com"])
    assert text.startswith("Thai Basil Tofu\nMain Course")
    assert "Serves: 2" in text
    assert "Preparation time: 10 minutes" in text
    assert "INGREDIENTS" in text
    assert "14 oz extra-firm tofu" in text
    assert "INSTRUCTIONS" in text
    assert "1. Drain and press the tofu." in text
    assert "SOURCE" in text
    assert "https://www.simplyrecipes.com/thai-basil-tofu" in text
    assert "Sarah" not in text
    assert "{" not in text
    assert "<" not in text


def test_filename_uses_dinner_details_without_private_data():
    name = cookbook.export_filename({
        "title": "Christmas Dinner",
        "cuisine": "Thai",
        "event_date": "December 25, 2026",
    })
    assert name == "Sleigh-the-Menu-Thai-Christmas-Dinner-2026-12-25.pdf"
    assert "@" not in name
