const fs = require("fs");
const vm = require("vm");
const path = require("path");

const context = { window: {}, console };
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "recipes.js"), "utf8"), context);
vm.runInContext(fs.readFileSync(path.join(__dirname, "planner.js"), "utf8"), context);

const guests = [
  { name: "Maya", allergies: "peanuts", diet: "vegetarian", likes: "cranberry, potatoes", dislikes: "", quirks: "extra cranberry on the side" },
  { name: "Theo", allergies: "dairy", diet: "none", likes: "lemon", dislikes: "", quirks: "ketchup on the potatoes" },
  { name: "Nana", allergies: "gluten", diet: "gluten-free", likes: "apples", dislikes: "spicy", quirks: "" },
  { name: "Leo", allergies: "", diet: "none", likes: "potatoes", dislikes: "mushrooms", quirks: "ranch on everything" },
  { name: "Priya", allergies: "shellfish", diet: "vegan", likes: "spinach, lemon", dislikes: "", quirks: "hot sauce, always" },
];

const plan = context.window.DinnerPlanner.planDinner({
  occasion: "Holiday dinner",
  dinnerTime: "18:30",
  budget: 85,
  guests,
});

if (!plan.ok) {
  console.error(plan);
  process.exit(1);
}

const names = plan.menu.map((dish) => dish.name);
const blocked = ["Herb roast chicken", "Maple mustard salmon", "Baked mac and cheese", "Dark chocolate pots", "Roasted mushroom soup", "Olive oil citrus cake", "Holiday lentil loaf", "Apple oat crisp", "Stuffed winter squash"];
const unsafe = names.filter((name) => blocked.includes(name));
if (unsafe.length) {
  console.error("Unsafe dishes selected:", unsafe, names);
  process.exit(1);
}
if (plan.menu.some((dish) => dish.allergens.includes("dairy") || dish.allergens.includes("gluten") || dish.allergens.includes("fish"))) {
  console.error("Allergen leaked onto the menu", plan.menu);
  process.exit(1);
}
if (!plan.shopping.some((item) => item.name === "ketchup")) {
  console.error("Quirk item missing");
  process.exit(1);
}
if (plan.shopping.some((item) => item.name.toLowerCase() === "always")) {
  console.error("Quirk phrase was split into a shopping item", plan.shopping);
  process.exit(1);
}
if (!plan.schedule.length) {
  console.error("Schedule missing");
  process.exit(1);
}

const empty = context.window.DinnerPlanner.planDinner({ guests: [], budget: 85 });
if (empty.ok) {
  console.error("Empty guest list should fail");
  process.exit(1);
}

console.log(JSON.stringify({
  menu: names,
  total: plan.total,
  remaining: plan.remaining,
  shopping: plan.shopping.length,
  schedule: plan.schedule.map((step) => `${step.time} ${step.title}`),
}, null, 2));
