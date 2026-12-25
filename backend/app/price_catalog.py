"""Maintained fallback grocery prices for common US supermarket packages.

These figures are estimated US grocery prices for typical package sizes. They
are not verified retailer quotes and must never be labeled as verified.
"""
from __future__ import annotations

import re

# Typical US grocery package estimates. Update this table when maintaining prices.
# price is the estimated USD cost of one package, not a live retailer quote.
CATALOG: tuple[dict, ...] = (
    {"name": "salt", "aliases": ("salt", "sea salt", "kosher salt", "table salt"), "package": "26 oz canister", "price": 1.28},
    {"name": "black pepper", "aliases": ("black pepper", "ground black pepper", "peppercorns"), "package": "3 oz jar", "price": 3.48},
    {"name": "olive oil", "aliases": ("olive oil", "extra-virgin olive oil", "extra virgin olive oil"), "package": "16.9 oz bottle", "price": 6.48},
    {"name": "butter", "aliases": ("butter", "unsalted butter", "salted butter"), "package": "1 lb package", "price": 4.48},
    {"name": "flour", "aliases": ("flour", "all-purpose flour", "all purpose flour"), "package": "5 lb bag", "price": 2.98},
    {"name": "sugar", "aliases": ("sugar", "granulated sugar", "white sugar"), "package": "4 lb bag", "price": 3.48},
    {"name": "milk", "aliases": ("milk", "whole milk", "2% milk"), "package": "1 gallon", "price": 3.68},
    {"name": "heavy cream", "aliases": ("heavy cream", "heavy whipping cream", "whipping cream"), "package": "1 pint", "price": 3.98},
    {"name": "eggs", "aliases": ("eggs", "large eggs"), "package": "12 count carton", "price": 3.28},
    {"name": "garlic", "aliases": ("garlic", "fresh garlic", "garlic clove", "garlic cloves"), "package": "3-count pack", "price": 1.48},
    {"name": "yellow onion", "aliases": ("yellow onion", "onion", "onions", "yellow onions"), "package": "3 lb bag", "price": 2.98},
    {"name": "tomatoes", "aliases": ("tomatoes", "ripe tomatoes", "roma tomatoes", "tomato"), "package": "1 lb", "price": 2.48},
    {"name": "crushed tomatoes", "aliases": ("crushed tomatoes", "canned crushed tomatoes"), "package": "28 oz can", "price": 2.18},
    {"name": "parmesan", "aliases": ("parmesan", "grated parmesan", "parmesan cheese"), "package": "8 oz tub", "price": 4.48},
    {"name": "mozzarella", "aliases": ("mozzarella", "whole milk mozzarella", "mozzarella cheese"), "package": "8 oz package", "price": 3.48},
    {"name": "ground beef", "aliases": ("ground beef", "ground beef 80/20", "beef"), "package": "1 lb package", "price": 6.48},
    {"name": "ground pork", "aliases": ("ground pork", "pork"), "package": "1 lb package", "price": 4.98},
    {"name": "italian sausage", "aliases": ("italian sausage", "mild ground italian sausage", "sausage"), "package": "1 lb package", "price": 4.48},
    {"name": "chicken", "aliases": ("chicken", "chicken thighs", "chicken breast", "boneless chicken"), "package": "1.5 lb package", "price": 6.98},
    {"name": "rice", "aliases": ("rice", "long-grain rice", "long grain rice", "white rice"), "package": "2 lb bag", "price": 2.48},
    {"name": "pasta", "aliases": ("pasta", "spaghetti", "penne"), "package": "16 oz box", "price": 1.48},
    {"name": "lasagna sheets", "aliases": ("lasagna sheets", "no-boil lasagna sheets", "lasagna noodles"), "package": "16 oz box", "price": 2.98},
    {"name": "vanilla", "aliases": ("vanilla", "vanilla extract"), "package": "2 oz bottle", "price": 4.98},
    {"name": "vanilla bean", "aliases": ("vanilla bean", "vanilla beans"), "package": "1 bean", "price": 6.98},
    {"name": "gelatin", "aliases": ("gelatin", "unflavored gelatin"), "package": "1 oz box", "price": 2.48},
    {"name": "breadcrumbs", "aliases": ("breadcrumbs", "plain breadcrumbs"), "package": "15 oz canister", "price": 1.98},
    {"name": "parsley", "aliases": ("parsley", "italian parsley", "fresh parsley"), "package": "1 bunch", "price": 1.28},
    {"name": "mushrooms", "aliases": ("mushrooms", "cremini mushrooms", "brown cremini mushrooms", "whole brown cremini mushrooms"), "package": "8 oz package", "price": 2.48},
    {"name": "carrots", "aliases": ("carrots", "whole carrots", "carrot"), "package": "1 lb bag", "price": 1.28},
    {"name": "celery", "aliases": ("celery", "celery stalk", "celery stalks"), "package": "1 bunch", "price": 1.98},
    {"name": "bay leaves", "aliases": ("bay leaves", "bay leaf"), "package": "0.15 oz jar", "price": 2.48},
    {"name": "broccolini", "aliases": ("broccolini",), "package": "1 bunch", "price": 3.48},
    {"name": "red pepper flakes", "aliases": ("red pepper flakes", "crushed red pepper flakes", "pepper flakes"), "package": "1.5 oz jar", "price": 2.48},
    {"name": "balsamic vinegar", "aliases": ("balsamic vinegar", "balsamic"), "package": "8.5 oz bottle", "price": 3.48},
    {"name": "basil", "aliases": ("basil", "fresh basil", "fresh basil leaves", "basil leaves"), "package": "0.75 oz pack", "price": 2.48},
    {"name": "baguette", "aliases": ("baguette", "french bread"), "package": "1 loaf", "price": 2.28},
    {"name": "fennel", "aliases": ("fennel", "fennel bulbs", "fennel bulb"), "package": "1 bulb", "price": 2.48},
    {"name": "oranges", "aliases": ("oranges", "navel oranges", "navel orange"), "package": "3 lb bag", "price": 4.48},
    {"name": "chickpeas", "aliases": ("chickpeas", "canned chickpeas", "garbanzo beans"), "package": "15 oz can", "price": 1.18},
    {"name": "dried cranberries", "aliases": ("dried cranberries", "cranberries"), "package": "6 oz bag", "price": 2.98},
    {"name": "lemons", "aliases": ("lemons", "lemon"), "package": "2 lb bag", "price": 3.48},
    {"name": "potatoes", "aliases": ("potatoes", "yukon potatoes", "russet potatoes"), "package": "5 lb bag", "price": 3.98},
    {"name": "rosemary", "aliases": ("rosemary", "fresh rosemary"), "package": "0.5 oz pack", "price": 2.48},
    {"name": "cinnamon", "aliases": ("cinnamon", "ground cinnamon"), "package": "2.37 oz jar", "price": 2.98},
    {"name": "chicken broth", "aliases": ("chicken broth", "chicken stock"), "package": "32 oz carton", "price": 2.48},
    {"name": "beef broth", "aliases": ("beef broth", "beef stock"), "package": "32 oz carton", "price": 2.48},
    {"name": "vegetable broth", "aliases": ("vegetable broth", "vegetable stock", "low sodium vegetable broth", "low-sodium vegetable broth"), "package": "32 oz carton", "price": 2.48},
    {"name": "coconut milk", "aliases": ("coconut milk", "canned coconut milk", "unsweetened coconut milk"), "package": "13.5 oz can", "price": 2.28},
    {"name": "coconut cream", "aliases": ("coconut cream",), "package": "13.5 oz can", "price": 2.48},
    {"name": "fish sauce", "aliases": ("fish sauce",), "package": "6.76 oz bottle", "price": 3.48},
    {"name": "soy sauce", "aliases": ("soy sauce", "low sodium soy sauce", "low-sodium soy sauce", "tamari"), "package": "15 oz bottle", "price": 2.98},
    {"name": "curry paste", "aliases": ("curry paste", "red curry paste", "green curry paste", "yellow curry paste", "thai curry paste"), "package": "4 oz jar", "price": 2.98},
    {"name": "jasmine rice", "aliases": ("jasmine rice",), "package": "2 lb bag", "price": 3.48},
    {"name": "rice noodles", "aliases": ("rice noodles", "rice noodle", "pad thai noodles"), "package": "14 oz package", "price": 2.48},
    {"name": "rice vinegar", "aliases": ("rice vinegar", "rice wine vinegar"), "package": "12 oz bottle", "price": 2.48},
    {"name": "limes", "aliases": ("limes", "lime"), "package": "1 lb bag", "price": 2.48},
    {"name": "cilantro", "aliases": ("cilantro", "fresh cilantro", "coriander leaves"), "package": "1 bunch", "price": 0.98},
    {"name": "ginger", "aliases": ("ginger", "fresh ginger", "ginger root"), "package": "4 oz", "price": 1.28},
    {"name": "thai basil", "aliases": ("thai basil", "fresh thai basil"), "package": "0.75 oz pack", "price": 2.48},
    {"name": "lemongrass", "aliases": ("lemongrass", "lemon grass"), "package": "2 stalks", "price": 1.98},
    {"name": "sesame oil", "aliases": ("sesame oil", "toasted sesame oil"), "package": "5 oz bottle", "price": 3.98},
    {"name": "brown sugar", "aliases": ("brown sugar", "light brown sugar", "dark brown sugar"), "package": "2 lb bag", "price": 2.98},
    {"name": "scallions", "aliases": ("scallions", "scallion", "green onions", "green onion"), "package": "1 bunch", "price": 0.98},
    {"name": "tofu", "aliases": ("tofu", "firm tofu", "extra firm tofu", "extra-firm tofu"), "package": "14 oz package", "price": 2.48},
    {"name": "shrimp", "aliases": ("shrimp", "raw shrimp", "large shrimp"), "package": "12 oz bag", "price": 7.98},
    {"name": "bean sprouts", "aliases": ("bean sprouts", "bean sprout"), "package": "12 oz bag", "price": 1.98},
    {"name": "thai chili", "aliases": ("thai chili", "thai chilies", "thai chile", "bird's eye chili", "birds eye chili"), "package": "2 oz pack", "price": 1.98},
)

# Generic catalog names that must not price a more specific unmatched product.
_GENERIC_BLOCKERS = {
    "milk": ("coconut", "almond", "oat", "soy", "cashew", "rice"),
    "butter": ("peanut", "almond", "cashew", "apple", "cocoa"),
    "rice": ("noodle", "noodles", "vinegar", "paper", "wine", "flour"),
    "flour": ("rice", "almond", "coconut", "chickpea", "oat"),
}

_WORD = re.compile(r"[a-z0-9]+")


def _normalize(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def _phrase_in(alias: str, name: str) -> bool:
    if not alias or not name:
        return False
    if alias == name:
        return True
    return f" {alias} " in f" {name} "


def _blocked(entry_name: str, item_name: str) -> bool:
    blockers = _GENERIC_BLOCKERS.get(entry_name) or ()
    return any(token in item_name.split() for token in blockers)


def lookup(item: str, quantity: str | None = None) -> dict | None:
    """Return the longest matching catalog entry for a cleaned ingredient name."""
    from .recipes import search_query

    name = _normalize(search_query(item, quantity) or item)
    if not name:
        return None
    best = None
    best_len = 0
    for entry in CATALOG:
        aliases = (entry["name"],) + tuple(entry.get("aliases") or ())
        for alias in aliases:
            key = _normalize(alias)
            if _phrase_in(key, name) and len(key) > best_len and not _blocked(entry["name"], name):
                best = entry
                best_len = len(key)
    return best
