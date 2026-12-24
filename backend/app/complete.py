"""One completion update per finished dinner revision."""
from __future__ import annotations

from . import dinners
from .recipes import ingredient_name


def _money(value) -> str:
    return f"${float(value):.2f}"


def cart_ready(did: str) -> bool:
    menu = dinners.menu(did)
    cart = dinners.cart_state(did)
    if menu["is_empty"] or not all(course.get("dish") for course in menu["courses"]):
        return False
    recipes = dinners.list_recipes(did)
    if all(course in recipes and (recipes[course].get("ingredients") or []) for course in ("starter", "main", "side", "dessert")):
        needed = {
            ingredient_name(ingredient).lower()
            for recipe in recipes.values()
            for ingredient in recipe.get("ingredients") or []
            if ingredient_name(ingredient)
        }
        present = {str(item.get("item") or "").strip().lower() for item in cart["items"]}
        if needed and needed <= present:
            return True
    courses = {item["course"] for item in cart["items"]}
    return bool(cart["items"]) and {"starter", "main", "side", "dessert"} <= courses


def _unavailable_clause(count: int) -> str:
    noun = "item" if count == 1 else "items"
    verb = "has" if count == 1 else "have"
    return f"{count} {noun} {verb} unavailable prices"


def completion_chat(did: str) -> str:
    details = dinners.dinner_details(did)
    menu = dinners.menu(did)
    cart = dinners.cart_state(did)
    cuisine = details.get("cuisine") or "Christmas"
    diners = details.get("diner_count") or menu.get("guest_count") or 2
    diner_word = "diner" if diners == 1 else "diners"
    budget = menu.get("budget")
    total = cart.get("purchase_total") or 0
    unpriced = int(cart.get("unpriced_count") or 0)
    if unpriced:
        price = (
            f"I've put together four courses and a shopping list with a priced subtotal of {_money(total)}. "
            f"{_unavailable_clause(unpriced)}, so I cannot confirm the dinner is within budget yet."
        )
    else:
        price = f"I've put together four courses and a shopping list estimated at {_money(total)}"
        if budget is not None:
            remaining = round(float(budget) - float(total), 2)
            price += f", leaving {_money(remaining)} of your {_money(budget)} budget"
        price += "."
    return (
        f"Your {cuisine} Christmas dinner for {diners} {diner_word} is ready! {price} "
        "Select any dish to see its recipe, or open the cart to review your groceries. Merry Christmas! 🎄"
    )


def completion_shopper(did: str) -> str:
    cart = dinners.cart_state(did)
    total = cart.get("purchase_total") or 0
    unpriced = int(cart.get("unpriced_count") or 0)
    if unpriced:
        return (
            f"Your shopping list has {len(cart['items'])} items. "
            f"The priced subtotal is {_money(total)}. "
            f"{_unavailable_clause(unpriced)}."
        )
    return (
        f"Your shopping list is ready with {len(cart['items'])} items "
        f"and an estimated total of {_money(total)}."
    )


def _sync_completion_messages(did: str) -> None:
    chat = completion_chat(did)
    shopper = completion_shopper(did)
    existing_chat = dinners.last_completion_chat(did)
    existing_shopper = dinners.last_completion_shopper(did)
    if existing_chat:
        if existing_chat[1] != chat:
            dinners.replace_chat_text(did, existing_chat[0], chat)
    else:
        dinners.add_chat(did, "assistant", "Chef Santa", chat)
    if existing_shopper:
        if existing_shopper[1] != shopper:
            dinners.replace_hq_text(did, existing_shopper[0], shopper)
    else:
        dinners.post_hq(did, "shopper", shopper)
        dinners.post_hq(did, "chef_santa", "All four courses are ready to review. Merry Christmas!")


def maybe_complete(did: str, *, announce: bool = True) -> bool:
    if not cart_ready(did):
        return False
    dinners.clear_error(did)
    dinners.set_workflow(did, "dinner_ready")
    dinners.set_status(did, "Dinner ready")
    revision = dinners.revision(did)
    already = dinners.completion_revision(did) == revision
    if announce:
        if already:
            _sync_completion_messages(did)
        else:
            dinners.add_chat(did, "assistant", "Chef Santa", completion_chat(did))
            dinners.post_hq(did, "shopper", completion_shopper(did))
            dinners.post_hq(did, "chef_santa", "All four courses are ready to review. Merry Christmas!")
    dinners.set_completion_revision(did, revision)
    return True
