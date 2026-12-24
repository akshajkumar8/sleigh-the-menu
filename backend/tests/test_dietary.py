import asyncio

from app.dietary import (
    Allergy,
    GuestReply,
    apply_safety_net,
    extract_guest_reply,
    extract_reply,
    menu_conflicts,
    merge_reply,
    validate_extracted_reply,
)
from app.settings import settings
from tests.fixtures import REPLY_1, REPLY_2, SHORT_SYNTHETIC_REPLY, SYNTHETIC_REPLY


def allergy_names(reply):
    return [allergy.ingredient for allergy in reply.allergies]


def test_synthetic_reply_keeps_only_the_stated_peanut_allergy():
    reply = extract_reply(SYNTHETIC_REPLY)
    assert reply.attendance == "attending"
    assert reply.diet == "non_vegetarian"
    assert allergy_names(reply) == ["peanuts"]
    assert reply.allergies[0].severity == "severe"
    assert "tree nuts" in reply.explicitly_denied_allergies
    assert set(reply.foods_eaten) >= {"chicken", "fish", "shrimp"}
    assert set(cuisine.lower() for cuisine in reply.preferred_cuisines) >= {"italian", "indian", "asian"}
    assert "zucchini" in reply.disliked_ingredients
    assert reply.course_preferences["dessert"]["avoid"] == ["chocolate", "fruit"]
    assert reply.requires_clarification is False
    assert reply.clarification_question is None
    assert "shrimp" not in allergy_names(reply) and "fish" not in allergy_names(reply)


def test_short_synthetic_reply_matches_expected_profile():
    reply = extract_reply(SHORT_SYNTHETIC_REPLY)
    assert reply.attendance == "attending"
    assert reply.diet == "non_vegetarian"
    assert set(reply.preferred_foods) >= {"chicken", "fish", "shrimp"}
    assert allergy_names(reply) == ["peanuts"]
    assert reply.allergies[0].severity == "severe"
    assert "tree nuts" in reply.explicitly_denied_allergies
    assert reply.requires_clarification is False
    modeled = GuestReply(
        attendance="attending",
        diet="non_vegetarian",
        allergies=[
            Allergy(ingredient="peanuts", severity="severe", evidence="I have a severe peanut allergy"),
            Allergy(ingredient="fish", severity="severe", evidence="enjoy chicken, fish and shrimp"),
            Allergy(ingredient="shrimp", severity="severe", evidence="enjoy chicken, fish and shrimp"),
        ],
        foods_eaten=["chicken", "fish", "shrimp"],
        extraction_method="grok",
    )
    checked = validate_extracted_reply(modeled, SHORT_SYNTHETIC_REPLY)
    assert allergy_names(checked) == ["peanuts"]
    assert checked.allergies[0].severity == "severe"
    assert set(checked.preferred_foods) >= {"chicken", "fish", "shrimp"}
    assert checked.requires_clarification is False


def test_keyword_window_cannot_append_allergies_onto_model_output():
    modeled = GuestReply(
        attendance="attending",
        diet="non_vegetarian",
        allergies=[Allergy(ingredient="peanut", severity="severe", confirmed=True, evidence="I have a severe peanut allergy")],
        explicitly_denied_allergies=["tree nuts"],
        foods_eaten=["chicken", "fish", "shrimp"],
        extraction_method="grok",
    )
    checked = apply_safety_net(modeled, SYNTHETIC_REPLY)
    assert allergy_names(checked) == ["peanuts"]
    assert checked.requires_clarification is False
    invented = GuestReply(
        attendance="attending",
        diet="non_vegetarian",
        allergies=[
            Allergy(ingredient="peanuts", severity="severe", evidence="I have a severe peanut allergy"),
            Allergy(ingredient="shrimp", severity="severe", evidence="enjoy chicken, fish and shrimp"),
            Allergy(ingredient="fish", severity="severe", evidence="enjoy chicken, fish and shrimp"),
        ],
        foods_eaten=["chicken", "fish", "shrimp"],
    )
    cleaned = validate_extracted_reply(invented, SYNTHETIC_REPLY)
    assert allergy_names(cleaned) == ["peanuts"]
    assert cleaned.requires_clarification is False


def test_unseen_allergy_examples_are_not_hardcoded_to_one_menu():
    cases = [
        ("I love salmon and lobster. I have a severe dairy allergy.", ["dairy"], []),
        ("I eat eggs, cheese, chicken and beef. I'm allergic to sesame.", ["sesame"], []),
        ("I'm vegetarian and love peanut butter, but I'm allergic to strawberries.", ["strawberries"], []),
        ("I have a severe shrimp allergy. Chicken and fish are fine.", ["shrimp"], []),
        ("I'm allergic to peanuts and cashews. I love shrimp.", ["peanuts", "cashews"], []),
        ("I love Thai food. I can't have peanuts because of an allergy. I eat fish and shellfish regularly.", ["peanuts"], []),
        ("I have no allergies. I love seafood, nuts, chocolate, milk, eggs, and strawberries.", [], []),
        ("I don't eat meat, but I eat fish. I have no allergies.", [], []),
        ("I enjoy chocolate and strawberries, but please avoid peanuts because I'm severely allergic.", ["peanuts"], []),
        ("I hate mushrooms. I'm allergic to dairy. I love shrimp.", ["dairy"], []),
        ("I love fish but I'm allergic to shellfish.", ["shellfish"], []),
        ("I have severe allergies to peanuts and shrimp.", ["peanuts", "shrimp"], []),
        ("I have a peanut allergy but no tree nut allergies.", ["peanuts"], ["tree nuts"]),
    ]
    for text, expected, denied in cases:
        reply = extract_reply(text)
        assert allergy_names(reply) == expected, text
        for item in denied:
            assert item in reply.explicitly_denied_allergies, text
        assert reply.requires_clarification is False, text

    vegetarian = extract_reply("I'm vegetarian and love peanut butter, but I'm allergic to strawberries.")
    assert vegetarian.diet == "vegetarian"
    assert "peanuts" not in allergy_names(vegetarian)
    dairy = extract_reply("I love salmon and lobster. I have a severe dairy allergy.")
    assert dairy.allergies[0].severity == "severe"
    assert "salmon" not in allergy_names(dairy) and "lobster" not in allergy_names(dairy)
    shrimp = extract_reply("I have a severe shrimp allergy. Chicken and fish are fine.")
    assert "chicken" not in allergy_names(shrimp) and "fish" not in allergy_names(shrimp)
    mushrooms = extract_reply("I hate mushrooms. I'm allergic to dairy. I love shrimp.")
    assert "mushrooms" in mushrooms.disliked_foods
    assert "shrimp" in mushrooms.foods_eaten
    fish = extract_reply("I don't eat meat, but I eat fish. I have no allergies.")
    assert "fish" in fish.foods_eaten
    assert fish.allergies == []


def test_other_persons_allergy_is_not_assigned_to_the_sender():
    reply = extract_reply("My peanut allergy is severe, and my brother is allergic to fish. We both enjoy chicken.")
    assert allergy_names(reply) == ["peanuts"]
    assert reply.allergies[0].severity == "severe"
    assert "fish" not in allergy_names(reply)
    assert "brother" in reply.companion_notes.lower()
    assert "chicken" in reply.foods_eaten


def test_explicit_contradiction_keeps_the_allergy_and_asks():
    reply = extract_reply("I love shrimp but I am allergic to shrimp.")
    assert allergy_names(reply) == ["shrimp"]
    assert reply.requires_clarification is True
    assert "shrimp" in (reply.clarification_question or "")


def test_mock_extraction_path_matches_rule_validation(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", True)
    reply = asyncio.run(extract_guest_reply(SYNTHETIC_REPLY))
    assert allergy_names(reply) == ["peanuts"]
    assert reply.requires_clarification is False


def test_allergy_and_dislike_are_distinguished():
    allergy = extract_reply("I'm allergic to peanuts.")
    assert allergy.allergies[0].ingredient == "peanuts"
    dislike = extract_reply("I hate peanuts.")
    assert dislike.allergies == [] and "peanuts" in dislike.disliked_foods
    declined = extract_reply("I can't make it anymore.")
    assert declined.attendance == "declined"
    previous = extract_reply("I have a severe tree nut allergy.").model_dump()
    merged = merge_reply(previous, extract_reply("I can have dairy now."))
    assert any(allergy.ingredient == "tree nuts" for allergy in merged.allergies)
    assert merged.requires_clarification


def test_nonvegetarian_is_not_vegetarian():
    for text in ("I'm non-vegetarian.", "I'm not vegetarian.", "I'm NON-vegetarian and eat chicken, fish and shrimp."):
        reply = extract_reply(text)
        assert reply.diet == "non_vegetarian"
        assert "vegetarian" not in reply.dietary_restrictions


def test_vegetarian_still_applies():
    reply = extract_reply("I'm a vegetarian.")
    assert reply.diet == "vegetarian"
    assert "vegetarian" in reply.dietary_restrictions
    mixed = extract_reply("I'm not vegan, but I am vegetarian.")
    assert mixed.diet == "vegetarian"
    assert "vegan" not in mixed.dietary_restrictions


def test_peanut_is_not_generic_nuts_or_tree_nuts():
    reply = extract_reply("I'm allergic to peanuts.")
    names = allergy_names(reply)
    assert names == ["peanuts"]
    assert "nuts" not in names and "tree nuts" not in names
    assert reply.requires_clarification is False


def test_denied_tree_nut_allergy_and_shrimp_consumption():
    reply = extract_reply(REPLY_2)
    names = allergy_names(reply)
    assert names == ["peanuts"]
    assert reply.allergies[0].severity == "severe"
    assert "tree nuts" in reply.explicitly_denied_allergies
    assert "shellfish" not in names and "shrimp" not in names
    assert reply.diet == "non_vegetarian"
    assert set(reply.foods_eaten) >= {"chicken", "fish", "shrimp"}


def test_preference_is_not_allergy_and_dessert_exclusions_stay_on_dessert():
    love = extract_reply("I love shrimp but hate mushrooms.")
    assert love.allergies == []
    assert "mushrooms" in love.disliked_foods
    dessert = extract_reply("I don't like chocolate or fruits for dessert.")
    assert dessert.allergies == []
    assert dessert.course_preferences["dessert"]["avoid"] == ["chocolate", "fruit"]
    fruit = extract_reply("I don't like fruit for dessert.")
    assert fruit.course_preferences["dessert"]["avoid"] == ["fruit"]


def test_dislike_is_not_allergy_and_lactose_is_intolerance():
    dislike = extract_reply("I don't like peanuts.")
    assert dislike.allergies == []
    lactose = extract_reply("I'm lactose intolerant.")
    assert "lactose" in lactose.intolerances
    assert lactose.allergies == []


def test_cuisine_preferences_and_corrections_merge():
    first = extract_reply(REPLY_1)
    assert first.diet == "non_vegetarian"
    assert allergy_names(first) == ["peanuts"]
    assert set(first.preferred_cuisines) >= {"italian", "indian", "asian"}
    second = extract_reply(REPLY_2)
    merged = merge_reply(first.model_dump(), second)
    assert merged.diet == "non_vegetarian"
    assert allergy_names(merged) == ["peanuts"]
    assert merged.allergies[0].severity == "severe"
    assert "tree nuts" in merged.explicitly_denied_allergies
    assert "zucchini" in merged.disliked_ingredients
    assert merged.requires_clarification is False
    later = extract_reply("My allergy is severe.")
    kept = merge_reply(extract_reply("I love Italian food and I'm allergic to peanuts.").model_dump(), later)
    assert "italian" in kept.preferred_cuisines
    assert any(allergy.ingredient == "peanuts" for allergy in kept.allergies)


def test_follow_up_preserves_confirmed_allergy_and_conflict_is_not_silent():
    first = extract_reply(SHORT_SYNTHETIC_REPLY)
    thanks = extract_reply("Thanks, looking forward to dinner.")
    merged = merge_reply(first.model_dump(), thanks)
    assert allergy_names(merged) == ["peanuts"]
    assert merged.allergies[0].severity == "severe"
    conflict = extract_reply("I don't have a peanut allergy.")
    kept = merge_reply(first.model_dump(), conflict)
    assert any(allergy.ingredient == "peanuts" for allergy in kept.allergies)
    assert kept.requires_clarification is True


def test_duplicate_and_out_of_order_replies_do_not_corrupt_profile():
    from app import dinners

    dinner_id = dinners.create(mode="live")
    guest_id = dinners.upsert_guest(dinner_id, "Sarah", "sarah@example.com")
    first = extract_reply("I love Italian food and I'm allergic to peanuts.")
    first.message_id = "m1"
    first.received_at = 10
    dinners.save_reply(guest_id, first.model_dump(), first.attendance)
    older = extract_reply("I'm vegetarian.")
    older.message_id = "m0"
    older.received_at = 5
    merged = merge_reply(first.model_dump(), older)
    assert any(allergy.ingredient == "peanuts" for allergy in merged.allergies)
    assert merged.diet != "vegetarian" or "vegetarian" not in merged.dietary_restrictions or merged.message_id == "m1"


def test_semantic_dietary_cases():
    cases = [
        ("I eat chicken, fish and shrimp.", lambda reply: reply.allergies == [] and set(reply.foods_eaten) >= {"chicken", "fish", "shrimp"}),
        ("I'm allergic to shrimp.", lambda reply: any(allergy.ingredient == "shrimp" for allergy in reply.allergies)),
        ("I have a peanut allergy, but I don't have a tree nut allergy.", lambda reply: any(allergy.ingredient == "peanuts" for allergy in reply.allergies) and "tree nuts" in reply.explicitly_denied_allergies),
        ("I don't have any food allergies.", lambda reply: reply.allergies == [] and "all" in reply.explicitly_denied_allergies),
        ("I'm allergic to peanuts but my wife isn't.", lambda reply: any(allergy.ingredient == "peanuts" for allergy in reply.allergies)),
        ("My wife is vegetarian, but I'm not.", lambda reply: reply.diet != "vegetarian"),
        ("I can eat everything except pork.", lambda reply: reply.diet != "vegetarian" and "pork" in reply.disliked_ingredients),
        ("I love Indian food, particularly chicken biryani.", lambda reply: "indian" in reply.preferred_cuisines and any("biryani" in food for food in reply.preferred_foods)),
        ("I have no restrictions, but I would prefer something without red meat.", lambda reply: reply.allergies == [] and "red meat" in reply.disliked_ingredients),
        ("Actually, I meant peanuts, not tree nuts.", lambda reply: any(allergy.ingredient == "peanuts" for allergy in reply.allergies) and "tree nuts" in reply.explicitly_denied_allergies),
        ("My wife is vegetarian, but I'm not.", lambda reply: reply.diet != "vegetarian" and "vegetarian" not in reply.dietary_restrictions),
        ("I'm pescatarian and allergic to shellfish.", lambda reply: reply.diet == "pescatarian" and any(allergy.ingredient == "shellfish" for allergy in reply.allergies)),
        ("I used to be vegetarian, but now I eat chicken and fish.", lambda reply: reply.diet == "non_vegetarian"),
        ("I'm allergic to nuts.", lambda reply: reply.requires_clarification is True),
    ]
    for text, check in cases:
        reply = extract_reply(text)
        assert check(reply), text


def test_menu_validation_flags_confirmed_conflicts():
    guest = {"reply": extract_reply(REPLY_1).model_dump()}
    assert "zucchini" in menu_conflicts([guest], ["Zucchini bake"], [])
    assert "dessert:fruit" in menu_conflicts([guest], ["Olive oil citrus cake"], ["Olive oil citrus cake"])
    assert menu_conflicts([guest], ["Lemon Rosemary Chicken", "Vanilla Panna Cotta"], ["Vanilla Panna Cotta"]) == []
