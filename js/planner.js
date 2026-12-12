(function () {
  const ALLERGY_ALIASES = {
    peanut: "peanuts",
    peanuts: "peanuts",
    "tree nut": "tree nuts",
    "tree nuts": "tree nuts",
    nuts: "tree nuts",
    nut: "tree nuts",
    dairy: "dairy",
    milk: "dairy",
    lactose: "dairy",
    gluten: "gluten",
    wheat: "gluten",
    egg: "eggs",
    eggs: "eggs",
    shellfish: "shellfish",
    shrimp: "shellfish",
    soy: "soy",
    sesame: "sesame",
    fish: "fish",
  };

  function money(value) {
    return Math.round(value * 100) / 100;
  }

  function splitList(value) {
    if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean);
    return String(value || "")
      .split(/[,;/]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }

  function splitQuirks(value) {
    if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean);
    return String(value || "")
      .split(/[;/]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }

  function normalizeAllergy(value) {
    const key = String(value || "").trim().toLowerCase();
    return ALLERGY_ALIASES[key] || key;
  }

  function normalizeGuest(guest, index) {
    const allergies = splitList(guest.allergies).map(normalizeAllergy);
    return {
      id: guest.id || `guest-${index + 1}`,
      name: String(guest.name || "").trim() || `Guest ${index + 1}`,
      allergies,
      diet: String(guest.diet || "none").toLowerCase(),
      dislikes: splitList(guest.dislikes).map((item) => item.toLowerCase()),
      likes: splitList(guest.likes).map((item) => item.toLowerCase()),
      quirks: splitQuirks(guest.quirks),
    };
  }

  function recipeText(recipe) {
    return [recipe.name, ...recipe.ingredients.map((item) => item.name), ...recipe.tags]
      .join(" ")
      .toLowerCase();
  }

  function dietBlocks(recipe, diet) {
    if (diet === "vegan") return !recipe.tags.includes("vegan");
    if (diet === "vegetarian") return !recipe.tags.includes("vegetarian") && !recipe.tags.includes("vegan");
    if (diet === "pescatarian") {
      const meat = recipe.ingredients.some((item) => /chicken|beef|pork|turkey/.test(item.name));
      return meat;
    }
    if (diet === "gluten-free") return recipe.allergens.includes("gluten") || !recipe.tags.includes("gluten-free");
    if (diet === "dairy-free") return recipe.allergens.includes("dairy");
    return false;
  }

  function recipeConflicts(recipe, guests) {
    const reasons = [];
    const text = recipeText(recipe);
    for (const guest of guests) {
      for (const allergy of guest.allergies) {
        if (recipe.allergens.includes(allergy)) {
          reasons.push(`${recipe.name} contains ${allergy}, which ${guest.name} must avoid.`);
        }
      }
      if (dietBlocks(recipe, guest.diet)) {
        reasons.push(`${recipe.name} does not fit ${guest.name}'s ${guest.diet} preference.`);
      }
      for (const dislike of guest.dislikes) {
        if (dislike && text.includes(dislike)) {
          reasons.push(`${recipe.name} includes ${dislike}, which ${guest.name} asked to skip.`);
        }
      }
    }
    return reasons;
  }

  function preferenceScore(recipe, guests) {
    const text = recipeText(recipe);
    let score = 0;
    for (const guest of guests) {
      for (const like of guest.likes) {
        if (like && text.includes(like)) score += 3;
      }
      if (guest.quirks.length && recipe.tags.includes("kid-friendly")) score += 0.2;
    }
    if (recipe.tags.includes("budget")) score += 0.4;
    if (recipe.tags.includes("classic")) score += 0.3;
    return score;
  }

  function scaledCost(recipe, guestCount) {
    const factor = Math.max(guestCount, 1) / recipe.servings;
    return money(recipe.ingredients.reduce((sum, item) => sum + item.price, 0) * Math.max(factor, 0.7));
  }

  function pickCourse(course, guests, guestCount, budgetLeft, usedIds) {
    const candidates = window.DINNER_RECIPES.filter((recipe) => recipe.course === course && !usedIds.has(recipe.id))
      .map((recipe) => ({
        recipe,
        conflicts: recipeConflicts(recipe, guests),
        score: preferenceScore(recipe, guests),
        cost: scaledCost(recipe, guestCount),
      }))
      .filter((item) => item.conflicts.length === 0)
      .sort((a, b) => b.score - a.score || a.cost - b.cost);

    const affordable = candidates.filter((item) => item.cost <= budgetLeft + 0.01);
    const pool = affordable.length ? affordable : candidates;
    if (!pool.length) return null;
    pool.sort((a, b) => {
      const aFit = a.cost <= budgetLeft + 0.01 ? 1 : 0;
      const bFit = b.cost <= budgetLeft + 0.01 ? 1 : 0;
      if (aFit !== bFit) return bFit - aFit;
      if (b.score !== a.score) return b.score - a.score;
      return a.cost - b.cost;
    });
    return pool[0];
  }

  function combineShopping(menu, guestCount) {
    const map = new Map();
    for (const dish of menu) {
      const factor = Math.max(guestCount, 1) / dish.recipe.servings;
      for (const item of dish.recipe.ingredients) {
        const key = `${item.name}|${item.unit}|${item.aisle}`;
        const current = map.get(key) || {
          name: item.name,
          unit: item.unit,
          aisle: item.aisle,
          qty: 0,
          price: 0,
          usedIn: [],
        };
        current.qty += item.qty * Math.max(factor, 0.7);
        current.price += item.price * Math.max(factor, 0.7);
        if (!current.usedIn.includes(dish.recipe.name)) current.usedIn.push(dish.recipe.name);
        map.set(key, current);
      }
    }
    return [...map.values()]
      .map((item) => ({
        ...item,
        qty: Math.round(item.qty * 10) / 10,
        price: money(item.price),
      }))
      .sort((a, b) => a.aisle.localeCompare(b.aisle) || a.name.localeCompare(b.name));
  }

  function tableAllergies(guests) {
    return new Set(guests.flatMap((guest) => guest.allergies));
  }

  function quirkExtras(guests) {
    const extras = [];
    const seen = new Set();
    const allergies = tableAllergies(guests);
    for (const guest of guests) {
      for (const quirk of guest.quirks) {
        const lower = quirk.toLowerCase();
        let item = null;
        if (lower.includes("ketchup")) item = { name: "ketchup", qty: 1, unit: "bottle", price: 2.4, aisle: "Pantry", note: `For ${guest.name}: ${quirk}` };
        else if (lower.includes("hot sauce") || lower.includes("spicy")) item = { name: "hot sauce", qty: 1, unit: "bottle", price: 2.8, aisle: "Pantry", note: `For ${guest.name}: ${quirk}` };
        else if (lower.includes("ranch")) {
          if (allergies.has("dairy")) {
            item = { name: "dairy-free ranch", qty: 1, unit: "note", price: 0, aisle: "Notes", note: `Ranch was requested, but dairy is restricted at this table.` };
          } else {
            item = { name: "ranch dressing", qty: 1, unit: "bottle", price: 3.1, aisle: "Dairy", note: `For ${guest.name}: ${quirk}` };
          }
        } else if (lower.includes("pineapple")) item = { name: "pineapple", qty: 1, unit: "", price: 2.5, aisle: "Produce", note: `For ${guest.name}: ${quirk}` };
        else if (lower.includes("well done") || lower.includes("well-done")) item = null;
        else item = { name: quirk, qty: 1, unit: "request", price: 0, aisle: "Notes", note: `${guest.name} asked for this on the side if it is safe.` };
        if (item && !seen.has(item.name)) {
          seen.add(item.name);
          extras.push(item);
        }
      }
    }
    return extras;
  }

  function parseTime(value) {
    const match = String(value || "18:30").match(/^(\d{1,2}):(\d{2})$/);
    const hours = match ? Number(match[1]) : 18;
    const minutes = match ? Number(match[2]) : 30;
    return hours * 60 + minutes;
  }

  function formatTime(total) {
    const wrapped = ((total % 1440) + 1440) % 1440;
    const hours = Math.floor(wrapped / 60);
    const minutes = wrapped % 60;
    const suffix = hours >= 12 ? "PM" : "AM";
    const hour12 = hours % 12 || 12;
    return `${hour12}:${String(minutes).padStart(2, "0")} ${suffix}`;
  }

  function buildSchedule(menu, dinnerTime) {
    const dinner = parseTime(dinnerTime);
    const tasks = [];
    const courseOrder = { starter: 0, main: 1, side: 2, dessert: 3 };
    const ordered = [...menu].sort((a, b) => (courseOrder[a.recipe.course] ?? 9) - (courseOrder[b.recipe.course] ?? 9));
    const prepMinutes = ordered.reduce((sum, dish) => sum + dish.recipe.minutes + 5, 10);
    let cursor = dinner - prepMinutes;
    for (const dish of ordered) {
      const end = cursor + dish.recipe.minutes;
      tasks.push({
        time: formatTime(cursor),
        end: formatTime(end),
        title: dish.recipe.name,
        detail: dish.recipe.steps[0],
        course: dish.recipe.course,
        minutes: dish.recipe.minutes,
      });
      cursor = end + 5;
    }
    tasks.push({
      time: formatTime(dinner - 10),
      end: formatTime(dinner),
      title: "Set the table and plate the sides",
      detail: "Keep allergen-safe dishes labeled.",
      course: "service",
      minutes: 10,
    });
    tasks.push({
      time: formatTime(dinner),
      end: formatTime(dinner + 75),
      title: "Dinner is served",
      detail: "Bring out the mains, then dessert.",
      course: "service",
      minutes: 75,
    });
    return tasks.sort((a, b) => parseClock(a.time) - parseClock(b.time));
  }

  function parseClock(label) {
    const match = String(label).match(/(\d+):(\d+)\s*(AM|PM)/);
    if (!match) return 0;
    let hours = Number(match[1]) % 12;
    if (match[3] === "PM") hours += 12;
    return hours * 60 + Number(match[2]);
  }

  function guestPlate(guest, menu) {
    const safe = menu.map((dish) => dish.recipe.name);
    const notes = [];
    if (guest.allergies.length) notes.push(`Avoids ${guest.allergies.join(", ")}.`);
    if (guest.diet !== "none") notes.push(`Follows a ${guest.diet} plate.`);
    if (guest.dislikes.length) notes.push(`Skipping ${guest.dislikes.join(", ")}.`);
    if (guest.quirks.length) notes.push(`Quirk noted: ${guest.quirks.join("; ")}.`);
    if (guest.likes.length) notes.push(`Hoping for ${guest.likes.join(", ")}.`);
    return {
      name: guest.name,
      dishes: safe,
      notes: notes.length ? notes : ["No restrictions on file."],
    };
  }

  function planDinner(input) {
    const guests = (input.guests || []).map(normalizeGuest).filter((guest) => guest.name);
    const budget = Math.max(Number(input.budget) || 0, 0);
    const dinnerTime = input.dinnerTime || "18:30";
    const occasion = String(input.occasion || "Holiday dinner").trim() || "Holiday dinner";
    const guestCount = Math.max(guests.length, 1);

    if (!guests.length) {
      return { ok: false, error: "Add at least one guest before the elves start planning." };
    }
    if (!budget) {
      return { ok: false, error: "Set a dinner budget so the Shopper can stay inside it." };
    }

    const used = new Set();
    const menu = [];
    const rejected = [];
    let remaining = budget;
    const courses = ["main", "side", "starter", "dessert"];
    const reserve = { main: 0.46, side: 0.2, starter: 0.16, dessert: 0.18 };

    for (const course of courses) {
      const courseBudget = Math.max(remaining, budget * reserve[course]);
      const choice = pickCourse(course, guests, guestCount, courseBudget, used);
      if (!choice) {
        rejected.push(`No safe ${course} fit every allergy and preference.`);
        continue;
      }
      used.add(choice.recipe.id);
      menu.push(choice);
      remaining = money(remaining - choice.cost);
    }

    if (!menu.some((dish) => dish.recipe.course === "main")) {
      return {
        ok: false,
        error: "The Chef could not find a main that keeps every guest safe. Loosen a preference or check the allergy list.",
        rejected,
      };
    }

    let shopping = combineShopping(menu, guestCount);
    const extras = quirkExtras(guests);
    shopping = shopping.concat(
      extras.map((item) => ({
        name: item.name,
        unit: item.unit,
        aisle: item.aisle,
        qty: item.qty,
        price: item.price,
        usedIn: [item.note],
      }))
    );

    let total = money(shopping.reduce((sum, item) => sum + item.price, 0));
    const swaps = [];
    if (total > budget) {
      const dessertIndex = menu.findIndex((dish) => dish.recipe.course === "dessert");
      if (dessertIndex >= 0) {
        const cheaper = pickCourse("dessert", guests, guestCount, budget, new Set([...used].filter((id) => id !== menu[dessertIndex].recipe.id)));
        if (cheaper && cheaper.cost < menu[dessertIndex].cost) {
          swaps.push(`Swapped ${menu[dessertIndex].recipe.name} for ${cheaper.recipe.name} to protect the budget.`);
          used.delete(menu[dessertIndex].recipe.id);
          used.add(cheaper.recipe.id);
          menu[dessertIndex] = cheaper;
          shopping = combineShopping(menu, guestCount).concat(
            extras.map((item) => ({
              name: item.name,
              unit: item.unit,
              aisle: item.aisle,
              qty: item.qty,
              price: item.price,
              usedIn: [item.note],
            }))
          );
          total = money(shopping.reduce((sum, item) => sum + item.price, 0));
        }
      }
    }

    const schedule = buildSchedule(menu, dinnerTime);
    const plates = guests.map((guest) => guestPlate(guest, menu));
    const allergyNotes = guests
      .filter((guest) => guest.allergies.length)
      .map((guest) => `${guest.name}: ${guest.allergies.join(", ")}`);

    const feed = [
      {
        bot: "Chef Santa",
        text: `${occasion} for ${guestCount} ${guestCount === 1 ? "guest" : "guests"}, serving at ${formatTime(parseTime(dinnerTime))}. Budget locked at $${budget.toFixed(2)}.`,
      },
      {
        bot: "Communicator",
        text: allergyNotes.length
          ? `Collected restrictions. ${allergyNotes.join(" · ")}.`
          : "Collected the guest list. No allergies were listed.",
      },
      {
        bot: "Chef",
        text: `Menu set: ${menu.map((dish) => dish.recipe.name).join(", ")}. Every listed allergy was checked before a dish stayed on the table.`,
      },
      {
        bot: "Shopper",
        text: `Shopping list has ${shopping.length} items and comes to $${total.toFixed(2)}. ${
          total <= budget ? `$${money(budget - total).toFixed(2)} remains in the budget.` : `This is $${money(total - budget).toFixed(2)} over budget.`
        }`,
      },
    ];
    if (swaps.length) feed.push({ bot: "Shopper", text: swaps.join(" ") });
    if (rejected.length) feed.push({ bot: "Chef", text: rejected.join(" ") });

    return {
      ok: true,
      occasion,
      dinnerTime,
      dinnerLabel: formatTime(parseTime(dinnerTime)),
      budget,
      guestCount,
      guests,
      menu: menu.map((dish) => ({
        id: dish.recipe.id,
        name: dish.recipe.name,
        course: dish.recipe.course,
        minutes: dish.recipe.minutes,
        cost: dish.cost,
        tags: dish.recipe.tags,
        allergens: dish.recipe.allergens,
        steps: dish.recipe.steps,
        why: dish.score > 0 ? "Matched a guest preference and stayed safe for the table." : "Safe for every guest and priced for this dinner.",
      })),
      shopping,
      total,
      remaining: money(budget - total),
      overBudget: total > budget,
      swaps,
      rejected,
      schedule,
      plates,
      feed,
      invite: `You're invited to ${occasion} at ${formatTime(parseTime(dinnerTime))}. The Dinner Elf planned around allergies, budget, and the requests people actually made.`,
    };
  }

  function replyToCrew(message, plan) {
    const text = String(message || "").trim();
    const lower = text.toLowerCase();
    if (!text) return { bot: "Chef Santa", text: "Tell the crew what you want changed." };
    if (!plan || !plan.ok) {
      return { bot: "Chef Santa", text: "Plan the dinner first, then I can change the menu, list, or schedule." };
    }
    if (/budget|price|cost|shop|grocery|cart|list/.test(lower)) {
      return {
        bot: "Shopper",
        text: `The list is $${plan.total.toFixed(2)} against a $${plan.budget.toFixed(2)} budget. ${
          plan.overBudget ? "We are over, so drop a side or raise the budget and plan again." : `$${plan.remaining.toFixed(2)} is still free.`
        }`,
      };
    }
    if (/allerg|safe|diet|vegan|vegetarian|gluten|nut/.test(lower)) {
      return {
        bot: "Chef",
        text: `Current plates: ${plan.menu.map((dish) => dish.name).join(", ")}. I only keep dishes that clear every listed allergy.`,
      };
    }
    if (/time|schedule|when|cook|oven/.test(lower)) {
      const first = plan.schedule[0];
      return {
        bot: "Chef Santa",
        text: `Start at ${first.time} with ${first.title}. Dinner is called for ${plan.dinnerLabel}.`,
      };
    }
    if (/guest|invite|message|tell|note/.test(lower)) {
      return { bot: "Communicator", text: plan.invite };
    }
    if (/menu|recipe|dessert|dinner|eat/.test(lower)) {
      return {
        bot: "Chef",
        text: plan.menu.map((dish) => `${dish.course}: ${dish.name}`).join(" · "),
      };
    }
    return {
      bot: "Communicator",
      text: `I can pass that along. Right now the table is set for ${plan.guestCount} with ${plan.menu.map((dish) => dish.name).join(", ")}.`,
    };
  }

  window.DinnerPlanner = { planDinner, replyToCrew, splitList };
})();
