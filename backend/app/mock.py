"""Scripted run for MOCK_LLM=1: reproduces the 'Sleigh the Menu' flow through the same dinners.* functions real tools use.
Guests/time/budget are parsed from the user's message the way the frontend does; dishes are scripted."""
import asyncio
import re
from urllib.parse import quote_plus

from . import dinners, hostverify, mailbox, workflow
from .recipes import recipe_payload
from .guests import host_confirmed, parse_guest_entries
from .settings import settings

SCRIPT = [  # course, dish, minutes, cost, chef line, shopper line
    ("starter", "Citrus fennel salad", 20, 4.62, "Starter: Citrus fennel salad. It stays clear of every restriction in the inbox.",
     "Citrus fennel salad is about $4.62. I am keeping a running total."),
    ("main", "Chickpea tomato stew", 40, 7.21, "Main: Chickpea tomato stew. It stays clear of every restriction in the inbox.",
     "Chickpea tomato stew is about $7.21. I am keeping a running total."),
    ("side", "Cranberry rice pilaf", 30, 4.34, "Side: Cranberry rice pilaf. It stays clear of every restriction in the inbox.",
     "Cranberry rice pilaf is about $4.34. I am keeping a running total."),
    ("dessert", "Olive oil citrus cake", 55, 4.27, "Dessert: Olive oil citrus cake. It stays clear of every restriction in the inbox.",
     "Olive oil citrus cake is about $4.27. I am keeping a running total."),
]
MOCK_NOTE = "Example price (mock mode). The link opens a retailer search page, not a verified product page."
CART = {  # course -> (item, quantity, price, store, search term); line prices sum to each course's scripted cost
    "starter": [("Fennel bulbs", "2 bulbs", 2.98, "Walmart", "fennel"), ("Navel oranges", "3 lb bag", 1.64, "Target", "navel oranges")],
    "main": [("Canned chickpeas (15 oz)", "2 cans", 2.18, "Target", "chickpeas"), ("Crushed tomatoes (28 oz)", "1 can", 2.49, "Walmart", "crushed tomatoes"),
             ("Yellow onions", "2 onions", 1.34, "Target", "yellow onions"), ("Garlic", "1 head", 1.20, "Walmart", "garlic")],
    "side": [("Long-grain rice (2 lb)", "1 bag", 2.12, "Walmart", "long grain rice"), ("Dried cranberries (5 oz)", "1 bag", 2.22, "Target", "dried cranberries")],
    "dessert": [("Extra-virgin olive oil (8.5 oz)", "1 bottle", 2.99, "Walmart", "olive oil"), ("Lemons", "3 lemons", 1.28, "Target", "lemons")],
}
ITALIAN_SCRIPT = [
    ("starter", "Tomato Basil Bruschetta", 20, 4.40, "Starter: Tomato Basil Bruschetta.", "Bruschetta ingredients are on the list."),
    ("main", "Lemon Rosemary Chicken", 45, 9.80, "Main: Lemon Rosemary Chicken.", "Chicken and herbs are on the list."),
    ("side", "Garlic Parmesan Roasted Potatoes", 40, 3.60, "Side: Garlic Parmesan Roasted Potatoes.", "Potatoes and garlic are on the list."),
    ("dessert", "Vanilla Panna Cotta", 25, 4.10, "Dessert: Vanilla Panna Cotta.", "Cream and vanilla are on the list."),
]
ITALIAN_CART = {
    "starter": [("Roma tomatoes", "4 tomatoes", 2.20, "Target", "roma tomatoes"), ("Baguette", "1 loaf", 2.20, "Walmart", "baguette")],
    "main": [("Chicken thighs", "1.5 lb", 6.40, "Walmart", "chicken thighs"), ("Fresh rosemary", "1 pack", 1.80, "Target", "rosemary"), ("Lemons", "2 lemons", 1.60, "Target", "lemons")],
    "side": [("Yukon potatoes", "2 lb", 2.40, "Walmart", "yukon potatoes"), ("Parmesan", "4 oz", 1.20, "Target", "parmesan")],
    "dessert": [("Heavy cream", "1 pint", 2.80, "Target", "heavy cream"), ("Vanilla", "1 bottle", 1.30, "Walmart", "vanilla extract")],
}


MOCK_RECIPES = {
    "Citrus fennel salad": {
        "description": "Shaved fennel and orange with a simple citrus dressing.",
        "prep": 20, "cook": 0,
        "steps": [
            "Trim the fennel and slice it thinly.",
            "Peel the oranges and cut them into segments.",
            "Toss the fennel and orange together and serve cold.",
        ],
    },
    "Chickpea tomato stew": {
        "description": "Chickpeas simmered with tomatoes, onion, and garlic.",
        "prep": 15, "cook": 25,
        "steps": [
            "Soften the onion and garlic.",
            "Add the crushed tomatoes and chickpeas.",
            "Simmer until the stew thickens, then taste and serve.",
        ],
    },
    "Tomato chickpea stew": {
        "description": "Chickpeas simmered with tomatoes, onion, and garlic.",
        "prep": 15, "cook": 25,
        "steps": [
            "Soften the onion and garlic.",
            "Add the crushed tomatoes and chickpeas.",
            "Simmer until the stew thickens, then taste and serve.",
        ],
    },
    "Cranberry rice pilaf": {
        "description": "Rice cooked until fluffy and finished with dried cranberries.",
        "prep": 10, "cook": 20,
        "steps": [
            "Rinse the rice.",
            "Cook the rice until tender.",
            "Fold in the cranberries and serve.",
        ],
    },
    "Olive oil citrus cake": {
        "description": "A simple citrus cake finished with lemon.",
        "prep": 20, "cook": 35,
        "steps": [
            "Heat the oven and prepare the pan with olive oil.",
            "Zest and juice the lemons.",
            "Bake until the cake is set, then cool before slicing.",
        ],
    },
    "Tomato Basil Bruschetta": {
        "description": "Toasted bread topped with tomatoes.",
        "prep": 15, "cook": 5,
        "steps": [
            "Toast the baguette slices.",
            "Dice the tomatoes.",
            "Spoon the tomatoes over the toast and serve.",
        ],
    },
    "Lemon Rosemary Chicken": {
        "description": "Chicken thighs roasted with lemon and rosemary.",
        "prep": 15, "cook": 30,
        "steps": [
            "Season the chicken with rosemary and lemon.",
            "Roast until the chicken is cooked through.",
            "Rest briefly and serve.",
        ],
    },
    "Garlic Parmesan Roasted Potatoes": {
        "description": "Potatoes roasted with garlic and Parmesan.",
        "prep": 15, "cook": 25,
        "steps": [
            "Cut the potatoes into chunks.",
            "Roast until golden.",
            "Finish with Parmesan and serve.",
        ],
    },
    "Vanilla Panna Cotta": {
        "description": "Cream set until just firm, flavored with vanilla.",
        "prep": 15, "cook": 10, "chill": 240,
        "steps": [
            "Warm the cream with vanilla.",
            "Pour into dishes and chill until set.",
            "Serve cold.",
        ],
    },
}


def save_mock_recipe(did: str, course: str, dish: str, minutes: int, items: list):
    ingredients = [{"name": item, "quantity": qty, "courses": [course]} for item, qty, *_rest in items]
    spec = MOCK_RECIPES.get(dish) or {}
    cook = spec.get("cook")
    prep = spec.get("prep")
    if prep is None or cook is None:
        cook = max(5, minutes // 2)
        prep = max(5, minutes - cook)
    chill = spec.get("chill")
    if chill is None and "panna cotta" in dish.lower():
        chill = 240
    dinners.set_recipe(did, recipe_payload(
        course, dish,
        description=spec.get("description") or f"{dish} for this dinner.",
        servings=dinners.diner_count(did) or 2,
        prep_minutes=prep,
        cook_minutes=cook,
        chill_minutes=chill,
        ingredients=ingredients,
        steps=spec.get("steps") or [f"Prepare the {dish.lower()} ingredients.", f"Cook and finish the {course} as planned."],
        dietary_notes=[
            "No listed allergen was identified in the proposed ingredients.",
            "Verify ingredients, packaging, and cross-contact before serving.",
        ],
    ))


def search_url(store: str, term: str) -> str:
    q = quote_plus(term)
    return f"https://www.walmart.com/search?q={q}" if store == "Walmart" else f"https://www.target.com/s?searchTerm={q}"


STOP = set("please invite email emails budget of is at around serve serving dinner for the table wish wishing coming guest guests people and a an to my our with on in pm am dollars holiday christmas feast supper family new year years send these this".split())
BUDGET_RE = r"\$\s*(\d+(?:\.\d{1,2})?)|\bbudget\s*(?:of|is|:)?\s*\$?\s*(\d+(?:\.\d{1,2})?)|\b(\d+(?:\.\d{1,2})?)\s*dollars\b"
TIME_RE = r"\b(\d{1,2}:\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm))\b"


def money(v: float) -> str:
    return "$%.2f" % v


def parse_guests(text: str) -> list[str]:
    emails = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
    rest = text
    for e in emails:
        rest = rest.replace(e, ",")
    rest = re.sub(BUDGET_RE + "|" + TIME_RE, " ", rest, flags=re.I)
    names = [e.split("@")[0].replace(".", " ").replace("_", " ") for e in emails]
    for part in re.split(r"[,;&\n]+|\band\b", rest, flags=re.I):
        words = [re.sub(r"[^A-Za-z.'-]", "", w) for w in part.split()]
        words = [w for w in words if len(w) > 1 and w.lower() not in STOP]
        if words:
            names.append(" ".join(words))
    out = []
    for n in names:
        t = n.strip().title()
        if t and t not in out:
            out.append(t)
    return out


def should_plan(text: str) -> bool:  # port of the frontend's shouldPlan()
    t = text.strip()
    is_q = t.endswith("?") or re.match(r"^(who|what|when|where|why|how|are|is|can|do|did|will|should)\b", t, re.I)
    if is_q and "@" not in t and "," not in t:
        return False
    return bool("@" in t or (re.search(r",| and ", t, re.I) and re.search(r"[a-z]", t, re.I)) or re.match(r"^(email|plan|start|build|invite)\b", t, re.I))


async def _pause(mult: float = 1.0):
    await asyncio.sleep(settings.mock_delay * mult)


async def _stream_chat(did: str, text: str):
    for w in text.split(" "):
        dinners.emit(did, "chat.token", {"text": w + " "})
        await asyncio.sleep(settings.mock_delay * 0.03)
    dinners.add_chat(did, "assistant", "Chef Santa", text)


async def handle_notes(did: str, pendings):
    """Mock stand-in for 'Chef Santa feeds a mid-run host message to the team': every note shows up in HQ, none is dropped."""
    for p in pendings:
        dinners.post_hq(did, "chef", f"Note from the host: “{p.text[:160]}”. I'll work it into the courses still to come.")


async def _notes(did: str, drain):
    if drain:
        await handle_notes(did, await drain())


def quick_reply(did: str, text: str) -> str:
    """Scripted mid-run Chef Santa reply: status questions get the live status, anything else is acknowledged and passed on."""
    done = sum(1 for c in dinners.menu(did)["courses"] if c["dish"])
    st = dinners.status(did)
    if re.search(r"\?|\b(status|progress|ready|done|how|where|what)\b", text, re.I):
        return f"Still cooking: {st.lower()}. {done} of 4 courses are on the menu so far."
    return "Got it. I've passed that to the team and they'll work it in as soon as the current step finishes."


DEMO_GUESTS = [
    ("Sarah", "vegetarian, attending, loves Italian food"),
    ("John", "peanut allergy, attending"),
    ("Priya", "lactose intolerant, attending"),
    ("Michael", "unable to attend"),
]


async def run_demo(did: str, user_text: str, drain=None):
    """Labeled demonstration. No email and no model call. Restrictions change the scripted menu."""
    if not dinners.menu(did)["is_empty"]:
        await _stream_chat(did, "The demonstration menu is already up. Start a new dinner to run it again.")
        return
    dinners.set_status(did, "Demonstration: collecting replies")
    dinners.set_meta(did, title="Christmas Dinner", serve_time="7 PM", guests=[name for name, _ in DEMO_GUESTS], budget=150)
    demo_emails = {
        "Sarah": "sarah@example.com",
        "John": "john@example.com",
        "Priya": "priya@example.com",
        "Michael": "michael@example.com",
    }
    demo_replies = {
        "Sarah": {"attendance": "attending", "diet": "vegetarian", "dietary_restrictions": ["vegetarian"], "allergies": [], "preferred_cuisines": ["Italian"], "requires_clarification": False},
        "John": {"attendance": "attending", "diet": "none", "allergies": [{"ingredient": "peanuts", "severity": "unspecified"}], "requires_clarification": False},
        "Priya": {"attendance": "attending", "diet": "none", "allergies": [], "intolerances": ["lactose"], "requires_clarification": False},
        "Michael": {"attendance": "declined", "diet": "unknown", "allergies": [], "requires_clarification": False},
    }
    for name, _note in DEMO_GUESTS:
        dinners.upsert_guest(did, name, demo_emails[name])
    await _stream_chat(did, "Demonstration only: Sarah, John, Priya, and Michael are fictional guests. No email will be sent.")
    await _pause()
    for name, note in DEMO_GUESTS:
        guest = next(item for item in dinners.guest_list(did) if item["name"] == name)
        reply = demo_replies[name]
        dinners.save_reply(guest["id"], reply, reply["attendance"])
        if reply["attendance"] == "declined":
            dinners.set_guest_status(guest["id"], "declined")
        dinners.post_hq(did, "communicator", f"Simulated reply from {name}: {note}.")
        await mailbox.maybe_acknowledge(did, guest["id"], reply, None, f"demo-{guest['id']}")
        await _pause(0.4)
    dinners.emit(did, "guests.updated", {"guests": dinners.guest_list(did), "guest_tracker": dinners.guest_tracker(did)})
    dinners.post_hq(did, "chef", "John's peanut allergy and Priya's lactose intolerance rule out the usual sides. Michael is not coming.")
    demo_script = [
        ("starter", "Citrus fennel salad", 20, 4.62),
        ("main", "Tomato chickpea stew", 40, 7.21),
        ("side", "Cranberry rice pilaf", 30, 4.34),
        ("dessert", "Olive oil citrus cake", 45, 4.27),
    ]
    for course, dish, minutes, cost in demo_script:
        dinners.post_hq(did, "chef", f"{course.capitalize()}: {dish}.")
        dinners.set_course(did, course, dish=dish, minutes=minutes)
        save_mock_recipe(did, course, dish, minutes, CART[course])
        await _pause(0.4)
        for item, qty, price, store, term in CART[course]:
            dinners.set_cart_item(did, course, item, qty, price, store, search_url(store, term), "Demonstration estimate. Not a live price.")
        dinners.set_course(did, course, cost=cost)
        await _notes(did, drain)
    total = dinners.menu(did)["total"]
    dinners.post_hq(did, "shopper", f"Demonstration cart total is {money(total)} against the $150 example budget.")
    await _stream_chat(did, f"The demonstration menu is up. Estimated cart total {money(total)}. This was not a live dinner.")
    dinners.set_status(did, "Demonstration menu ready")
    dinners.set_workflow(did, "menu_ready")


async def run(did: str, user_text: str, drain=None):
    b = re.search(BUDGET_RE, user_text, re.I)
    t = re.search(TIME_RE, user_text, re.I)
    if b or t:  # absorb details even when no guests are given yet
        dinners.set_meta(did, serve_time=t.group(1) if t else None,
                         budget=float(next(g for g in b.groups() if g)) if b else None)
    reply_plan = "all invited guests have replied" in (user_text or "").lower() or dinners.workflow(did) == "preparing_menu"
    if not dinners.menu(did)["is_empty"] and not reply_plan:
        await _stream_chat(did, "The menu is already up. Tell me what to change and I will re-sleigh it.")
        return
    if reply_plan:
        from .dietary import menu_conflicts
        guests = [guest["name"] for guest in dinners.guest_list(did)] or ["Guest"]
        cuisine = (dinners.dinner_details(did).get("cuisine") or "").lower()
        script = ITALIAN_SCRIPT if cuisine == "italian" else SCRIPT
        cart = ITALIAN_CART if cuisine == "italian" else CART
        dishes = [dish for _course, dish, *_rest in script]
        dessert = [dish for course, dish, *_rest in script if course == "dessert"]
        conflicts = menu_conflicts(dinners.guest_list(did), dishes, dessert)
        if conflicts:
            script = SCRIPT
            cart = CART
            dishes = [dish for _course, dish, *_rest in script]
            dessert = [dish for course, dish, *_rest in script if course == "dessert"]
            conflicts = menu_conflicts(dinners.guest_list(did), dishes, dessert)
        if not dinners.menu(did)["is_empty"] and not conflicts:
            current = [course["dish"] for course in dinners.menu(did)["courses"] if course.get("dish")]
            current_dessert = [course["dish"] for course in dinners.menu(did)["courses"] if course.get("course") == "dessert" and course.get("dish")]
            if current and not menu_conflicts(dinners.guest_list(did), current, current_dessert):
                dinners.set_workflow(did, "dinner_ready" if dinners.cart_state(did)["items"] else "finding_groceries")
                return
        if conflicts:
            dinners.set_status(did, "Needs review")
            dinners.set_workflow(did, "needs_review")
            await _stream_chat(did, "I need to review the menu against the confirmed guest requirements before plating it.")
            return
        dinners.set_status(did, "Preparing the menu")
        dinners.set_meta(did, guests=guests)
        await _stream_chat(did, "The replies are in. I'll sleigh the menu from the confirmed preferences.")
        for course, dish, minutes, cost, chef_line, shop_line in script:
            dinners.post_hq(did, "chef", chef_line)
            dinners.set_course(did, course, dish=dish, minutes=minutes)
            save_mock_recipe(did, course, dish, minutes, cart[course])
            await _pause(0.2)
            dinners.post_hq(did, "shopper", shop_line)
            for item, qty, price, store, term in cart[course]:
                dinners.set_cart_item(did, course, item, qty, price, store, search_url(store, term), MOCK_NOTE)
            dinners.set_course(did, course, cost=cost)
        mm = dinners.menu(did)
        await _stream_chat(did, f"The menu is up. Shopper's cart comes to {money(mm['total'])}.")
        dinners.set_workflow(did, "dinner_ready")
        dinners.set_status(did, "Dinner ready")
        return
    email_guests = parse_guest_entries(user_text)
    if dinners.workflow(did) == "awaiting_confirmation" and dinners.guest_list(did) and not host_confirmed(user_text):
        workflow.absorb_host_details(did, user_text)
        dinners.set_status(did, "Waiting for invitation confirmation")
        await _stream_chat(did, workflow.CONFIRM_REVIEW if email_guests else workflow.CONFIRM_PENDING)
        return
    if email_guests or (host_confirmed(user_text) and dinners.guest_list(did)):
        workflow.absorb_host_details(did, user_text)
        if not host_confirmed(user_text):
            dinners.set_status(did, "Waiting for invitation confirmation")
            await _stream_chat(did, workflow.CONFIRM_REVIEW)
            dinners.post_hq(did, "communicator", "Guest list is ready. Waiting for the host to confirm before any email is sent.")
            return
        if hostverify.required() and dinners.mode(did) == "live" and not hostverify.is_verified(did):
            dinners.set_status(did, "Waiting for invitation confirmation")
            await _stream_chat(did, "Verify your email address before I send invitations. I will not email guests until that check is complete.")
            return
        dinners.confirm_invites(did)
        if dinners.guest_list(did) and "replied" in (user_text or "").lower() or dinners.workflow(did) == "preparing_menu":
            guests = [guest["name"] for guest in dinners.guest_list(did)]
        elif __import__("app.agentmail", fromlist=["mock_mode"]).mock_mode() or __import__("app.mailbox", fromlist=["using_agentmail"]).using_agentmail():
            sent, failed = [], []
            for guest in dinners.guest_list(did):
                if guest["status"] not in ("invited", "replied"):
                    result = await mailbox.send_invitation(did, guest, mailbox.host_name(did))
                    if result.get("status") == "submitted":
                        sent.append(guest["name"] or "your guest")
                    else:
                        failed.append(guest["name"] or "your guest")
            if sent:
                dinners.set_workflow(did, "awaiting_replies")
                dinners.set_status(did, "Waiting for guest replies")
                dinners.post_hq(did, "communicator", "Invitations submitted. Watching for replies.")
            if sent and not failed:
                await _stream_chat(did, "I've submitted the invitations. I'll watch for replies.")
            elif sent and failed:
                await _stream_chat(did, "Some invitations were submitted. I could not submit the rest.")
            else:
                dinners.set_workflow(did, "awaiting_confirmation")
                dinners.set_status(did, "Waiting for invitation confirmation")
                await _stream_chat(did, "I could not submit the invitations. Nothing was marked as sent.")
            return
        else:
            guests = [guest["name"] for guest in dinners.guest_list(did)]
    else:
        guests = parse_guests(user_text) if should_plan(user_text) else []
    if not guests:
        await _stream_chat(did, "Share the guest email addresses here and I'll sleigh the menu.")
        return
    names = ", ".join(guests)
    dinners.set_status(did, f"Emailing {names}")
    dinners.set_meta(did, guests=guests)
    await _stream_chat(did, f"Wish received. I'll have Communicator email {names}, then I'll sleigh the menu as the replies come in.")
    await _pause()
    await _notes(did, drain)
    for g in guests:
        dinners.post_hq(did, "communicator", f"Email sent to {g} about the holiday dinner.")
        await _pause(0.5)
        dinners.post_hq(did, "communicator", f"{g} wrote back with no restrictions.")
        for guest in dinners.guest_list(did):
            if guest["name"] == g:
                reply = {"attendance": "attending", "diet": "none", "allergies": [], "requires_clarification": False, "summary": "no restrictions"}
                dinners.save_reply(guest["id"], reply, "attending")
                await mailbox.maybe_acknowledge(did, guest["id"], reply, None, f"demo-{guest['id']}")
        dinners.emit(did, "guests.updated", {"guests": dinners.guest_list(did), "guest_tracker": dinners.guest_tracker(did)})
        await _pause(0.5)
    dinners.post_hq(did, "chef", "I have the replies. I'll write one course at a time and skip anything the emails ruled out.")
    await _pause()
    for course, dish, minutes, cost, chef_line, shop_line in SCRIPT:
        dinners.post_hq(did, "chef", chef_line)
        dinners.set_course(did, course, dish=dish, minutes=minutes)
        save_mock_recipe(did, course, dish, minutes, CART[course])
        await _pause(0.7)
        dinners.post_hq(did, "shopper", shop_line)
        for item, qty, price, store, term in CART[course]:
            dinners.set_cart_item(did, course, item, qty, price, store, search_url(store, term), MOCK_NOTE)
        dinners.set_course(did, course, cost=cost)
        await _pause(0.7)
        await _notes(did, drain)
    await _notes(did, drain)
    mm = dinners.menu(did)
    dinners.post_hq(did, "shopper", f"The cart lands at {money(mm['total'])}.")
    dinners.post_hq(did, "shopper", "Cart is ready. In mock mode the links are retailer search pages with example prices; real runs use product pages found by web search.")
    dishes = ", ".join(c["dish"] for c in mm["courses"])
    await _stream_chat(did, f"The menu is up. {dishes}. Shopper's cart comes to {money(mm['total'])}.")
    dinners.set_status(did, f"Menu set for {len(guests)} guests")
