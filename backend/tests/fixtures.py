from app.recipes import ingredient, recipe_payload

GUEST_MSG = "jordan@example.com, riley@example.com. Dinner at 6:30 PM, budget $85."

SYNTHETIC_REPLY = (
    "Thanks for the invitation. I will attend. I am non-vegetarian and enjoy chicken, fish, and shrimp. "
    "I have a severe peanut allergy, and I do not have any tree nut allergies. I like Italian, "
    "Indian, and Asian food. I dislike zucchini, and I don't like chocolates or fruits for dessert."
)

SHORT_SYNTHETIC_REPLY = (
    "Thanks for the invitation. I will attend. I am non-vegetarian and enjoy chicken, fish, and shrimp. "
    "I have a severe peanut allergy, and I do not have any tree nut allergies."
)

REPLY_1 = (
    "Yes, I will attend. I am non-vegetarian and allergic to peanuts. I like Italian, "
    "Indian, and Asian food. I dislike zucchini. I don't like chocolates or fruits for dessert."
)

REPLY_2 = (
    "The peanut allergy is severe, so please avoid peanuts and peanut ingredients. "
    "I do not have any tree nut allergies. To clarify, I am non-vegetarian and I eat chicken, "
    "fish, and shrimp. I still dislike zucchini, chocolate, and fruit desserts."
)

TOMATO_BRUSCHETTA = {
    "course": "starter",
    "dish": "Tomato and Basil Bruschetta",
    "description": "Classic Italian tomato-basil toasts, scaled for two. Method adapted from Example Kitchen: https://example.com/recipes/tomato-basil-bruschetta",
    "servings": 2,
    "prep_minutes": 15,
    "cook_minutes": 8,
    "rest_minutes": 10,
    "ingredients": [
        {"item": "ripe tomatoes", "quantity": "0.75", "unit": "lb", "notes": "Roma or other ripe tomatoes, about 3 medium; for the topping", "line": "0.75 ripe tomatoes"},
        {"item": "garlic", "quantity": "1", "unit": "clove", "notes": "minced; for the tomato topping", "line": "1 garlic"},
        {"item": "extra-virgin olive oil", "quantity": "1", "unit": "tsp", "notes": "for the tomato mixture; do not substitute peanut oil", "line": "1 extra-virgin olive oil"},
        {"item": "balsamic vinegar", "quantity": "0.5", "unit": "tsp", "notes": "for the tomato mixture", "line": "0.5 balsamic vinegar"},
        {"item": "fresh basil leaves", "quantity": "4", "unit": "leaves", "notes": "thinly sliced", "line": "4 fresh basil leaves"},
        {"item": "sea salt", "quantity": "0.25", "unit": "tsp", "notes": "plus more to taste; tomatoes need salt", "line": "0.25 sea salt"},
        {"item": "black pepper", "quantity": "0.125", "unit": "tsp", "notes": "freshly ground", "line": "0.125 black pepper"},
        {"item": "baguette", "quantity": "0.5", "unit": "loaf", "notes": "Italian or French bread; about 6 slices cut 1/2 inch thick on a diagonal", "line": "0.5 baguette"},
        {"item": "olive oil", "quantity": "2", "unit": "tbsp", "notes": "for brushing the bread; do not substitute peanut oil", "line": "2 olive oil"},
    ],
    "steps": ["Dice the tomatoes.", "Toast the bread."],
}

VANILLA_PANNA_COTTA = {
    "course": "dessert",
    "dish": "Vanilla Panna Cotta",
    "description": "Vanilla cream set with gelatin, served plain for two. Adapted from Example Kitchen: https://example.com/recipes/vanilla-panna-cotta",
    "ingredients": [
        {"item": "heavy cream", "quantity": "0.25", "unit": "cup", "notes": "warmed with the milk and sugar", "line": "0.25 heavy cream"},
        {"item": "heavy cream", "quantity": "0.75", "unit": "cup", "notes": "kept cold and stirred in off the heat", "line": "0.75 heavy cream"},
        {"item": "vanilla bean", "quantity": "0.25", "unit": "bean", "notes": "optional; skip and rely on the extract to save money", "line": "0.25 vanilla bean"},
        {"item": "kosher salt", "quantity": "1", "unit": "pinch", "notes": "", "line": "1 kosher salt"},
    ],
    "steps": ["Bloom the gelatin."],
}

ITALIAN_MENU = {
    "starter": recipe_payload(
        "starter",
        "Funghi ripieni (sausage-stuffed mushrooms)",
        description="Cremini caps filled with Italian sausage, breadcrumbs, Parmesan, garlic, and parsley, then baked until the edges brown.",
        servings=2,
        prep_minutes=20,
        cook_minutes=15,
        ingredients=[
            ingredient("Whole brown cremini mushrooms", "8 oz", ["starter"], line="8 oz whole brown cremini mushrooms"),
            ingredient("Mild ground Italian sausage", "¼ lb", ["starter"], line="¼ lb mild ground Italian sausage"),
            ingredient("Plain breadcrumbs", "¼ cup", ["starter"], line="¼ cup plain breadcrumbs"),
            ingredient("Grated Parmesan", "2 tbsp", ["starter", "main"], line="2 tablespoons grated Parmesan"),
            ingredient("Fresh garlic", "1 clove", ["starter", "main", "side"], line="1 garlic clove"),
            ingredient("Italian parsley", "2 tablespoons, chopped", ["starter"], line="2 tablespoons chopped Italian parsley"),
            ingredient("Olive oil", "1 tbsp", ["starter", "main", "side"], line="1 tablespoon olive oil"),
            ingredient("Salt", "to taste", ["starter", "main", "side", "dessert"], line="Salt, to taste"),
            ingredient("Black pepper", "to taste", ["starter", "main"], line="Black pepper, to taste"),
        ],
        steps=[
            "Heat the oven to 375°F. Wipe the mushrooms and remove the stems.",
            "Cook the sausage with garlic in a little olive oil until browned.",
            "Stir in breadcrumbs, Parmesan, the chopped parsley, salt, and pepper.",
            "Fill the caps, set them in a baking dish, and bake until the mushrooms are tender and the filling is browned, about 15 minutes.",
        ],
        dietary_notes=[
            "Peanuts were not identified in the proposed ingredients.",
            "Zucchini is a recorded dislike and is not used in this dish.",
            "Verify ingredients, packaging, and cross-contact before serving.",
        ],
    ),
    "main": recipe_payload(
        "main",
        "Lasagne alla Bolognese",
        description="Beef-and-pork ragù, béchamel, no-boil sheets, mozzarella, and Parmesan.",
        servings=2,
        prep_minutes=30,
        cook_minutes=60,
        ingredients=[
            ingredient("Ground beef 80/20", "½ lb", ["main"], line="½ lb ground beef"),
            ingredient("Ground pork", "¼ lb", ["main"], line="¼ lb ground pork"),
            ingredient("Yellow onion", "½ yellow onion", ["main"], line="½ yellow onion"),
            ingredient("Whole carrots", "1 small carrot", ["main"], line="1 small carrot"),
            ingredient("Celery stalk", "1 celery stalk", ["main"], line="1 celery stalk"),
            ingredient("Crushed tomatoes", "14 oz", ["main"], line="14 oz crushed tomatoes"),
            ingredient("Whole milk", "1 cup", ["main", "dessert"], line="1 cup whole milk"),
            ingredient("Butter", "2 tbsp", ["main"], line="2 tablespoons butter"),
            ingredient("Flour", "2 tbsp", ["main"], line="2 tablespoons flour"),
            ingredient("No-boil lasagna sheets", "6 no-boil lasagna sheets", ["main"], line="6 no-boil lasagna sheets"),
            ingredient("Whole milk mozzarella", "8 oz", ["main"], line="8 oz whole-milk mozzarella"),
            ingredient("Grated Parmesan", "½ cup", ["starter", "main"], line="½ cup grated Parmesan"),
            ingredient("Olive oil", "1 tbsp", ["starter", "main", "side"], line="1 tablespoon olive oil"),
            ingredient("Bay leaves", "1 bay leaf", ["main"], line="1 bay leaf"),
            ingredient("Salt", "to taste", ["starter", "main", "side", "dessert"], line="Salt, to taste"),
            ingredient("Black pepper", "to taste", ["starter", "main"], line="Black pepper, to taste"),
        ],
        steps=[
            "Soften onion, carrot, and celery in olive oil. Add beef and pork and cook until browned.",
            "Add crushed tomatoes, the bay leaf, salt, and pepper. Simmer while you make the béchamel.",
            "Melt butter, whisk in flour, then add milk and cook until thick. Season with salt.",
            "Layer sauce, sheets, béchamel, mozzarella, and Parmesan. Bake at 375°F until bubbling, about 35 to 40 minutes.",
            "Rest the lasagna for 10 minutes before slicing.",
        ],
        dietary_notes=[
            "Peanuts were not identified in the proposed ingredients.",
            "Zucchini is a recorded dislike and is not used in this dish.",
            "Verify ingredients, packaging, and cross-contact before serving.",
        ],
    ),
    "side": recipe_payload(
        "side",
        "Broccolini aglio e olio",
        description="Broccolini blistered in olive oil with garlic and chili flakes.",
        servings=2,
        prep_minutes=5,
        cook_minutes=10,
        ingredients=[
            ingredient("Broccolini", "1 bunch", ["side"], line="1 bunch broccolini"),
            ingredient("Fresh garlic", "2 cloves", ["starter", "main", "side"], line="2 garlic cloves"),
            ingredient("Olive oil", "2 tbsp", ["starter", "main", "side"], line="2 tablespoons olive oil"),
            ingredient("Crushed red pepper flakes", "to taste", ["side"], line="Crushed red pepper flakes, to taste"),
            ingredient("Salt", "to taste", ["starter", "main", "side", "dessert"], line="Salt, to taste"),
        ],
        steps=[
            "Trim the broccolini and slice the garlic.",
            "Warm olive oil, add garlic and pepper flakes, then the broccolini.",
            "Cook until the stems are tender and the edges blister. Season with salt.",
        ],
        dietary_notes=[
            "Peanuts were not identified in the proposed ingredients.",
            "Zucchini is a recorded dislike and is not used in this dish.",
            "Verify ingredients, packaging, and cross-contact before serving.",
        ],
    ),
    "dessert": recipe_payload(
        "dessert",
        "Panna cotta al caramello",
        description="Cream set with gelatin under a simple caramel. Make it ahead so it is cold by serving time.",
        servings=2,
        prep_minutes=20,
        cook_minutes=10,
        chill_minutes=240,
        ingredients=[
            ingredient("Heavy whipping cream", "1½ cups", ["dessert"], line="1½ cups heavy whipping cream"),
            ingredient("Whole milk", "½ cup", ["main", "dessert"], line="½ cup whole milk"),
            ingredient("Sugar", "⅓ cup plus 3 tablespoons", ["dessert"], line="⅓ cup plus 3 tablespoons sugar"),
            ingredient("Unflavored gelatin", "1 packet", ["dessert"], line="1 packet unflavored gelatin"),
            ingredient("Vanilla", "1 tsp", ["dessert"], line="1 teaspoon vanilla"),
            ingredient("Salt", "pinch", ["starter", "main", "side", "dessert"], line="Pinch of salt"),
        ],
        steps=[
            "Bloom the gelatin in cold milk.",
            "Warm cream with half the sugar and a pinch of salt, then whisk in the gelatin and vanilla until dissolved.",
            "Pour into two dishes and chill until set, at least 4 hours.",
            "Make a dry caramel with the remaining sugar and a spoon of water, then cool slightly and spoon over the panna cotta.",
        ],
        dietary_notes=[
            "Peanuts were not identified in the proposed ingredients.",
            "Verify ingredients, packaging, and cross-contact before serving.",
        ],
    ),
}

ITALIAN_MENU["main"]["rest_minutes"] = 10
ITALIAN_MENU["main"]["total_minutes"] = 100
ITALIAN_MENU["main"]["time_label"] = "1 hr 30 min + resting"
