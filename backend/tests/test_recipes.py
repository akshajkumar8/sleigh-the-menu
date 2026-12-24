import json

from app import dinners
from app.recipes import (
    extract_source,
    ingredient_is_complete,
    natural_ingredient_line,
    naturalize_recipe,
    normalize_ingredient,
    recipe_payload,
    validate_recipe,
)
from app.tools import set_recipe
from tests.fixtures import ITALIAN_MENU, TOMATO_BRUSCHETTA, VANILLA_PANNA_COTTA


def test_bruschetta_keeps_stored_units():
    recipe = naturalize_recipe(TOMATO_BRUSCHETTA)
    lines = [item["line"] for item in recipe["ingredients"]]
    assert lines == [
        "¾ lb ripe tomatoes",
        "1 clove garlic, minced",
        "1 tsp extra-virgin olive oil",
        "½ tsp balsamic vinegar",
        "4 fresh basil leaves, thinly sliced",
        "¼ tsp sea salt",
        "⅛ tsp black pepper, freshly ground",
        "½ baguette",
        "2 tbsp olive oil",
    ]
    assert all(item.get("unit") for item in recipe["ingredients"])
    assert recipe["source_name"] == "example.com"
    assert recipe["source_url"].startswith("https://example.com/")
    assert "https://" not in recipe["description"]
    assert validate_recipe(recipe) == []


def test_separate_cream_quantities_are_preserved():
    recipe = naturalize_recipe(VANILLA_PANNA_COTTA)
    cream = [item for item in recipe["ingredients"] if item["item"] == "heavy cream"]
    assert [item["line"] for item in cream] == ["¼ cup heavy cream", "¾ cup heavy cream"]
    assert recipe["ingredients"][2]["line"] == "¼ vanilla bean"
    assert recipe["ingredients"][3]["line"] == "1 pinch kosher salt"


def test_missing_units_are_not_invented_and_fail_validation():
    bare = {"item": "garlic", "quantity": "1", "notes": "minced"}
    assert ingredient_is_complete(bare) is False
    line = normalize_ingredient(bare)["line"]
    assert "clove" not in line
    assert validate_recipe({"ingredients": [bare]}) == ["missing measurement for garlic"]


def test_set_recipe_rejects_missing_units():
    dinner_id = dinners.create()
    result = set_recipe(
        {"dinner_id": dinner_id},
        "starter",
        "Tomato and Basil Bruschetta",
        [{"item": "ripe tomatoes", "quantity": "0.75"}],
        ["Dice the tomatoes."],
    )
    assert "error" in result
    assert dinners.get_recipe(dinner_id, "starter") is None


def test_set_recipe_accepts_structured_measurements():
    dinner_id = dinners.create()
    result = set_recipe(
        {"dinner_id": dinner_id},
        "starter",
        TOMATO_BRUSCHETTA["dish"],
        TOMATO_BRUSCHETTA["ingredients"],
        TOMATO_BRUSCHETTA["steps"],
        description=TOMATO_BRUSCHETTA["description"],
        servings=2,
        prep_minutes=15,
        cook_minutes=8,
        rest_minutes=10,
    )
    assert result.get("ok") is True
    recipe = dinners.get_recipe(dinner_id, "starter")
    assert recipe["ingredients"][0]["line"] == "¾ lb ripe tomatoes"
    assert recipe["source_name"] == "example.com"


def test_source_extraction_ignores_non_urls():
    source = extract_source("A simple tomato toast for two.")
    assert source["source_url"] is None
    recipe = recipe_payload(
        "starter",
        "Toast",
        description="A simple tomato toast for two.",
        ingredients=[{"name": "bread", "quantity": "2", "unit": "slice"}],
    )
    assert recipe["source_url"] is None


def test_recipe_lines_are_natural_and_parsley_is_scaled():
    expected = {
        ("1/2 onion", "Yellow onion"): "½ yellow onion",
        ("1 small", "Whole carrots"): "1 small carrot",
        ("1 stalk", "Celery stalk"): "1 celery stalk",
        ("1 leaf", "Bay leaves"): "1 bay leaf",
        ("6 sheets", "No-boil lasagna sheets"): "6 no-boil lasagna sheets",
        ("to taste", "Salt"): "Salt, to taste",
        ("to taste", "Black pepper"): "Black pepper, to taste",
    }
    for (quantity, name), line in expected.items():
        assert natural_ingredient_line(quantity, name) == line
    starter = ITALIAN_MENU["starter"]
    parsley = next(item for item in starter["ingredients"] if "parsley" in item["name"].lower())
    assert "tablespoon" in parsley["line"]
    assert "bunch" not in parsley["line"]
    main_lines = [item["line"] for item in ITALIAN_MENU["main"]["ingredients"]]
    assert "½ yellow onion" in main_lines
    assert "1 small carrot" in main_lines
    assert "1 celery stalk" in main_lines
    assert "1 bay leaf" in main_lines
    assert "6 no-boil lasagna sheets" in main_lines
    assert "Salt, to taste" in main_lines
    assert "Black pepper, to taste" in main_lines


def test_recipe_ingredients_match_structured_recipe():
    dinner_id = dinners.create()
    dinners.set_recipe(dinner_id, ITALIAN_MENU["dessert"])
    recipe = dinners.get_recipe(dinner_id, "dessert")
    names = [item["name"].lower() for item in recipe["ingredients"]]
    assert any("sugar" in name for name in names)
    assert any("vanilla" in name for name in names)
    assert recipe["chill_minutes"] == 240
    assert "chilling" in recipe["time_label"]
    assert all("safe for" not in note.lower() for note in recipe["dietary_notes"])


def test_no_absolute_allergy_claims_in_recipe_notes():
    dinner_id = dinners.create()
    for recipe in ITALIAN_MENU.values():
        dinners.set_recipe(dinner_id, recipe)
    blob = json.dumps(dinners.list_recipes(dinner_id)).lower()
    assert "safe for" not in blob
    assert "verify ingredients, packaging, and cross-contact" in blob
