(function () {
  const DIRECTORY = [
    { name: "Maya", allergies: "peanuts", diet: "vegetarian", likes: "cranberry, potatoes", dislikes: "", quirks: "extra cranberry on the side" },
    { name: "Theo", allergies: "dairy", diet: "none", likes: "lemon", dislikes: "", quirks: "ketchup on the potatoes" },
    { name: "Nana", allergies: "gluten", diet: "gluten-free", likes: "apples", dislikes: "spicy", quirks: "" },
    { name: "Leo", allergies: "", diet: "none", likes: "potatoes", dislikes: "mushrooms", quirks: "ranch on everything" },
    { name: "Priya", allergies: "shellfish", diet: "vegan", likes: "spinach, lemon", dislikes: "", quirks: "hot sauce, always" },
  ];

  const managerThread = document.getElementById("manager-thread");
  const crewThread = document.getElementById("crew-thread");
  const managerForm = document.getElementById("manager-form");
  const managerInput = document.getElementById("manager-input");
  const statusLine = document.getElementById("status-line");

  let currentPlan = null;
  let planning = false;
  const brief = { occasion: "Holiday dinner", dinnerTime: "18:30", budget: "85" };
  const COURSE_ORDER = ["starter", "main", "side", "dessert"];
  const STOP = new Set(["please", "invite", "email", "emails", "budget", "of", "is", "at", "around", "serve", "serving", "dinner", "for", "the", "table", "wish", "wishing", "coming", "guest", "guests", "people", "and", "a", "an", "to", "my", "our", "with", "on", "in", "pm", "am", "dollars", "holiday", "christmas", "feast", "supper", "family", "new", "year", "years", "send", "these", "this"]);

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function money(value) {
    return `$${Number(value).toFixed(2)}`;
  }

  function clockLabel(value) {
    const [hour, minute] = String(value).split(":").map(Number);
    const suffix = hour >= 12 ? "PM" : "AM";
    const shown = hour % 12 || 12;
    return minute ? `${shown}:${String(minute).padStart(2, "0")} ${suffix}` : `${shown} ${suffix}`;
  }

  function setStatus(text) {
    statusLine.textContent = text;
  }

  function to24(hour, minute, meridiem) {
    let h = Number(hour);
    const m = minute == null || minute === "" ? 0 : Number(minute);
    const mark = String(meridiem || "").toLowerCase();
    if (mark === "pm" && h < 12) h += 12;
    if (mark === "am" && h === 12) h = 0;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  }

  function absorbDetails(text) {
    const budget = text.match(/\$\s*(\d+(?:\.\d{1,2})?)|\bbudget\s*(?:of|is|:)?\s*\$?\s*(\d+(?:\.\d{1,2})?)|\b(\d+(?:\.\d{1,2})?)\s*dollars\b/i);
    if (budget) brief.budget = budget[1] || budget[2] || budget[3];
    const clock = text.match(/\b(\d{1,2}):(\d{2})\s*(am|pm)?\b/i);
    const spoken = text.match(/\b(\d{1,2})\s*(am|pm)\b/i);
    if (clock) brief.dinnerTime = to24(clock[1], clock[2], clock[3]);
    else if (spoken) brief.dinnerTime = to24(spoken[1], "00", spoken[2]);
    const occasion = text.match(/\b((?:christmas|holiday|new year'?s|hanukkah|festive|family)\s+(?:dinner|feast|supper))\b/i);
    if (occasion) brief.occasion = occasion[1].replace(/\b\w/g, (letter) => letter.toUpperCase());
  }

  function guestsFromField(value) {
    const tokens = String(value || "")
      .split(/[,;\n]/)
      .map((item) => item.trim())
      .filter(Boolean);
    return tokens.map((token) => {
      const name = token.split("@")[0].replace(/[._]/g, " ").trim();
      const known = DIRECTORY.find((guest) => guest.name.toLowerCase() === name.toLowerCase());
      if (known) return { ...known };
      const titled = name.replace(/\b\w/g, (letter) => letter.toUpperCase());
      return { name: titled || "Guest", allergies: "", diet: "none", likes: "", dislikes: "", quirks: "" };
    });
  }

  function guestsFromMessage(text) {
    const emails = text.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) || [];
    let rest = text;
    emails.forEach((email) => {
      rest = rest.replace(email, ",");
    });
    rest = rest
      .replace(/\$\s*\d+(?:\.\d{1,2})?/g, " ")
      .replace(/\b\d{1,2}:\d{2}\s*(?:am|pm)?\b/gi, " ")
      .replace(/\b\d{1,2}\s*(?:am|pm)\b/gi, " ")
      .replace(/\b\d+(?:\.\d{1,2})?\s*dollars\b/gi, " ");
    const names = rest
      .split(/[,;&\n]+|\band\b/i)
      .map((part) =>
        part
          .split(/\s+/)
          .map((word) => word.replace(/[^A-Za-z.'-]/g, ""))
          .filter((word) => word.length > 1 && !STOP.has(word.toLowerCase()))
          .join(" ")
      )
      .filter(Boolean);
    const emailNames = emails.map((email) => email.split("@")[0].replace(/[._]/g, " "));
    return guestsFromField([...emailNames, ...names].join(", "));
  }

  function isQuestion(text) {
    const trimmed = text.trim();
    return /\?$/.test(trimmed) || /^(who|what|when|where|why|how|are|is|can|do|did|will|should)\b/i.test(trimmed);
  }

  function shouldPlan(text) {
    if (isQuestion(text) && !/@/.test(text) && !/,/.test(text)) return false;
    const hasEmail = /@/.test(text);
    const hasList = /,| and /i.test(text) && /[a-z]/i.test(text);
    const hasKnown = DIRECTORY.some((guest) => new RegExp(`\\b${guest.name}\\b`, "i").test(text));
    const command = /^(email|plan|start|build|invite)\b/i.test(text);
    return hasEmail || hasList || hasKnown || command;
  }

  function bubble(thread, who, text) {
    const item = document.createElement("li");
    item.className = `bubble ${who.toLowerCase().replace(/\s+/g, "-")}`;
    const title = document.createElement("strong");
    title.textContent = who;
    const body = document.createElement("span");
    body.textContent = text;
    item.append(title, body);
    thread.appendChild(item);
    thread.scrollTop = thread.scrollHeight;
  }

  function sayToUser(text) {
    bubble(managerThread, "Chef Santa", text);
  }

  function sayToCrew(who, text) {
    bubble(crewThread, who, text);
  }

  function seedCrew() {
    crewThread.innerHTML = "";
    sayToCrew("Communicator", "Once the guest list lands, I'll write a check-in for each person and bring the replies back.");
    sayToCrew("Chef", "No guest list yet. I'll draft the menu as soon as the replies arrive.");
    sayToCrew("Shopper", "I'll build the cart when the ingredient list and the budget are ready.");
  }

  function resetMenu(title, when) {
    document.getElementById("menu-title").textContent = title;
    document.getElementById("menu-when").textContent = when;
    document.getElementById("menu-guests").textContent = "Holiday dinner · 6:30 PM · $85 table";
    const foot = document.getElementById("menu-foot");
    foot.hidden = false;
    foot.textContent = "The Chef has not plated anything yet.";
    document.querySelectorAll(".course-slot").forEach((slot) => {
      slot.className = "course-slot waiting";
      slot.querySelector("strong").textContent = "Waiting on the emails";
      const note = slot.querySelector("em");
      if (note) note.remove();
    });
  }

  function revealCourse(dish) {
    const slot = document.querySelector(`.course-slot[data-course="${dish.course}"]`);
    if (!slot) return;
    slot.className = "course-slot live";
    slot.querySelector("strong").textContent = dish.name;
    let note = slot.querySelector("em");
    if (!note) {
      note = document.createElement("em");
      slot.appendChild(note);
    }
    note.textContent = `${dish.minutes} min · ${money(dish.cost)}`;
  }

  function finishMenu(plan) {
    document.getElementById("menu-title").textContent = plan.occasion;
    document.getElementById("menu-when").textContent = `Served at ${plan.dinnerLabel}`;
    document.getElementById("menu-guests").textContent = plan.guests.map((guest) => guest.name).join(" · ");
    const foot = document.getElementById("menu-foot");
    foot.textContent = "";
    foot.hidden = true;
  }

  function restrictionLine(guest) {
    const bits = [];
    if (guest.allergies.length) bits.push(`allergies: ${guest.allergies.join(", ")}`);
    if (guest.diet !== "none") bits.push(guest.diet);
    if (guest.likes.length) bits.push(`likes ${guest.likes.join(" and ")}`);
    if (guest.dislikes.length) bits.push(`skip ${guest.dislikes.join(" and ")}`);
    if (guest.quirks.length) bits.push(guest.quirks.join("; "));
    return bits.length ? `${guest.name} wrote back. ${bits.join(". ")}.` : `${guest.name} wrote back with no restrictions.`;
  }

  function setPlanning(active) {
    planning = active;
    managerInput.disabled = active;
    managerForm.querySelector("button").disabled = active;
  }

  async function runPlanning(guests) {
    if (planning) return;
    if (!guests.length) {
      sayToUser("Send the emails or names here and I'll sleigh the menu.");
      setStatus("Waiting on the wish list");
      return;
    }

    setPlanning(true);
    seedCrew();
    setStatus(`Emailing ${guests.map((guest) => guest.name).join(", ")}`);
    resetMenu(brief.occasion, "Communicator is emailing the table.");
    sayToUser(`Wish received. I'll have Communicator email ${guests.map((guest) => guest.name).join(", ")}, then I'll sleigh the menu as the replies come in.`);

    const plan = window.DinnerPlanner.planDinner({
      occasion: brief.occasion,
      dinnerTime: brief.dinnerTime,
      budget: brief.budget,
      guests,
    });

    if (!plan.ok) {
      sayToUser(plan.error);
      setPlanning(false);
      setStatus("Waiting on the wish list");
      return;
    }

    currentPlan = plan;
    for (const guest of plan.guests) {
      sayToCrew("Communicator", `Email sent to ${guest.name} about the ${plan.occasion.toLowerCase()}.`);
      await sleep(280);
      sayToCrew("Communicator", restrictionLine(guest));
      await sleep(320);
    }

    sayToCrew("Chef", "I have the replies. I'll write one course at a time and skip anything the emails ruled out.");
    await sleep(280);

    for (const course of COURSE_ORDER) {
      const dish = plan.menu.find((item) => item.course === course);
      if (!dish) {
        sayToCrew("Chef", `No safe ${course} survived the replies.`);
        continue;
      }
      sayToCrew("Chef", `${course[0].toUpperCase()}${course.slice(1)}: ${dish.name}. It stays clear of every restriction in the inbox.`);
      revealCourse(dish);
      await sleep(360);
      sayToCrew("Shopper", `${dish.name} is about ${money(dish.cost)}. I am keeping a running total.`);
      await sleep(240);
    }

    sayToCrew(
      "Shopper",
      plan.overBudget
        ? `The list lands at ${money(plan.total)}, which is over the ${money(plan.budget)} budget.`
        : `The list lands at ${money(plan.total)}. ${money(plan.remaining)} is still free.`
    );
    finishMenu(plan);
    const dishes = COURSE_ORDER.map((course) => plan.menu.find((dish) => dish.course === course))
      .filter(Boolean)
      .map((dish) => dish.name);
    sayToUser(`The menu is up. ${dishes.join(", ")}. ${plan.overBudget ? "Shopper says we are over budget." : `Shopper kept it to ${money(plan.total)}.`}`);
    setStatus(`Menu set for ${plan.guestCount} guests`);
    setPlanning(false);
  }

  function answerManager(text) {
    const lower = text.toLowerCase();
    if (!currentPlan) {
      const notes = [];
      if (/\$\s*\d|\bbudget\s*(?:of|is|:)?\s*\$?\s*\d|\d\s*dollars/i.test(text)) notes.push(`the table is ${money(brief.budget)}`);
      if (/\b\d{1,2}:\d{2}|\b\d{1,2}\s*(?:am|pm)\b/i.test(text)) notes.push(`dinner is at ${clockLabel(brief.dinnerTime)}`);
      const heard = notes.length ? ` Heard you: ${notes.join(", ")}.` : "";
      return `Send the emails or names here and I'll sleigh the menu.${heard}`;
    }
    if (/budget|price|cost|shop|list/.test(lower)) {
      sayToCrew(
        "Shopper",
        currentPlan.overBudget
          ? `Confirming for Chef Santa: ${money(currentPlan.total)} is over ${money(currentPlan.budget)}.`
          : `Confirming for Chef Santa: ${money(currentPlan.total)}, with ${money(currentPlan.remaining)} left.`
      );
      return currentPlan.overBudget
        ? `Shopper has us at ${money(currentPlan.total)}, over the ${money(currentPlan.budget)} budget.`
        : `Shopper has the list at ${money(currentPlan.total)}. ${money(currentPlan.remaining)} is still in the budget.`;
    }
    if (/allerg|safe|email|restrict|diet/.test(lower)) {
      const notes = currentPlan.guests
        .filter((guest) => guest.allergies.length || guest.diet !== "none")
        .map((guest) => `${guest.name}: ${[...guest.allergies, guest.diet === "none" ? "" : guest.diet].filter(Boolean).join(", ")}`);
      sayToCrew("Communicator", notes.length ? `Reading the inbox back: ${notes.join("; ")}.` : "The inbox has no allergies on file.");
      return notes.length
        ? `Communicator has replies from the inbox. ${notes.join(". ")}.`
        : "Communicator has replies, and nobody listed an allergy.";
    }
    if (/menu|course|eat|serv/.test(lower)) {
      return `On the card now: ${currentPlan.menu.map((dish) => dish.name).join(", ")}. Dinner is at ${currentPlan.dinnerLabel}.`;
    }
    if (/when|time|schedule|cook/.test(lower)) {
      const first = currentPlan.schedule[0];
      sayToCrew("Chef", `Cooking starts at ${first.time} with ${first.title}.`);
      return `Cooking starts at ${first.time} with ${first.title}. We sit down at ${currentPlan.dinnerLabel}.`;
    }
    return `The crew is holding ${currentPlan.occasion} for ${currentPlan.guestCount}. The menu is ${currentPlan.menu.map((dish) => dish.name).join(", ")}.`;
  }

  managerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = managerInput.value.trim();
    if (!text || planning) return;
    absorbDetails(text);
    bubble(managerThread, "You", text);
    managerInput.value = "";
    if (shouldPlan(text)) {
      runPlanning(guestsFromMessage(text));
      return;
    }
    sayToUser(answerManager(text));
  });

  resetMenu("The menu is blank", "Tell Chef Santa the emails and each course will appear.");
  seedCrew();
  sayToUser("Tell me what you're wishing for. Drop the emails or names here, plus a time or a budget if you have them, and I'll sleigh the menu.");
})();
