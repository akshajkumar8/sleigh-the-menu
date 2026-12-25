"""Deterministic grocery-list construction from saved recipes."""
from __future__ import annotations

from . import dinners, price_catalog
from .recipes import ingredient_name, retailer_search_url

FALLBACK_NOTE = "Estimated from the fallback price catalog"


def _quantity(ingredient: dict) -> str:
    line = str(ingredient.get("line") or "").strip()
    if line:
        return line
    quantity = str(ingredient.get("quantity") or "").strip()
    unit = str(ingredient.get("unit") or "").strip()
    name = ingredient_name(ingredient)
    return " ".join(part for part in (quantity, unit) if part) or name


def fill_cart_from_recipes(did: str) -> dict:
    """Add any missing recipe ingredients as unpriced cart lines. Never invents a price."""
    existing = {str(item.get("item") or "").strip().lower() for item in dinners.cart_state(did)["items"]}
    added = 0
    for course, recipe in dinners.list_recipes(did).items():
        for ingredient in recipe.get("ingredients") or []:
            name = ingredient_name(ingredient)
            if not name or name.lower() in existing:
                continue
            quantity = _quantity(ingredient)
            dinners.set_cart_item(
                did,
                course,
                name,
                quantity,
                None,
                "Walmart",
                retailer_search_url("Walmart", name),
                None,
                price_status="unavailable",
            )
            existing.add(name.lower())
            added += 1
    cart = dinners.cart_state(did)
    cart["added_from_recipes"] = added
    return cart


def apply_fallback_prices(did: str) -> dict:
    """Fill still-unpriced cart lines from the maintained catalog. Never marks a price verified."""
    applied = 0
    for item in dinners.cart_state(did)["items"]:
        if item.get("price") is not None:
            continue
        entry = price_catalog.lookup(item.get("item") or "", item.get("quantity"))
        if not entry:
            continue
        dinners.set_cart_item(
            did,
            item["course"],
            item["item"],
            item["quantity"],
            entry["price"],
            item.get("store") or "Walmart",
            item.get("url"),
            f"{FALLBACK_NOTE} for {entry['package']}.",
            price_status="estimated",
        )
        applied += 1
    cart = dinners.cart_state(did)
    cart["fallback_applied"] = applied
    return cart


def menu_and_recipes_ready(did: str) -> bool:
    menu = dinners.menu(did)
    if menu["is_empty"] or not all(course.get("dish") for course in menu["courses"]):
        return False
    recipes = dinners.list_recipes(did)
    return all(course in recipes and (recipes[course].get("ingredients") or []) for course in ("starter", "main", "side", "dessert"))
