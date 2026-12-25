"""Authoritative structured recipes shared by the menu, cart, and recipe modal."""
from __future__ import annotations

import json
import re
from urllib.parse import quote_plus, urlparse

COURSES = ["starter", "main", "side", "dessert"]

CATEGORY_RULES = (
    ("Pantry", ("breadcrumb", "crushed tomato", "canned", "lasagna", "gelatin", "flour", "sugar", "oil", "rice", "chickpea", "cranberr", "pasta", "stock")),
    ("Produce", ("mushroom", "parsley", "onion", "carrot", "celery", "garlic", "broccolini", "fennel", "orange", "lemon", "tomato", "potato", "lettuce")),
    ("Meat and seafood", ("sausage", "beef", "pork", "chicken", "turkey", "lamb", "shrimp", "fish")),
    ("Dairy", ("milk", "cream", "mozzarella", "parmesan", "butter", "cheese", "yogurt")),
    ("Herbs and seasonings", ("salt", "pepper", "bay", "vanilla", "flakes", "seasoning", "herb", "spice")),
)


def categorize(item: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    text = (item or "").lower()
    for label, needles in CATEGORY_RULES:
        if any(needle in text for needle in needles):
            return label
    return "Other"


def classify_link(url: str | None) -> str:
    if not url:
        return "none"
    lowered = url.lower()
    if "/search" in lowered or "searchterm=" in lowered or "search?" in lowered:
        return "search"
    if any(token in lowered for token in ("/ip/", "/p/", "/product", "/products/")):
        return "product"
    return "search"


def retailer_name(store: str | None) -> str:
    text = (store or "").strip().lower()
    if "target" in text:
        return "Target"
    return "Walmart"


_FRACTION_CHARS = "½¼¾⅓⅔⅛⅜⅝⅞⅕⅖⅗⅘⅙⅚"
_AMOUNT = (
    rf"(?:\d+\s+\d+/\d+|\d+/\d+|\d+[{_FRACTION_CHARS}]|"
    rf"[{_FRACTION_CHARS}]|\d+(?:\.\d+)?(?!\s*%))"
)
_SEARCH_UNIT = (
    r"(?:fl\.?\s*oz|fluid ounces?|ounces?|oz|pounds?|lbs?|"
    r"tablespoons?|tbsp|teaspoons?|tsp|cups?|pints?|quarts?|gallons?|"
    r"milliliters?|ml|liters?|grams?|kilograms?|kg|"
    r"cloves?|cans?|packages?|pkgs?|bags?|boxes?|jars?|bottles?|"
    r"bunche?s?|heads?|stalks?|sprigs?|slices?|pieces?|"
    r"loaves|loaf|pinches|pinch|dashes?|sticks?|cartons?|"
    r"containers?|envelopes?|packets?)"
)
_QTY_UNIT = re.compile(rf"\b{_AMOUNT}\s*(?:-|to|–)?\s*(?:{_AMOUNT})?\s*{_SEARCH_UNIT}\b", re.I)
_BARE_AMOUNT = re.compile(rf"\b{_AMOUNT}\b")
_PREP_FOR_SEARCH = re.compile(
    r"\b(?:thinly sliced|finely chopped|finely diced|freshly ground|"
    r"plus more to taste|to taste|as needed|for serving|for garnish|"
    r"chopped|minced|sliced|diced|peeled|juiced|drained|melted|"
    r"softened|beaten|divided|packed|sifted|trimmed|halved|"
    r"quartered|cubed|julienned|zested|torn|crumbled|rinsed|optional)\b",
    re.I,
)
_PLACEHOLDER_PRODUCT = re.compile(r"example|placeholder|invented|/p/x(?:/|$)|/ip/x(?:/|$)", re.I)


def _dedupe_search_name(text: str) -> str:
    words = [word for word in text.split() if word]
    if not words:
        return ""
    for size in range(len(words) // 2, 0, -1):
        if len(words) % size:
            continue
        chunk = words[:size]
        repeats = len(words) // size
        if repeats > 1 and chunk * repeats == words:
            return " ".join(chunk)
    collapsed = [words[0]]
    for word in words[1:]:
        if word.lower() != collapsed[-1].lower():
            collapsed.append(word)
    return " ".join(collapsed)


def clean_search_name(text: str | None) -> str:
    """Return a retailer search term from an ingredient name or leaked recipe line."""
    value = re.sub(r"\s+", " ", str(text or "").strip())
    if not value:
        return ""
    value = re.sub(r"\([^)]*\)", " ", value)
    value = _PREP_FOR_SEARCH.sub(" ", value)
    value = _QTY_UNIT.sub(" ", value)
    value = _BARE_AMOUNT.sub(" ", value)
    value = re.sub(r"[,:;]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" -/")
    return _dedupe_search_name(value)


def search_query(item: str, quantity: str | None = None) -> str:
    name = clean_search_name(item)
    if name:
        return name
    return clean_search_name(quantity)


def retailer_search_url(store: str | None, item: str, quantity: str | None = None) -> str:
    query = quote_plus(search_query(item, quantity))
    if retailer_name(store) == "Target":
        return f"https://www.target.com/s?searchTerm={query}"
    return f"https://www.walmart.com/search?q={query}"


def _product_slug(url: str) -> str:
    path = (urlparse(url).path or "").lower()
    return re.sub(r"[^a-z0-9]+", " ", path)


def verified_product_url(url: str | None, item: str) -> bool:
    """Keep a direct product page only when the URL identity matches the ingredient."""
    if not url or classify_link(url) != "product" or not str(url).startswith(("http://", "https://")):
        return False
    if _PLACEHOLDER_PRODUCT.search(url):
        return False
    tokens = [token for token in re.findall(r"[a-z0-9]+", search_query(item).lower()) if len(token) > 2]
    if not tokens:
        return False
    slug = _product_slug(url)
    return all(token in slug for token in tokens)


def grocery_url(store: str | None, item: str, quantity: str | None = None, url: str | None = None) -> str:
    """Keep a verified product URL. Rebuild search links from the clean ingredient name."""
    if verified_product_url(url, item):
        return str(url)
    return retailer_search_url(store, item, quantity)


def link_label(kind: str, store: str | None = None) -> str:
    if kind in {"product", "search"}:
        return f"Search {retailer_name(store)}"
    return "Link unavailable"


FRACTIONS = (("1/2", "½"), ("1/4", "¼"), ("3/4", "¾"), ("1/3", "⅓"), ("2/3", "⅔"))
KNOWN_LINES = {
    ("1/2 onion", "yellow onion"): "½ yellow onion",
    ("½ onion", "yellow onion"): "½ yellow onion",
    ("1 small", "whole carrots"): "1 small carrot",
    ("1 small", "carrot"): "1 small carrot",
    ("1 stalk", "celery stalk"): "1 celery stalk",
    ("1 stalk", "celery"): "1 celery stalk",
    ("1 leaf", "bay leaves"): "1 bay leaf",
    ("1 leaf", "bay leaf"): "1 bay leaf",
    ("6 sheets", "no-boil lasagna sheets"): "6 no-boil lasagna sheets",
    ("to taste", "salt"): "Salt, to taste",
    ("to taste", "black pepper"): "Black pepper, to taste",
    ("to taste", "crushed red pepper flakes"): "Crushed red pepper flakes, to taste",
    ("1 bunch, chopped", "italian parsley"): "2 tablespoons chopped Italian parsley",
    ("1 bunch chopped", "italian parsley"): "2 tablespoons chopped Italian parsley",
    ("pinch", "salt"): "Pinch of salt",
}
SINGULAR_FOODS = {
    "whole carrots": "carrot",
    "carrots": "carrot",
    "bay leaves": "bay leaf",
    "yellow onions": "yellow onion",
    "fennel bulbs": "fennel bulb",
    "navel oranges": "navel orange",
    "roma tomatoes": "roma tomato",
    "lemons": "lemon",
}


def pretty_quantity(quantity: str) -> str:
    text = quantity or ""
    for src, dst in FRACTIONS:
        text = text.replace(src, dst)
    return text


DECIMAL_AMOUNTS = {
    "0.125": "⅛",
    "0.25": "¼",
    "0.5": "½",
    "0.75": "¾",
    "0.333": "⅓",
    "0.67": "⅔",
    "1.5": "1½",
    "2.5": "2½",
    "3.5": "3½",
}
UNIT_CANON = {
    "teaspoon": "tsp", "teaspoons": "tsp", "tsp": "tsp",
    "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsp": "tbsp",
    "cup": "cup", "cups": "cup",
    "pound": "lb", "pounds": "lb", "lb": "lb", "lbs": "lb",
    "ounce": "oz", "ounces": "oz", "oz": "oz",
    "fluid ounce": "fl oz", "fl oz": "fl oz",
    "clove": "clove", "cloves": "clove",
    "leaf": "leaf", "leaves": "leaf",
    "sprig": "sprig", "sprigs": "sprig",
    "loaf": "loaf", "loaves": "loaf",
    "bean": "bean", "beans": "bean",
    "pinch": "pinch", "pinches": "pinch",
    "slice": "slice", "slices": "slice",
    "whole": "whole",
    "small": "small",
    "can": "can", "cans": "can",
    "bag": "bag", "bags": "bag",
    "bunch": "bunch",
}
UNIT_PLURALS = {
    "cup": "cups", "clove": "cloves", "leaf": "leaves", "sprig": "sprigs",
    "loaf": "loaves", "bean": "beans", "pinch": "pinches", "slice": "slices",
    "can": "cans", "bag": "bags",
}
MEASURE_WORDS = re.compile(
    r"\b(tsp|teaspoons?|tbsp|tablespoons?|cups?|lb|lbs|pounds?|oz|ounces?|fl oz|cloves?|leaves|leaf|sprigs?|pinch|pinches|loaf|loaves|bunch|can|cans|bag|bags|bean|beans|slices?)\b",
    re.I,
)
PREP_WORDS = re.compile(
    r"\b(thinly sliced|finely diced|freshly ground|minced|chopped|sliced|drained|crushed|peeled|diced|juiced)\b",
    re.I,
)
SOURCE_NAMES = {
    "simplyrecipes.com": "Simply Recipes",
    "billyparisi.com": "Chef Billy Parisi",
    "recipesfromitaly.com": "Recipes from Italy",
    "girlversusdough.com": "Girl Versus Dough",
}


def pretty_amount(quantity: str | None) -> str:
    text = str(quantity or "").strip()
    if text in DECIMAL_AMOUNTS:
        return DECIMAL_AMOUNTS[text]
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return pretty_quantity(text)


def ingredient_name(item: dict) -> str:
    return str(item.get("name") or item.get("item") or "").strip()


def quantity_has_unit(quantity: str | None) -> bool:
    text = str(quantity or "").strip()
    if not text:
        return False
    if text.lower() in {"to taste", "as needed", "pinch"}:
        return True
    return bool(re.search(r"[A-Za-z]", text) or MEASURE_WORDS.search(text))


def ingredient_is_complete(item: dict) -> bool:
    name = ingredient_name(item)
    quantity = str(item.get("quantity") or "").strip()
    unit = str(item.get("unit") or "").strip()
    if not name or not quantity:
        return False
    if quantity.lower() in {"to taste", "as needed", "pinch"}:
        return True
    return bool(unit) or quantity_has_unit(quantity)


AMOUNT_VALUES = {
    "⅛": 0.125, "¼": 0.25, "⅓": 1 / 3, "½": 0.5, "⅔": 2 / 3, "¾": 0.75,
    "1½": 1.5, "2½": 2.5, "3½": 3.5,
}


def amount_number(amount: str) -> float | None:
    if amount in AMOUNT_VALUES:
        return AMOUNT_VALUES[amount]
    try:
        return float(amount)
    except ValueError:
        return None


def display_unit(unit: str, amount: str) -> str:
    canon = UNIT_CANON.get(unit.strip().lower(), unit.strip().lower())
    if canon in {"whole"}:
        return ""
    if canon in {"tsp", "tbsp", "lb", "oz", "fl oz", "small"}:
        return canon
    number = amount_number(amount)
    if number is not None and number > 1:
        return UNIT_PLURALS.get(canon, canon)
    return canon


def preparation_phrase(notes: str | None) -> str:
    text = notes or ""
    if re.search(r"\bor\b", text, re.I):
        return ""
    matches = [match.group(1).lower() for match in PREP_WORDS.finditer(text)]
    if not matches:
        return ""
    matches.sort(key=len, reverse=True)
    return matches[0]


def natural_ingredient_line(
    quantity: str | None,
    name: str | None,
    line: str | None = None,
    unit: str | None = None,
    notes: str | None = None,
) -> str:
    qty = (quantity or "").strip()
    food = (name or "").strip()
    known = KNOWN_LINES.get((qty.lower(), food.lower()))
    if known and not unit:
        return known
    if not qty:
        return food
    low_qty = qty.lower()
    if low_qty in {"to taste", "as needed"}:
        titled = food[:1].upper() + food[1:] if food else "Seasoning"
        return f"{titled}, to taste"
    if low_qty == "pinch" and not unit:
        return f"Pinch of {food.lower()}" if food else "Pinch of salt"
    amount = pretty_amount(qty)
    food_display = food[:1].lower() + food[1:] if food[:1].isupper() and food and not food.isupper() else food
    unit_text = (unit or "").strip()
    if unit_text:
        shown_unit = display_unit(unit_text, amount)
        canon = UNIT_CANON.get(unit_text.lower(), unit_text.lower())
        if canon == "small":
            base = f"{amount} small {food_display}".strip()
        elif canon == "whole":
            base = f"{amount} {food_display}".strip()
        elif canon in {"leaf", "leaves"} and re.search(r"\bleaves?\b", food_display, re.I):
            base = f"{amount} {food_display}".strip()
        elif canon == "loaf" and food_display:
            base = f"{amount} {food_display}".strip()
        elif canon == "bean" and re.search(r"\bbeans?\b", food_display, re.I):
            base = f"{amount} {food_display}".strip()
        else:
            base = f"{amount} {shown_unit} {food_display}".strip()
    else:
        pretty = pretty_quantity(qty)
        amount_one = bool(re.match(r"^(1|½|a|an|one)\b", pretty.lower())) or pretty.lower().startswith("1 small")
        if amount_one and food.lower() in SINGULAR_FOODS:
            food_display = SINGULAR_FOODS[food.lower()]
        embedded = re.sub(r"^[\d½¼¾⅓⅔./\s]+", "", pretty.lower()).strip()
        embedded_word = bool(embedded and food_display and re.search(rf"\b{re.escape(embedded)}\b", food_display.lower()))
        if embedded_word:
            amount_only = pretty[: len(pretty) - len(embedded)].strip() if pretty.lower().endswith(embedded) else pretty
            if embedded in {"small", "clove", "cloves", "stalk", "stalks", "leaf", "leaves", "sheet", "sheets", "bunch", "can", "cans", "bag", "bags"}:
                base = f"{pretty} {food_display}".strip()
            else:
                base = f"{amount_only} {food_display}".strip()
        elif food_display and food_display.lower() in pretty.lower():
            base = pretty
        else:
            base = f"{pretty} {food_display}".strip()
    prep = preparation_phrase(notes)
    if prep and prep not in base.lower():
        return f"{base}, {prep}"
    return base


def extract_source(description: str | None) -> dict:
    text = str(description or "").strip()
    match = re.search(r"https?://[^\s)]+", text)
    if not match:
        return {"description": text, "source_url": None, "source_name": None}
    url = match.group(0).rstrip(".,;")
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return {"description": text, "source_url": None, "source_name": None}
    cleaned = re.sub(r"\s*:?\s*" + re.escape(url), "", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" :")
    return {
        "description": cleaned,
        "source_url": url,
        "source_name": SOURCE_NAMES.get(host) or host,
    }


def normalize_ingredient(item: dict) -> dict:
    row = dict(item)
    name = ingredient_name(row)
    quantity = str(row.get("quantity") or "").strip()
    unit = str(row.get("unit") or "").strip()
    notes = str(row.get("notes") or row.get("preparation") or "").strip()
    if name.lower() == "italian parsley" and "bunch" in quantity.lower():
        quantity = "2 tablespoons, chopped"
        unit = unit or "tbsp"
    row["name"] = name
    row["item"] = row.get("item") or name
    row["quantity"] = quantity
    if unit:
        row["unit"] = unit
    if notes:
        row["notes"] = notes
    row["line"] = natural_ingredient_line(quantity, name, None, unit or None, notes or None)
    return row


def validate_recipe(recipe: dict | None) -> list[str]:
    issues = []
    if not recipe:
        return ["recipe is missing"]
    ingredients = recipe.get("ingredients") or []
    if not ingredients:
        issues.append("recipe has no ingredients")
    for item in ingredients:
        if not ingredient_is_complete(item):
            issues.append(f"missing measurement for {ingredient_name(item) or 'ingredient'}")
    return issues


def naturalize_recipe(recipe: dict | None) -> dict | None:
    if not recipe:
        return recipe
    ingredients = [normalize_ingredient(item) for item in recipe.get("ingredients") or []]
    notes = []
    for note in recipe.get("dietary_notes") or []:
        text = str(note)
        lowered = text.lower()
        if "safe for" in lowered or "peanut-free" in lowered or "allergen-free" in lowered:
            text = "Verify ingredients, packaging, and cross-contact before serving."
        notes.append(text)
    if notes and not any("packaging" in note.lower() or "cross-contact" in note.lower() for note in notes):
        notes.append("Verify ingredients, packaging, and cross-contact before serving.")
    source = extract_source(recipe.get("description"))
    updated = dict(recipe)
    updated["ingredients"] = ingredients
    updated["dietary_notes"] = notes
    updated["description"] = source["description"]
    if source["source_url"]:
        updated["source_url"] = source["source_url"]
        updated["source_name"] = source["source_name"]
    elif recipe.get("source_url"):
        updated["source_url"] = recipe.get("source_url")
        updated["source_name"] = recipe.get("source_name")
    return updated


def minutes_label(prep=None, cook=None, rest=None, chill=None, total=None, fallback=None) -> str:
    active = total if total is not None else fallback
    if active is None:
        parts = [v for v in (prep, cook) if v]
        active = sum(parts) if parts else None
    if active is None:
        label = ""
    elif active >= 60:
        hours, mins = divmod(int(active), 60)
        label = f"{hours} hr" + (f" {mins} min" if mins else "")
    else:
        label = f"{int(active)} min"
    extras = []
    if rest:
        extras.append("resting")
    if chill:
        extras.append("chilling")
    if extras:
        return (label + " + " if label else "") + " and ".join(extras)
    return label


def recipe_payload(
    course: str,
    dish: str,
    *,
    description: str = "",
    servings: int = 2,
    prep_minutes: int | None = None,
    cook_minutes: int | None = None,
    rest_minutes: int | None = None,
    chill_minutes: int | None = None,
    ingredients: list[dict] | None = None,
    steps: list[str] | None = None,
    dietary_notes: list[str] | None = None,
) -> dict:
    ingredients = [normalize_ingredient(item) for item in (ingredients or [])]
    source = extract_source(description)
    description = source["description"]
    steps = steps or []
    prep = prep_minutes or 0
    cook = cook_minutes or 0
    rest = rest_minutes or 0
    chill = chill_minutes or 0
    total = prep + cook + rest + chill
    return {
        "course": course,
        "dish": dish,
        "description": description,
        "source_url": source["source_url"],
        "source_name": source["source_name"],
        "servings": servings,
        "prep_minutes": prep_minutes,
        "cook_minutes": cook_minutes,
        "rest_minutes": rest_minutes,
        "chill_minutes": chill_minutes,
        "total_minutes": total or None,
        "time_label": minutes_label(prep_minutes, cook_minutes, rest_minutes, chill_minutes, prep + cook if (prep or cook) else None),
        "ingredients": ingredients,
        "steps": steps,
        "dietary_notes": dietary_notes or [],
    }


def ingredient(name: str, quantity: str, courses: list[str] | None = None, line: str | None = None) -> dict:
    return {
        "name": name,
        "quantity": quantity,
        "courses": courses or [],
        "line": natural_ingredient_line(quantity, name, line),
    }


def dumps(recipe: dict) -> str:
    return json.dumps(recipe)


def loads(raw: str | None) -> dict | None:
    if not raw:
        return None
    return json.loads(raw)
