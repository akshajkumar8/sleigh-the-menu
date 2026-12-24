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
)

_WORD = re.compile(r"[a-z0-9]+")


def _normalize(text: str) -> str:
    return " ".join(_WORD.findall((text or "").lower()))


def _phrase_in(alias: str, name: str) -> bool:
    if not alias or not name:
        return False
    if alias == name:
        return True
    return f" {alias} " in f" {name} "


def lookup(item: str) -> dict | None:
    """Return the longest matching catalog entry for an ingredient name."""
    name = _normalize(item)
    if not name:
        return None
    best = None
    best_len = 0
    for entry in CATALOG:
        aliases = (entry["name"],) + tuple(entry.get("aliases") or ())
        for alias in aliases:
            key = _normalize(alias)
            if _phrase_in(key, name) and len(key) > best_len:
                best = entry
                best_len = len(key)
    return best
