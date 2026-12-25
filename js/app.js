// Sleigh the Menu: talks to the Dinner Elf backend (see backend/README.md).
// Chat, HQ feed, menu card and status pill are driven by GET /dinners/{id} plus SSE /dinners/{id}/events.
(function () {
  var API = String(window.SLEIGH_API_BASE != null ? window.SLEIGH_API_BASE : "http://localhost:8000").replace(/\/+$/, "");
  var LIVE_KEY = "sleigh.liveDinnerId";
  var DEMO_KEY = "sleigh.demoDinnerId";
  var MODE_KEY = "sleigh.mode";
  var LEGACY_KEY = "sleigh.dinnerId";
  var PLACEHOLDER = "Guest emails, dinner time, budget...";
  var CATEGORIES = ["Produce", "Meat and seafood", "Dairy", "Pantry", "Herbs and seasonings", "Other"];

  var managerThread = document.getElementById("manager-thread");
  var crewThread = document.getElementById("crew-thread");
  var managerForm = document.getElementById("manager-form");
  var managerInput = document.getElementById("manager-input");
  var sendButton = document.getElementById("send-button");
  var statusLine = document.getElementById("status-line");
  var cartItems = document.getElementById("cart-items");
  var cartEmpty = document.getElementById("cart-empty");
  var cartNote = document.getElementById("cart-note");
  var cartTotal = document.getElementById("cart-total");
  var sessionBanner = document.getElementById("session-banner");
  var sessionBannerText = document.getElementById("session-banner-text");
  var recoverButton = document.getElementById("recover-button");
  var retryShoppingButton = document.getElementById("retry-shopping-button");
  var composerError = document.getElementById("composer-error");
  var composerErrorText = document.getElementById("composer-error-text");
  var modeBanner = document.getElementById("mode-banner");
  var overflowMenu = document.getElementById("overflow-menu");
  var menuButton = document.getElementById("menu-button");
  var confirmDialog = document.getElementById("confirm-dialog");
  var recipeDialog = document.getElementById("recipe-dialog");
  var cartDialog = document.getElementById("cart-dialog");
  var inviteDialog = document.getElementById("invite-dialog");
  var guestDialog = document.getElementById("guest-dialog");
  var cartExpand = document.getElementById("cart-expand");

  var dinnerId = null;
  var dinnerMode = "live";
  var publicConfig = { default_mode: "live", verification_required: false, turnstile_site_key: null };
  var dinnerState = null;
  var source = null;
  var liveBubble = null;
  var seen = {};
  var ready = false;
  var sending = false;
  var bootSeq = 0;
  var requestedMode = "live";
  var pendingNew = new URLSearchParams(window.location.search).has("new");
  var savedDraft = "";
  var crewPinned = true;
  var lastFocus = null;
  var bannerMode = "session";
  var retryingShopping = false;
  var inviteSending = false;
  var inviteOpenedFor = "";
  var expandedGuestId = "";
  var guestBodyScroll = 0;
  var crewScrollBeforeModal = 0;
  var recipeMenuScroll = 0;
  var recipePageScroll = 0;
  var savingPdf = false;
  var saveResetTimer = 0;
  var copyResetTimer = 0;
  var openRecipeCourse = "";
  var copyFallbackDialog = document.getElementById("copy-fallback-dialog");

  function money(value) {
    if (value == null || value === "") return "Pricing unavailable";
    return "$" + Number(value).toFixed(2);
  }

  function pricingInProgress() {
    var workflow = (dinnerState && dinnerState.workflow) || "";
    var shoppingError = dinnerState && dinnerState.current_error && dinnerState.current_error.scope === "shopping";
    return Boolean(dinnerState && dinnerState.running && workflow === "finding_groceries" && !shoppingError);
  }

  function unknownPriceLabel() {
    return pricingInProgress() || retryingShopping ? "Calculating..." : "Pricing unavailable";
  }

  function courseCostLabel(course) {
    if (!course) return "";
    if (course.cost_status === "unavailable") {
      if (course.cost != null && course.cost !== "") return "Est. " + money(course.cost);
      return unknownPriceLabel();
    }
    if (course.cost == null || course.cost === "") return "";
    return money(course.cost);
  }

  function groceryTotalLabel(cart) {
    var purchase = cart && (cart.purchase_total != null ? cart.purchase_total : cart.total);
    if (cart && cart.unpriced_count && !(Number(purchase) > 0)) return unknownPriceLabel();
    return money(purchase || 0);
  }

  function groceryListReady(state) {
    var cart = state && state.cart;
    var menu = state && state.menu;
    return Boolean(menu && !menu.is_empty && cart && cart.items && cart.items.length);
  }

  function unavailablePriceNote(cart) {
    var count = cart && cart.unpriced_count;
    if (!count) return "";
    var noun = count === 1 ? "item has" : "items have";
    return count + " " + noun + " unavailable prices. Your subtotal includes priced items only.";
  }

  function setRetryButtons(disabled, label) {
    retryShoppingButton.disabled = Boolean(disabled);
    var refresh = document.getElementById("cart-refresh-prices");
    if (refresh) {
      refresh.disabled = Boolean(disabled);
      refresh.textContent = label || "Refresh prices";
    }
  }

  function retryShopping() {
    if (!dinnerId || retryingShopping) return;
    retryingShopping = true;
    setRetryButtons(true, "Refreshing prices…");
    request("/dinners/" + dinnerId + "/retry-cart", { method: "POST" })
      .then(function () {
        return loadDinner(dinnerId);
      })
      .then(function (state) {
        applyState(state);
      })
      .catch(function () {
        retryingShopping = false;
        setRetryButtons(false);
      });
  }

  function setStatus(text) {
    statusLine.textContent = text || "Waiting on the wish list";
  }

  function storeKey(mode) {
    return mode === "demo" ? DEMO_KEY : LIVE_KEY;
  }

  function readStored(mode) {
    var value = window.localStorage.getItem(storeKey(mode));
    if (!value && mode === "live") {
      var legacy = window.localStorage.getItem(LEGACY_KEY);
      var demoId = window.localStorage.getItem(DEMO_KEY);
      if (legacy && legacy !== demoId) value = legacy;
    }
    return value;
  }

  function writeStored(mode, id) {
    window.localStorage.setItem(storeKey(mode), id);
    window.localStorage.setItem(MODE_KEY, mode);
    window.localStorage.setItem(LEGACY_KEY, id);
  }

  function clearStored(mode) {
    window.localStorage.removeItem(storeKey(mode));
    if (window.localStorage.getItem(LEGACY_KEY) === dinnerId) window.localStorage.removeItem(LEGACY_KEY);
  }

  function nearBottom(thread) {
    return thread.scrollHeight - thread.scrollTop - thread.clientHeight < 48;
  }

  function plainText(text) {
    return String(text || "")
      .replace(/\*\*(.*?)\*\*/g, "$1")
      .replace(/__(.*?)__/g, "$1")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/^#{1,6}\s+/gm, "")
      .replace(/^\s*[-*]\s+/gm, "• ");
  }

  function bubble(thread, who, text) {
    var stick = thread === crewThread ? crewPinned || nearBottom(thread) : nearBottom(thread) || thread.childElementCount < 2;
    var item = document.createElement("li");
    item.className = "bubble " + who.toLowerCase().replace(/\s+/g, "-");
    var title = document.createElement("strong");
    title.textContent = who;
    var body = document.createElement("span");
    body.textContent = plainText(text);
    item.append(title, body);
    thread.appendChild(item);
    if (stick) thread.scrollTop = thread.scrollHeight;
    return item;
  }

  function setReady(active) {
    ready = active;
    managerInput.disabled = !active || sending;
    sendButton.disabled = !active || sending;
  }

  function setWorking(active) {
    document.body.classList.toggle("working", active);
    managerInput.placeholder = active ? "Chef Santa is working. Keep chatting…" : PLACEHOLDER;
  }

  function showSessionProblem(message, saved, mode) {
    bannerMode = mode || "session";
    sessionBanner.hidden = false;
    sessionBannerText.textContent = message;
    recoverButton.hidden = bannerMode !== "session";
    retryShoppingButton.hidden = bannerMode !== "shopping";
    if (saved) {
      composerError.hidden = false;
      composerErrorText.textContent = message;
    }
  }

  function clearSessionProblem() {
    sessionBanner.hidden = true;
    composerError.hidden = true;
    composerErrorText.textContent = "";
    retryShoppingButton.hidden = true;
    recoverButton.hidden = false;
    recoverButton.textContent = "Start a new dinner";
    bannerMode = "session";
  }

  function applyCurrentError(state) {
    var err = state && state.current_error;
    if (!err) {
      clearSessionProblem();
      return;
    }
    if (err.scope === "shopping") {
      if (groceryListReady(state)) {
        clearSessionProblem();
        return;
      }
      showSessionProblem(err.message || "Grocery pricing needs another try. Your menu is still here.", false, "shopping");
      setWorking(Boolean(state && state.running && !(state.current_error && state.current_error.scope === "shopping")));
      return;
    }
    showSessionProblem(err.message || "The kitchen hit a problem. Your dinner is still here.", false, "reload");
    recoverButton.hidden = false;
    recoverButton.textContent = "Reload dinner";
  }

  function resizeComposer() {
    managerInput.style.height = "auto";
    var next = Math.min(managerInput.scrollHeight, 132);
    managerInput.style.height = next + "px";
    managerInput.style.overflowY = managerInput.scrollHeight > 132 ? "auto" : "hidden";
  }

  function request(path, options) {
    options = options || {};
    options.credentials = "include";
    return fetch(API + path, options).then(function (response) {
      if (response.ok) return response.json();
      return response
        .json()
        .catch(function () {
          return {};
        })
        .then(function (body) {
          var error = new Error(body.detail || "HTTP " + response.status);
          error.status = response.status;
          throw error;
        });
    });
  }

  function addChat(message) {
    if (seen[message.id]) return;
    seen[message.id] = true;
    if (liveBubble && message.role === "assistant" && !message.quick) {
      liveBubble.remove();
      liveBubble = null;
    }
    bubble(managerThread, message.author, message.text);
  }

  function addHq(message) {
    if (seen[message.id]) return;
    seen[message.id] = true;
    bubble(crewThread, message.bot_display, message.text);
  }

  function emptyMenuCopy(state) {
    var workflow = (state && state.workflow) || "collecting";
    var guests = (state && state.guests) || [];
    if (workflow === "awaiting_clarification") return "Waiting for a clearer guest reply before the menu can be planned.";
    if (workflow === "preparing_menu" || workflow === "finding_groceries") return "The menu is being prepared from the guest replies.";
    if (workflow === "awaiting_replies" || workflow === "partially_responded" || workflow === "reviewing_preferences" || workflow === "ready_to_plan") {
      return "Courses will appear as guest replies arrive.";
    }
    if (guests.length || workflow === "awaiting_confirmation") return "Confirm the invitations, and the menu will take shape after the replies arrive.";
    return "Tell Chef Santa who's coming, and your menu will take shape.";
  }

  function guestStatusLabel(guest) {
    if (guest && guest.label) return guest.label;
    if (!guest) return "Awaiting reply";
    if (guest.status === "needs_clarification") return "Awaiting clarification";
    if (guest.attendance === "declined" || guest.status === "declined") return "Declined";
    if (guest.attendance === "attending" && guest.status === "replied") return "Attending";
    if (guest.status === "replied") return "Reply received";
    if (guest.status === "invited" || guest.status === "awaiting_reply") return "Awaiting reply";
    if (guest.status === "failed") return "Invitation failed";
    if (guest.status === "pending" || guest.status === "draft") return "Awaiting host confirmation";
    return "Awaiting reply";
  }

  function recipeReady(course) {
    var recipes = (dinnerState && dinnerState.recipes) || {};
    var recipe = recipes[course];
    if (!recipe) return false;
    return Boolean((recipe.ingredients || []).length && (recipe.steps || []).length);
  }

  function allRecipesReady() {
    return ["starter", "main", "side", "dessert"].every(recipeReady);
  }

  function privateTokens() {
    var tokens = [];
    var state = dinnerState || {};
    if (state.host_name) tokens.push(String(state.host_name));
    ((state.guests) || []).forEach(function (guest) {
      if (guest && guest.name) tokens.push(String(guest.name));
      if (guest && guest.email) {
        tokens.push(String(guest.email));
        tokens.push(String(guest.email).split("@")[0]);
      }
    });
    return tokens.filter(function (token) { return token && token.length >= 3; })
      .sort(function (a, b) { return b.length - a.length; });
  }

  function sanitizeExportText(value) {
    var text = String(value || "").replace(/[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}/gi, "");
    privateTokens().forEach(function (token) {
      var escaped = token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      text = text.replace(new RegExp("\\b" + escaped + "\\b", "gi"), "a guest");
    });
    return text.replace(/[ \t]{2,}/g, " ").trim();
  }

  function minutesPhrase(value) {
    var minutes = Number(value);
    if (!minutes || minutes < 0) return "";
    if (minutes >= 60) {
      var hours = Math.floor(minutes / 60);
      var mins = minutes % 60;
      return hours + " hour" + (hours === 1 ? "" : "s") + (mins ? " " + mins + " minute" + (mins === 1 ? "" : "s") : "");
    }
    return minutes + " minute" + (minutes === 1 ? "" : "s");
  }

  function courseCopyLabel(course) {
    if (course === "main") return "Main Course";
    if (!course) return "";
    return course.charAt(0).toUpperCase() + course.slice(1);
  }

  function recipeCopyText(recipe) {
    var lines = [sanitizeExportText(recipe.dish || "Recipe"), courseCopyLabel(recipe.course), ""];
    if (recipe.servings) lines.push("Serves: " + recipe.servings);
    var prep = minutesPhrase(recipe.prep_minutes);
    var cook = minutesPhrase(recipe.cook_minutes);
    var rest = minutesPhrase(recipe.rest_minutes);
    var chill = minutesPhrase(recipe.chill_minutes);
    var total = minutesPhrase(recipe.total_minutes);
    if (prep) lines.push("Preparation time: " + prep);
    if (cook) lines.push("Cooking time: " + cook);
    if (rest) lines.push("Resting time: " + rest);
    if (chill) lines.push("Chilling time: " + chill);
    if (total) lines.push("Total time: " + total);
    var description = sanitizeExportText(recipe.description);
    if (description) lines.push("", description);
    lines.push("", "INGREDIENTS", "");
    (recipe.ingredients || []).forEach(function (item) {
      var line = sanitizeExportText(ingredientLine(item));
      if (line) lines.push("• " + line);
    });
    lines.push("", "INSTRUCTIONS", "");
    (recipe.steps || []).forEach(function (step, index) {
      var text = sanitizeExportText(step);
      if (!text) return;
      lines.push((index + 1) + ". " + text);
      lines.push("");
    });
    var notes = (recipe.dietary_notes || []).map(sanitizeExportText).filter(Boolean);
    if (notes.length) {
      lines.push("NOTES", "");
      notes.forEach(function (note) { lines.push(note); });
      lines.push("");
    }
    var sourceUrl = String(recipe.source_url || "");
    if (/^https?:\/\//i.test(sourceUrl)) {
      lines.push("SOURCE", "", sourceUrl, "");
    }
    return lines.join("\n").replace(/\n{3,}/g, "\n\n").trim() + "\n";
  }

  function setSaveMenuState(state, message) {
    var button = document.getElementById("save-menu");
    var label = document.getElementById("save-menu-label");
    var status = document.getElementById("save-menu-status");
    if (!button || !label) return;
    button.classList.toggle("is-success", state === "success");
    button.disabled = state === "loading";
    if (state === "loading") label.textContent = "Preparing PDF…";
    else if (state === "success") label.textContent = "Saved";
    else if (state === "error") label.textContent = "Save Menu & Recipes";
    else label.textContent = "Save Menu & Recipes";
    if (status) status.textContent = message || "";
  }

  function updateSaveMenuButton(menu) {
    var button = document.getElementById("save-menu");
    if (!button) return;
    var ready = Boolean(menu && !menu.is_empty && allRecipesReady());
    button.hidden = !ready;
    if (!ready) {
      setSaveMenuState("idle", "");
      savingPdf = false;
    }
  }

  function filenameFromDisposition(header, fallback) {
    var match = /filename=\"?([^\";]+)\"?/i.exec(header || "");
    return (match && match[1]) || fallback;
  }

  function isAppleMobile() {
    return /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  }

  function deliverPdf(blob, filename) {
    var file = null;
    try { file = new File([blob], filename, { type: "application/pdf" }); } catch (error) {}
    var mobile = isAppleMobile() || /Android/i.test(navigator.userAgent);
    if (mobile && file && navigator.canShare && navigator.canShare({ files: [file] })) {
      return navigator.share({ files: [file], title: filename }).catch(function (error) {
        if (error && error.name === "AbortError") return;
        return previewOrDownloadPdf(blob, filename);
      });
    }
    return Promise.resolve(previewOrDownloadPdf(blob, filename));
  }

  function previewOrDownloadPdf(blob, filename) {
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    var canDownload = "download" in link && !isAppleMobile();
    if (canDownload) {
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } else {
      var opened = window.open(url, "_blank", "noopener");
      if (!opened) {
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener";
        document.body.appendChild(link);
        link.click();
        link.remove();
      }
    }
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
  }

  function saveMenuPdf() {
    if (savingPdf || !dinnerId || !allRecipesReady()) return;
    savingPdf = true;
    if (saveResetTimer) window.clearTimeout(saveResetTimer);
    setSaveMenuState("loading", "Preparing your menu and recipes.");
    fetch(API + "/dinners/" + dinnerId + "/menu.pdf", { credentials: "include" }).then(function (response) {
      if (!response.ok) {
        return response.json().catch(function () { return {}; }).then(function (body) {
          var error = new Error(body.detail || "The PDF could not be prepared.");
          error.status = response.status;
          throw error;
        });
      }
      var filename = filenameFromDisposition(response.headers.get("Content-Disposition"), "Sleigh-the-Menu-Christmas-Dinner.pdf");
      return response.blob().then(function (blob) {
        return deliverPdf(blob, filename).then(function () { return filename; });
      });
    }).then(function () {
      setSaveMenuState("success", "Menu and recipes saved.");
      saveResetTimer = window.setTimeout(function () { setSaveMenuState("idle", ""); }, 2200);
    }).catch(function (error) {
      setSaveMenuState("error", (error && error.message) || "The PDF could not be prepared. Try again.");
      saveResetTimer = window.setTimeout(function () { setSaveMenuState("idle", ""); }, 3200);
    }).then(function () {
      savingPdf = false;
      var button = document.getElementById("save-menu");
      if (button) button.disabled = false;
    });
  }

  function inviteDismissKey() {
    return "sleigh.inviteDismissed." + (dinnerId || "");
  }

  function inviteRevisionKey(state) {
    return String((state && state.id) || dinnerId || "") + ":" + String((state && state.revision) || "");
  }

  function coursePlaceholder(state) {
    var workflow = (state && state.workflow) || "collecting";
    var guests = (state && state.guests) || [];
    if (workflow === "awaiting_clarification") return "Waiting for a clearer reply";
    if (workflow === "preparing_menu" || workflow === "finding_groceries" || workflow === "reviewing_preferences") {
      return "Preparing this course";
    }
    if (workflow === "awaiting_replies" || workflow === "partially_responded" || workflow === "ready_to_plan") {
      return "Awaiting guest replies";
    }
    if (guests.length || workflow === "awaiting_confirmation") return "Waiting for invitation confirmation";
    return "Waiting for your guest list";
  }

  function titleCaseDinner(title) {
    if (!title) return "Christmas Dinner";
    return title.replace(/\bchristmas dinner\b/i, "Christmas Dinner");
  }

  function formatMinutes(value) {
    var minutes = Number(value) || 0;
    if (minutes >= 60) {
      var hours = Math.floor(minutes / 60);
      var mins = minutes % 60;
      return hours + " hr" + (mins ? " " + mins + " min" : "");
    }
    return minutes + " min";
  }

  function courseTime(course) {
    if (course.time_label) return course.time_label;
    if (course.minutes == null) return "";
    return formatMinutes(course.minutes);
  }

  function renderMenu(menu) {
    var title = document.getElementById("menu-title");
    var when = document.getElementById("menu-when");
    var guests = document.getElementById("menu-guests");
    var foot = document.getElementById("menu-foot");
    var hint = document.getElementById("menu-hint");
    var placeholder = coursePlaceholder(dinnerState || { workflow: "collecting", guests: [] });

    var state = dinnerState || {};
    var date = state.event_date || "";
    var diners = state.diner_count || menu.guest_count;
    var cuisine = state.cuisine || "";
    var budget = menu.budget;
    var summary = [date, menu.serve_time].filter(Boolean).join(" · ");
    var meta = [];
    if (diners) meta.push(diners + (diners === 1 ? " diner" : " diners"));
    if (cuisine) meta.push(cuisine);
    if (budget != null) meta.push("$" + Number(budget).toFixed(0) + " budget");

    if (menu.is_empty) {
      title.textContent = "The menu is blank";
      when.textContent = emptyMenuCopy(dinnerState || { workflow: "collecting", guests: [] });
      guests.textContent = summary || (titleCaseDinner(menu.title) + " · " + menu.serve_time);
      foot.textContent = "The Chef has not plated anything yet.";
      foot.hidden = false;
      if (hint) hint.hidden = true;
    } else {
      title.textContent = titleCaseDinner(menu.title);
      when.textContent = summary || ("Served at " + menu.serve_time);
      guests.textContent = meta.join(" · ") || menu.serve_time;
      foot.textContent = "";
      foot.hidden = true;
      if (hint) hint.hidden = false;
    }
    var budgetLine = document.getElementById("menu-budget");
    var review = document.getElementById("menu-review");
    if (budgetLine) {
      if (budget != null) {
        var cart = state.cart || {};
        var total = cart.purchase_total != null ? cart.purchase_total : (cart.total || menu.total || 0);
        budgetLine.hidden = false;
        if (cart.unpriced_count) {
          budgetLine.textContent = "Estimated grocery total " + groceryTotalLabel(cart) + " of $" + Number(budget).toFixed(0) +
            " · " + cart.unpriced_count + " price" + (cart.unpriced_count === 1 ? "" : "s") + " unavailable";
        } else {
          budgetLine.textContent = total
            ? "Estimated grocery total $" + Number(total).toFixed(2) + " of $" + Number(budget).toFixed(0)
            : "Budget $" + Number(budget).toFixed(0);
        }
      } else {
        budgetLine.hidden = true;
      }
    }
    if (review) review.hidden = menu.is_empty;

    menu.courses.forEach(function (course) {
      var slot = document.querySelector('.course-slot[data-course="' + course.course + '"]');
      if (!slot) return;
      var note = slot.querySelector("em");
      var cue = slot.querySelector(".recipe-cue");
      var view = slot.querySelector(".recipe-view");
      if (!course.dish) {
        slot.className = "course-slot waiting";
        slot.removeAttribute("tabindex");
        slot.removeAttribute("role");
        slot.removeAttribute("aria-label");
        slot.querySelector("strong").textContent = placeholder;
        if (note) note.remove();
        if (cue) cue.remove();
        if (view) view.remove();
        return;
      }
      slot.querySelector("strong").textContent = course.dish;
      if (cue) cue.remove();
      if (!note) {
        note = document.createElement("em");
        slot.appendChild(note);
      }
      var bits = [];
      var time = courseTime(course);
      if (time) bits.push(time);
      var costLabel = courseCostLabel(course);
      if (costLabel) bits.push(costLabel);
      note.textContent = bits.join(" · ");
      if (recipeReady(course.course)) {
        slot.className = "course-slot live";
        slot.tabIndex = 0;
        slot.setAttribute("role", "button");
        slot.setAttribute("aria-label", "View recipe for " + course.dish);
        if (!view) {
          view = document.createElement("span");
          view.className = "recipe-view";
          view.textContent = "View recipe →";
          slot.appendChild(view);
        }
      } else {
        slot.className = "course-slot";
        slot.removeAttribute("tabindex");
        slot.removeAttribute("role");
        slot.removeAttribute("aria-label");
        if (view) view.remove();
      }
    });
    renderGuests((dinnerState && dinnerState.guests) || window.__sleighGuests || []);
    renderConfirm(dinnerState);
    updateSaveMenuButton(menu);
  }

  function linkLabel(item) {
    if (item.link_label) return item.link_label;
    var store = String(item.store || "").toLowerCase();
    if (item.url) return store.indexOf("target") >= 0 ? "Search Target" : "Search Walmart";
    return "Link unavailable";
  }

  function priceLabel(item) {
    if (item.owned) return "Already have";
    if (item.price == null || item.price_status === "unavailable") return unknownPriceLabel();
    if (item.price_status === "verified") return "Verified price " + money(item.price);
    return "Estimated price " + money(item.price);
  }

  function prettyAmount(quantity) {
    var text = String(quantity || "").trim();
    var amounts = { "0.125": "⅛", "0.25": "¼", "0.5": "½", "0.75": "¾", "1.5": "1½", "2.5": "2½", "3.5": "3½" };
    return amounts[text] || text.replace(/\.0+$/, "");
  }

  function displayUnit(unit, amount) {
    var canon = String(unit || "").trim().toLowerCase();
    var plurals = { cup: "cups", clove: "cloves", leaf: "leaves", leaves: "leaves", sprig: "sprigs", loaf: "loaves", bean: "beans", pinch: "pinches", slice: "slices" };
    var singulars = { teaspoons: "tsp", teaspoon: "tsp", tablespoons: "tbsp", tablespoon: "tbsp", cups: "cup", pounds: "lb", lbs: "lb", pound: "lb", ounces: "oz", ounce: "oz", cloves: "clove", leaves: "leaf", sprigs: "sprig", loaves: "loaf", beans: "bean", pinches: "pinch" };
    canon = singulars[canon] || canon;
    if (canon === "whole") return "";
    if (canon === "tsp" || canon === "tbsp" || canon === "lb" || canon === "oz" || canon === "fl oz" || canon === "small") return canon;
    var number = Number(amount);
    if (!(number > 1) && amount !== "1½" && amount !== "2½" && amount !== "3½") return canon === "leaves" ? "leaf" : canon;
    return plurals[canon] || canon;
  }

  function ingredientLine(item) {
    var qty = String(item.quantity || "").trim();
    var unit = String(item.unit || "").trim();
    var name = String(item.name || item.item || "").trim();
    var line = String(item.line || "").trim();
    var staleUnitless = Boolean(unit) && /^\d+(\.\d+)?\s+/.test(line) && line.toLowerCase().indexOf(unit.toLowerCase()) < 0 && !/[½¼¾⅓⅔⅛]/.test(line);
    if (line && !staleUnitless) return line;
    if (!qty) return name;
    if (/^to taste$/i.test(qty)) return (name ? name.charAt(0).toUpperCase() + name.slice(1) : "Seasoning") + ", to taste";
    if (/^pinch$/i.test(qty) && !unit) return "Pinch of " + name.toLowerCase();
    var amount = prettyAmount(qty);
    if (!unit) return (amount + " " + name).trim();
    var shown = displayUnit(unit, amount);
    var lowerUnit = unit.toLowerCase();
    if (lowerUnit === "small") return (amount + " small " + name).trim();
    if (lowerUnit === "whole") return (amount + " " + name).trim();
    if ((lowerUnit === "leaf" || lowerUnit === "leaves") && /\bleaves?\b/i.test(name)) return (amount + " " + name).trim();
    if (lowerUnit === "loaf") return (amount + " " + name).trim();
    if ((lowerUnit === "bean" || lowerUnit === "beans") && /\bbeans?\b/i.test(name)) return (amount + " " + name).trim();
    return (amount + " " + shown + " " + name).trim();
  }

  function purchaseSummary(cart) {
    var purchase = cart && (cart.purchase_total != null ? cart.purchase_total : cart.total);
    if (cart && cart.unpriced_count) {
      return {
        label: "Priced subtotal",
        amount: groceryTotalLabel(cart),
        missing: cart.unpriced_count + (cart.unpriced_count === 1 ? " price unavailable" : " prices unavailable"),
      };
    }
    return { label: "Estimated purchase total", amount: groceryTotalLabel(cart), missing: "" };
  }

  function renderCart(cart) {
    var items = (cart && cart.items) || [];
    cartItems.innerHTML = "";
    var workflow = (dinnerState && dinnerState.workflow) || "";
    var menuReady = dinnerState && dinnerState.menu && !dinnerState.menu.is_empty;
    cartEmpty.hidden = items.length > 0;
    var shoppingError = dinnerState && dinnerState.current_error && dinnerState.current_error.scope === "shopping";
    var pricing = pricingInProgress() || retryingShopping;
    cartEmpty.textContent = menuReady
      ? (shoppingError
          ? "Grocery prices need another try. The ingredient list is still here."
          : (pricing ? "Shopper is pricing the grocery list." : "The cart is waiting for grocery prices."))
      : "The cart is waiting for the menu. Shopper will add ingredients here.";
    cartTotal.hidden = items.length === 0;
    if (cartExpand) cartExpand.hidden = items.length === 0;
    var refresh = document.getElementById("cart-refresh-prices");
    var canRefresh = menuReady && items.length > 0 && !pricing && Boolean(cart && cart.unpriced_count);
    if (refresh) refresh.hidden = !canRefresh;
    if (!pricing) {
      retryingShopping = false;
      setRetryButtons(false);
    } else {
      setRetryButtons(true, "Refreshing prices…");
    }
    items.forEach(function (item) {
      var row = document.createElement("li");
      row.className = "cart-item";
      var main = document.createElement("div");
      var name = document.createElement("strong");
      name.textContent = item.item;
      var meta = document.createElement("span");
      meta.className = "cart-meta";
      meta.textContent = [item.quantity, item.store, item.owned ? "Already have" : ""].filter(Boolean).join(" · ");
      main.append(name, meta);
      var price = document.createElement("span");
      price.className = "cart-price";
      price.textContent = item.owned ? "Owned" : (item.price == null || item.price_status === "unavailable" ? unknownPriceLabel() : money(item.price));
      var buy = document.createElement("a");
      buy.className = "button secondary buy";
      buy.textContent = linkLabel(item);
      if (item.url) {
        buy.href = item.url;
        buy.target = "_blank";
        buy.rel = "noopener";
      } else {
        buy.className += " disabled";
      }
      row.append(main, price, buy);
      cartItems.appendChild(row);
    });
    var note = unavailablePriceNote(cart);
    cartNote.hidden = !note;
    cartNote.textContent = note;
    cartTotal.innerHTML = "";
    var summary = purchaseSummary(cart);
    var label = document.createElement("span");
    label.textContent = summary.missing ? summary.label + " · " + summary.missing : summary.label;
    var amount = document.createElement("span");
    amount.textContent = summary.amount;
    cartTotal.append(label, amount);
    if (cartDialog && cartDialog.open) renderExpandedCart(cart);
  }

  function renderExpandedCart(cart) {
    var body = document.getElementById("cart-dialog-body");
    var foot = document.getElementById("cart-dialog-foot");
    var meta = document.getElementById("cart-dialog-meta");
    var items = (cart && cart.items) || [];
    var budget = dinnerState && dinnerState.menu ? dinnerState.menu.budget : null;
    meta.textContent = items.length + (items.length === 1 ? " item" : " items");
    body.innerHTML = "";
    CATEGORIES.forEach(function (category) {
      var groupItems = items.filter(function (item) { return (item.category || "Other") === category; });
      if (!groupItems.length) return;
      var group = document.createElement("section");
      group.className = "cart-group";
      var heading = document.createElement("h3");
      heading.textContent = category;
      group.appendChild(heading);
      groupItems.forEach(function (item) {
        var line = document.createElement("div");
        line.className = "cart-line";
        var toggle = document.createElement("label");
        toggle.className = "owned-toggle";
        var box = document.createElement("input");
        box.type = "checkbox";
        box.checked = Boolean(item.owned);
        box.setAttribute("data-item-id", item.id);
        box.addEventListener("change", function () {
          setOwned(item.id, box.checked);
        });
        toggle.append(box, document.createTextNode("Already have"));
        var info = document.createElement("div");
        var name = document.createElement("strong");
        name.textContent = item.item;
        var detail = document.createElement("p");
        detail.textContent = [item.quantity, item.store, item.course, item.owned ? "Already have" : (item.price == null || item.price_status === "unavailable" ? "" : "Estimated price")].filter(Boolean).join(" · ");
        info.append(name, detail);
        if (item.note) {
          var note = document.createElement("p");
          note.textContent = item.note;
          info.appendChild(note);
        }
        if (item.url) {
          var link = document.createElement("a");
          link.href = item.url;
          link.target = "_blank";
          link.rel = "noopener";
          link.textContent = linkLabel(item);
          info.appendChild(link);
        }
        var price = document.createElement("strong");
        price.textContent = item.owned ? "Already have" : (item.price == null || item.price_status === "unavailable" ? unknownPriceLabel() : money(item.price));
        line.append(toggle, info, price);
        group.appendChild(line);
      });
      body.appendChild(group);
    });
    var summary = purchaseSummary(cart);
    var remaining = budget == null ? null : Number(budget) - Number((cart.purchase_total != null ? cart.purchase_total : cart.total) || 0);
    var bits = [summary.label + " " + summary.amount];
    var note = unavailablePriceNote(cart);
    if (note) {
      bits.push(note);
    } else if (remaining != null) {
      bits.push("Remaining budget " + money(remaining));
    }
    if (cart.owned_count) bits.push(cart.owned_count + " already have");
    foot.textContent = bits.join(" · ");
  }

  function setOwned(itemId, owned) {
    if (!dinnerId) return;
    request("/dinners/" + dinnerId + "/pantry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ item_id: itemId, owned: owned }),
    }).then(function (payload) {
      if (dinnerState) {
        dinnerState.cart = payload.cart;
        dinnerState.menu = payload.menu;
      }
      renderCart(payload.cart);
      if (dinnerState && dinnerState.menu) renderMenu(dinnerState.menu);
    }).catch(function (error) {
      console.warn("pantry update failed", error && error.message);
    });
  }

  function openRecipe(course) {
    if (!dinnerId || !recipeReady(course)) return;
    var menuCard = document.getElementById("menu-card");
    recipeMenuScroll = menuCard ? menuCard.scrollTop : 0;
    recipePageScroll = window.scrollY || 0;
    var local = dinnerState && dinnerState.recipes && dinnerState.recipes[course];
    var show = function (recipe) {
      lastFocus = document.activeElement;
      document.getElementById("recipe-course").textContent = course;
      document.getElementById("recipe-title").textContent = recipe.dish || "Recipe";
      document.getElementById("recipe-description").textContent = recipe.description || "";
      var source = document.getElementById("recipe-source");
      var sourceUrl = String(recipe.source_url || "");
      if (source) {
        source.innerHTML = "";
        if (/^https?:\/\//i.test(sourceUrl)) {
          var link = document.createElement("a");
          link.href = sourceUrl;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "Recipe adapted from " + (recipe.source_name || "the original recipe") + " ↗";
          source.appendChild(link);
          source.hidden = false;
        } else {
          source.hidden = true;
        }
      }
      var times = [];
      if (recipe.servings) times.push(["Servings", String(recipe.servings)]);
      if (recipe.prep_minutes != null) times.push(["Prep", recipe.prep_minutes + " min"]);
      if (recipe.cook_minutes != null) times.push(["Cook", recipe.cook_minutes + " min"]);
      if (recipe.rest_minutes) times.push(["Rest", recipe.rest_minutes + " min"]);
      if (recipe.chill_minutes) times.push(["Chill", formatMinutes(recipe.chill_minutes)]);
      if (recipe.total_minutes) times.push(["Total", formatMinutes(recipe.total_minutes)]);
      var courseState = ((dinnerState && dinnerState.menu && dinnerState.menu.courses) || []).filter(function (item) {
        return item.course === course;
      })[0];
      var recipeCost = recipe.estimated_cost != null ? recipe.estimated_cost : (courseState && courseState.cost);
      if (recipeCost != null) times.push(["Estimated recipe cost", money(recipeCost)]);
      var meta = document.getElementById("recipe-meta");
      meta.innerHTML = "";
      times.forEach(function (pair) {
        var item = document.createElement("li");
        var label = document.createElement("span");
        label.textContent = pair[0];
        var value = document.createElement("strong");
        value.textContent = pair[1];
        item.append(label, value);
        meta.appendChild(item);
      });
      var ingredients = document.getElementById("recipe-ingredients");
      ingredients.innerHTML = "";
      (recipe.ingredients || []).forEach(function (item) {
        var li = document.createElement("li");
        li.textContent = ingredientLine(item);
        ingredients.appendChild(li);
      });
      var steps = document.getElementById("recipe-steps");
      steps.innerHTML = "";
      (recipe.steps || []).forEach(function (step) {
        var li = document.createElement("li");
        li.textContent = step;
        steps.appendChild(li);
      });
      document.getElementById("recipe-diet").textContent = (recipe.dietary_notes || []).join(" ");
      openRecipeCourse = course;
      resetCopyButton();
      if (guestDialog && guestDialog.open) closeGuestModal(false);
      recipeDialog.showModal();
      syncModalLock();
      document.getElementById("recipe-close").focus();
    };
    if (local) {
      show(local);
      return;
    }
    request("/dinners/" + dinnerId + "/recipes/" + course).then(show).catch(function (error) {
      console.warn("recipe unavailable", error && error.message);
    });
  }

  function resetCopyButton() {
    var button = document.getElementById("recipe-copy");
    var label = document.getElementById("recipe-copy-label");
    if (copyResetTimer) window.clearTimeout(copyResetTimer);
    if (button) button.classList.remove("is-copied");
    if (label) label.textContent = "Copy Recipe";
  }

  function showCopyFallback(text) {
    var area = document.getElementById("copy-fallback-text");
    if (!copyFallbackDialog || !area) return;
    area.value = text;
    copyFallbackDialog.showModal();
    area.focus();
    area.select();
  }

  function markCopied() {
    var button = document.getElementById("recipe-copy");
    var label = document.getElementById("recipe-copy-label");
    if (button) button.classList.add("is-copied");
    if (label) label.textContent = "Copied!";
    copyResetTimer = window.setTimeout(resetCopyButton, 2000);
  }

  function copyCurrentRecipe() {
    var recipes = (dinnerState && dinnerState.recipes) || {};
    var recipe = recipes[openRecipeCourse];
    if (!recipe) return;
    var text = recipeCopyText(recipe);
    var body = document.querySelector(".recipe-card-body");
    var scroll = body ? body.scrollTop : 0;
    var succeed = function () {
      markCopied();
      if (body) body.scrollTop = scroll;
    };
    var fail = function () {
      showCopyFallback(text);
      if (body) body.scrollTop = scroll;
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(succeed).catch(fail);
      return;
    }
    fail();
  }

  function closeRecipe() {
    if (recipeDialog.open) recipeDialog.close();
    if (copyFallbackDialog && copyFallbackDialog.open) copyFallbackDialog.close();
    resetCopyButton();
    syncModalLock();
    var menuCard = document.getElementById("menu-card");
    if (menuCard) menuCard.scrollTop = recipeMenuScroll;
    window.scrollTo(0, recipePageScroll);
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  function openCart() {
    lastFocus = document.activeElement;
    if (guestDialog && guestDialog.open) closeGuestModal(false);
    renderExpandedCart((dinnerState && dinnerState.cart) || { items: [] });
    cartDialog.showModal();
    syncModalLock();
    document.getElementById("cart-close").focus();
  }

  function closeCart() {
    if (cartDialog.open) cartDialog.close();
    syncModalLock();
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  function allergyText(allergy) {
    if (!allergy) return "";
    if (typeof allergy === "string") return allergy;
    var name = allergy.ingredient || allergy.name || "";
    if (allergy.severity && allergy.severity !== "unspecified") return name + " (" + allergy.severity + ")";
    return name;
  }

  function detailLine(label, value) {
    if (!value || (Array.isArray(value) && !value.length)) return null;
    var text = Array.isArray(value) ? value.filter(Boolean).join(", ") : String(value);
    if (!text) return null;
    var line = document.createElement("p");
    line.textContent = label + ": " + text;
    return line;
  }

  function guestResponseCount(responded, total) {
    var noun = Number(total) === 1 ? "guest" : "guests";
    return String(responded || 0) + " of " + String(total || 0) + " " + noun + " responded";
  }

  function dietPreferenceText(guest) {
    if (!guest || !guest.diet || guest.diet === "unknown" || guest.diet === "none") return "";
    return String(guest.diet).replace(/_/g, "-");
  }

  function normalizeDetailValue(value) {
    return String(value || "").trim().toLowerCase().replace(/_/g, "-");
  }

  function restrictionTexts(guest) {
    return ((guest && guest.dietary_restrictions) || []).map(function (item) {
      return String(item || "").trim();
    }).filter(Boolean);
  }

  function restrictionsRepeatPreference(guest) {
    var preference = normalizeDetailValue(dietPreferenceText(guest));
    var restrictions = restrictionTexts(guest).map(normalizeDetailValue);
    if (!preference || !restrictions.length) return false;
    return restrictions.every(function (item) { return item === preference; });
  }

  function guestStatusTone(guest) {
    var label = (guest && (guest.label || guestStatusLabel(guest))) || "";
    if (label === "Attending" || label === "Reply received") return "attending";
    if (label === "Declined") return "declined";
    if (label === "Awaiting clarification") return "clarify";
    if (label === "Invitation failed") return "failed";
    return "pending";
  }

  function otherDialogOpen() {
    return Boolean(
      (recipeDialog && recipeDialog.open) ||
      (cartDialog && cartDialog.open) ||
      (inviteDialog && inviteDialog.open) ||
      (confirmDialog && confirmDialog.open)
    );
  }

  function syncModalLock() {
    setModalOpen(Boolean(
      (guestDialog && guestDialog.open) ||
      (inviteDialog && inviteDialog.open) ||
      (recipeDialog && recipeDialog.open) ||
      (cartDialog && cartDialog.open) ||
      (confirmDialog && confirmDialog.open)
    ));
  }

  function guestStatusChevron() {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "guest-status-chevron");
    svg.setAttribute("viewBox", "0 0 12 12");
    svg.setAttribute("width", "10");
    svg.setAttribute("height", "10");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    var path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", "M4.2 2.4 L8 6 L4.2 9.6");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.7");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    svg.appendChild(path);
    return svg;
  }

  function setProgress(progress, bar, tracker) {
    if (progress) {
      progress.setAttribute("aria-valuemax", String(tracker.total || 0));
      progress.setAttribute("aria-valuenow", String(tracker.responded || 0));
    }
    if (bar) bar.style.width = tracker.total ? Math.round((tracker.responded / tracker.total) * 100) + "%" : "0%";
  }

  function renderGuestTracker(state) {
    var box = document.getElementById("guest-status");
    var list = document.getElementById("guest-status-list");
    var count = document.getElementById("guest-status-count");
    var dialogCount = document.getElementById("guest-dialog-count");
    var bar = document.getElementById("guest-status-bar");
    var dialogBar = document.getElementById("guest-dialog-bar");
    var progress = document.getElementById("guest-status-progress");
    var dialogProgress = document.getElementById("guest-dialog-progress");
    var badge = document.getElementById("hq-badge");
    var tracker = (state && state.guest_tracker) || { guests: [], total: 0, responded: 0, awaiting: 0 };
    var guests = tracker.guests || [];
    var countText = guestResponseCount(tracker.responded, tracker.total);
    var activeGuestId = "";
    if (!box) return;
    box.hidden = !guests.length;
    var toggle = document.getElementById("guest-status-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", guestDialog && guestDialog.open ? "true" : "false");
    if (count) count.textContent = countText;
    if (dialogCount) dialogCount.textContent = countText;
    setProgress(progress, bar, tracker);
    setProgress(dialogProgress, dialogBar, tracker);
    if (!guests.length && guestDialog && guestDialog.open) closeGuestModal(false);
    if (list) {
      var dialogBody = document.getElementById("guest-dialog-body");
      guestBodyScroll = dialogBody ? dialogBody.scrollTop : 0;
      if (document.activeElement && list.contains(document.activeElement)) {
        activeGuestId = document.activeElement.getAttribute("data-guest-id") || "";
      }
      list.innerHTML = "";
      guests.forEach(function (guest) {
        var item = document.createElement("li");
        var row = document.createElement("button");
        row.type = "button";
        row.className = "guest-status-row " + guestStatusTone(guest);
        row.setAttribute("data-guest-id", guest.id || "");
        row.setAttribute("aria-expanded", expandedGuestId === guest.id ? "true" : "false");
        var name = document.createElement("span");
        name.textContent = guest.name || "Guest";
        var meta = document.createElement("span");
        meta.className = "guest-status-meta";
        var status = document.createElement("span");
        status.className = "guest-status-label";
        status.textContent = guest.label || guestStatusLabel(guest);
        meta.append(status, guestStatusChevron());
        row.append(name, meta);
        row.addEventListener("click", function () {
          expandedGuestId = expandedGuestId === guest.id ? "" : guest.id;
          renderGuestTracker(dinnerState);
        });
        item.appendChild(row);
        if (expandedGuestId === guest.id) {
          var detail = document.createElement("div");
          detail.className = "guest-status-detail";
          var restrictions = restrictionsRepeatPreference(guest) ? [] : restrictionTexts(guest);
          [
            detailLine("Email", guest.email),
            detailLine("Attendance", guest.attendance === "attending" ? "Attending" : guest.attendance === "declined" ? "Declined" : "Not confirmed"),
            detailLine("Dietary preference", dietPreferenceText(guest)),
            detailLine("Dietary restrictions", restrictions),
            detailLine("Allergies", (guest.allergies || []).map(allergyText)),
            detailLine("Intolerances", guest.intolerances),
            detailLine("Foods to avoid", [].concat(guest.disliked_foods || [], guest.disliked_ingredients || [])),
            detailLine("Enjoyment preferences", [].concat(guest.preferred_foods || [], guest.preferred_cuisines || [])),
            detailLine("Notes", guest.additional_notes),
          ].forEach(function (line) {
            if (line) detail.appendChild(line);
          });
          item.appendChild(detail);
        }
        list.appendChild(item);
      });
      if (dialogBody) dialogBody.scrollTop = guestBodyScroll;
      if (activeGuestId) {
        var restored = list.querySelector('[data-guest-id="' + activeGuestId.replace(/"/g, "") + '"]');
        if (restored) restored.focus();
      }
    }
    if (badge) {
      var pending = tracker.awaiting || 0;
      badge.hidden = !pending;
      badge.textContent = pending ? String(pending) : "";
    }
  }

  function renderGuests(guests) {
    var list = document.getElementById("guest-progress");
    if (!list) return;
    list.innerHTML = "";
    var trackerGuests = ((dinnerState && dinnerState.guest_tracker) || {}).guests || [];
    var rows = trackerGuests.length ? trackerGuests : guests;
    list.hidden = !rows.length;
    rows.forEach(function (guest) {
      var item = document.createElement("li");
      item.textContent = guest.name + " · " + guestStatusLabel(guest);
      list.appendChild(item);
    });
    renderGuestTracker(dinnerState);
  }

  function showMode(mode) {
    dinnerMode = mode === "demo" ? "demo" : "live";
    document.getElementById("demo-button").classList.toggle("active", dinnerMode === "demo");
    document.getElementById("live-button").classList.toggle("active", dinnerMode === "live");
    document.getElementById("demo-button").setAttribute("aria-checked", dinnerMode === "demo" ? "true" : "false");
    document.getElementById("live-button").setAttribute("aria-checked", dinnerMode === "live" ? "true" : "false");
    if (!modeBanner) return;
    var workflow = (dinnerState && dinnerState.workflow) || "collecting";
    if (dinnerMode === "demo") {
      modeBanner.hidden = false;
      modeBanner.textContent = "Demonstration mode. Guests are fictional, and no email is sent.";
    } else if (workflow === "collecting" || workflow === "awaiting_confirmation") {
      modeBanner.hidden = false;
      modeBanner.textContent = "Live dinner. Invitations are sent only after you confirm.";
    } else {
      modeBanner.hidden = true;
    }
  }

  function fillInviteEdit(payload) {
    var date = document.getElementById("invite-edit-date");
    var time = document.getElementById("invite-edit-time");
    var cuisine = document.getElementById("invite-edit-cuisine");
    var budget = document.getElementById("invite-edit-budget");
    var guestsBox = document.getElementById("invite-edit-guests");
    if (date && !date.dataset.dirty) date.value = payload.event_date || "";
    if (time && !time.dataset.dirty) time.value = payload.serve_time || "";
    if (cuisine && !cuisine.dataset.dirty) cuisine.value = payload.cuisine || "";
    if (budget && !budget.dataset.dirty) budget.value = payload.budget != null ? String(payload.budget) : "";
    if (!guestsBox || guestsBox.dataset.dirty) return;
    guestsBox.innerHTML = "";
    (payload.guests || []).forEach(function (guest, index) {
      var wrap = document.createElement("div");
      wrap.className = "invite-edit-guest";
      wrap.innerHTML = "";
      var nameLabel = document.createElement("label");
      nameLabel.className = "invite-host";
      nameLabel.textContent = "Guest name";
      var nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.maxLength = 80;
      nameInput.value = guest.name || "";
      nameInput.dataset.guestName = String(index);
      nameLabel.appendChild(nameInput);
      var emailLabel = document.createElement("label");
      emailLabel.className = "invite-host";
      emailLabel.textContent = "Guest email";
      var emailInput = document.createElement("input");
      emailInput.type = "email";
      emailInput.maxLength = 120;
      emailInput.value = guest.email || "";
      emailInput.dataset.guestEmail = String(index);
      emailLabel.appendChild(emailInput);
      wrap.append(nameLabel, emailLabel);
      guestsBox.appendChild(wrap);
    });
  }

  function setModalOpen(open) {
    document.body.classList.toggle("modal-open", Boolean(open));
  }

  function syncInviteViewport() {
    if (!inviteDialog || !window.visualViewport) return;
    inviteDialog.style.setProperty("--invite-vvh", Math.round(window.visualViewport.height) + "px");
  }

  function syncGuestViewport() {
    if (!guestDialog || !window.visualViewport) return;
    guestDialog.style.setProperty("--guest-vvh", Math.round(window.visualViewport.height) + "px");
  }

  function openGuestModal() {
    var box = document.getElementById("guest-status");
    if (!guestDialog || guestDialog.open || !box || box.hidden || otherDialogOpen()) return;
    lastFocus = document.getElementById("guest-status-toggle") || document.activeElement;
    crewScrollBeforeModal = crewThread ? crewThread.scrollTop : 0;
    guestDialog.showModal();
    syncModalLock();
    syncGuestViewport();
    var toggle = document.getElementById("guest-status-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", "true");
    renderGuestTracker(dinnerState);
    var close = document.getElementById("guest-close");
    if (close) close.focus();
  }

  function closeGuestModal(restoreFocus) {
    if (guestDialog && guestDialog.open) guestDialog.close();
    syncModalLock();
    var toggle = document.getElementById("guest-status-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", "false");
    if (crewThread) crewThread.scrollTop = crewScrollBeforeModal;
    if (restoreFocus === false) return;
    if (toggle && toggle.focus && !document.getElementById("guest-status").hidden) toggle.focus();
    else if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  function openInviteModal() {
    if (!inviteDialog || inviteDialog.open) return;
    if (guestDialog && guestDialog.open) closeGuestModal(false);
    lastFocus = document.activeElement;
    inviteDialog.showModal();
    syncModalLock();
    syncInviteViewport();
    var close = document.getElementById("invite-close");
    if (close) close.focus();
  }

  function closeInviteModal(dismissed) {
    if (inviteDialog && inviteDialog.open) inviteDialog.close();
    syncModalLock();
    var pending = document.getElementById("invite-pending");
    if (dismissed && dinnerState && dinnerState.confirmation) {
      window.sessionStorage.setItem(inviteDismissKey(), inviteRevisionKey(dinnerState));
    }
    if (pending && dinnerState && dinnerState.confirmation) pending.hidden = false;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  function renderConfirm(state) {
    var payload = state && state.confirmation;
    var pending = document.getElementById("invite-pending");
    var pendingText = document.getElementById("invite-pending-text");
    document.body.classList.toggle("awaiting-confirm", Boolean(payload));
    if (!payload) {
      if (pending) pending.hidden = true;
      if (inviteDialog && inviteDialog.open) closeInviteModal(false);
      window.sessionStorage.removeItem(inviteDismissKey());
      inviteOpenedFor = "";
      return;
    }
    document.getElementById("invite-title").textContent = titleCaseDinner(payload.title || "Christmas Dinner");
    document.getElementById("invite-when").textContent = [payload.event_date, payload.serve_time].filter(Boolean).join(" · ");
    var meta = [];
    if (payload.cuisine) meta.push(payload.cuisine);
    if (payload.diner_count) meta.push(payload.diner_count + (payload.diner_count === 1 ? " diner" : " diners"));
    if (payload.budget != null) meta.push("$" + Number(payload.budget).toFixed(0) + " budget");
    document.getElementById("invite-meta").textContent = meta.join(" · ");
    var list = document.getElementById("invite-guests");
    list.innerHTML = "";
    (payload.guests || []).forEach(function (guest) {
      var item = document.createElement("li");
      var name = document.createElement("span");
      name.textContent = guest.name || "Guest";
      var email = document.createElement("span");
      email.textContent = guest.email;
      item.append(name, email);
      list.appendChild(item);
    });
    fillInviteEdit(payload);
    var hostField = document.getElementById("invite-host-name");
    if (hostField && payload.host_name && !hostField.value) hostField.value = payload.host_name;
    var verify = state && state.host_verification;
    var verifyBox = document.getElementById("invite-verify");
    var rememberedBox = document.getElementById("invite-verify-remembered");
    var needsVerify = Boolean(verify && verify.required && !verify.verified);
    var showRemembered = Boolean(verify && verify.required && verify.verified && verify.email);
    if (verifyBox) verifyBox.hidden = !needsVerify;
    if (rememberedBox) rememberedBox.hidden = !showRemembered;
    if (showRemembered) {
      var verifiedEmail = document.getElementById("invite-verified-email");
      if (verifiedEmail) verifiedEmail.textContent = verify.email;
    }
    if (needsVerify) ensureTurnstile();
    if (verify && verify.email) {
      var emailField = document.getElementById("invite-host-email");
      if (emailField && !emailField.value) emailField.value = verify.email;
    }
    var sendButtonEl = document.getElementById("invite-send");
    if (sendButtonEl) sendButtonEl.disabled = needsVerify || inviteSending;
    var hint = document.getElementById("invite-confirm-hint");
    if (hint) hint.hidden = !needsVerify;
    var guestCount = (payload.guests || []).length;
    if (pendingText) pendingText.textContent = guestCount + (guestCount === 1 ? " invitation" : " invitations") + " awaiting confirmation";
    var dismissed = window.sessionStorage.getItem(inviteDismissKey()) === inviteRevisionKey(state);
    if (pending) pending.hidden = !dismissed || Boolean(inviteDialog && inviteDialog.open);
    var revisionKey = inviteRevisionKey(state);
    if (!dismissed && inviteOpenedFor !== revisionKey) {
      inviteOpenedFor = revisionKey;
      openInviteModal();
    }
  }

  function applyState(state) {
    dinnerState = state;
    var proceedBanner = document.getElementById("proceed-banner");
    if (proceedBanner) proceedBanner.hidden = !(state && state.can_proceed);
    managerThread.innerHTML = "";
    crewThread.innerHTML = "";
    seen = {};
    liveBubble = null;
    crewPinned = true;
    state.chat.forEach(addChat);
    state.hq.forEach(addHq);
    window.__sleighGuests = state.guests || [];
    renderMenu(state.menu);
    renderGuests(state.guests || []);
    renderGuestTracker(state);
    renderCart(state.cart);
    renderConfirm(state);
    showMode(state.mode);
    setStatus(state.status);
    if (!state.running) retryingShopping = false;
    setWorking(Boolean(state.running) && !(state.current_error && state.current_error.scope === "shopping"));
    applyCurrentError(state);
    settleThread(managerThread);
    settleThread(crewThread);
    crewPinned = true;
    window.requestAnimationFrame(function () {
      settleThread(managerThread);
      settleThread(crewThread);
    });
  }

  function settleThread(thread) {
    thread.scrollTop = thread.scrollHeight;
    var box = thread.getBoundingClientRect();
    var last = thread.lastElementChild;
    if (!last) return;
    for (var i = 0; i < thread.children.length; i += 1) {
      var rect = thread.children[i].getBoundingClientRect();
      if (rect.bottom <= box.top + 1) continue;
      var clippedTop = box.top - rect.top;
      if (clippedTop > 2 && clippedTop < rect.height - 8) {
        var nextTop = thread.scrollTop + clippedTop;
        var lastRect = last.getBoundingClientRect();
        if (lastRect.bottom - clippedTop <= box.bottom + 1) thread.scrollTop = nextTop;
      }
      break;
    }
  }

  function closeStream() {
    if (source) {
      source.close();
      source = null;
    }
  }

  function listen(type, handler) {
    source.addEventListener(type, function (event) {
      if (!event || event.data == null || event.data === "") return;
      handler(JSON.parse(event.data));
    });
  }

  function reloadDinner() {
    if (!dinnerId) return;
    var id = dinnerId;
    var seq = bootSeq;
    loadDinner(id).then(function (state) {
      if (seq !== bootSeq || dinnerId !== id) return;
      applyState(state);
    }).catch(function () {});
  }

  function connect(afterId) {
    closeStream();
    source = new EventSource(API + "/dinners/" + dinnerId + "/events?after=" + afterId, { withCredentials: true });
    source.onerror = function () {
      if (ready) setStatus("Reconnecting to the kitchen…");
    };
    listen("chat.token", function (data) {
      if (!liveBubble) liveBubble = bubble(managerThread, "Chef Santa", "");
      liveBubble.querySelector("span").textContent += data.text;
      managerThread.scrollTop = managerThread.scrollHeight;
    });
    listen("chat.message", addChat);
    listen("hq.message", function (message) {
      crewPinned = nearBottom(crewThread);
      addHq(message);
    });
    listen("menu.updated", function (menu) {
      if (dinnerState) dinnerState.menu = menu;
      if (!dinnerId) {
        renderMenu(menu);
        return;
      }
      request("/dinners/" + dinnerId).then(function (state) {
        if (!dinnerState || dinnerState.id !== state.id) return;
        dinnerState.recipes = state.recipes;
        dinnerState.guest_tracker = state.guest_tracker;
        dinnerState.guests = state.guests;
        dinnerState.menu = state.menu;
        renderMenu(state.menu);
      }).catch(function () {
        renderMenu(menu);
      });
    });
    listen("cart.updated", function (cart) {
      if (dinnerState) dinnerState.cart = cart;
      renderCart(cart);
      if (dinnerState && dinnerState.menu) renderMenu(dinnerState.menu);
    });
    listen("guests.updated", function (data) {
      window.__sleighGuests = data.guests || [];
      if (dinnerState) {
        dinnerState.guests = data.guests || [];
        if (data.guest_tracker) dinnerState.guest_tracker = data.guest_tracker;
      }
      renderGuests(data.guests || []);
      renderGuestTracker(dinnerState);
      if (dinnerState && dinnerState.menu) renderMenu(dinnerState.menu);
    });
    listen("status.updated", function (data) {
      setStatus(data.text);
      reloadDinner();
    });
    listen("error", function (data) {
      console.warn("dinner run error", data && data.error);
      reloadDinner();
    });
    listen("error.updated", function () {
      reloadDinner();
    });
    listen("error.cleared", function () {
      clearSessionProblem();
      reloadDinner();
    });
    listen("run.state", function (data) {
      var shoppingError = dinnerState && dinnerState.current_error && dinnerState.current_error.scope === "shopping";
      setWorking(Boolean(data.running) && !shoppingError);
    });
    listen("done", function () {
      liveBubble = null;
      retryingShopping = false;
      setWorking(false);
      reloadDinner();
    });
  }

  function createDinner(mode) {
    return request("/dinners", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: mode || "live" }),
    });
  }

  function openDinner(state) {
    dinnerId = state.id;
    recoverButton.dataset.action = "";
    writeStored(state.mode === "demo" ? "demo" : "live", dinnerId);
    applyState(state);
    connect(state.last_event_id);
    setReady(true);
    applyCurrentError(state);
    if (!state.running) retryingShopping = false;
    stripNewParam();
  }

  function stripNewParam() {
    if (!pendingNew) return;
    pendingNew = false;
    var url = new URL(window.location.href);
    url.searchParams.delete("new");
    window.history.replaceState({}, "", url.pathname + url.search + url.hash);
  }

  function loadDinner(id) {
    return request("/dinners/" + id);
  }

  function dinnerStartProblem(error, mode) {
    var status = error && error.status;
    var detail = String((error && error.message) || "");
    var saved = Boolean(managerInput.value.trim() || savedDraft);
    var suffix = saved ? " Your message has been saved." : "";
    if (status === 429 && /network/i.test(detail)) {
      return {
        status: "Live dinner limit reached",
        banner: "This network has reached today's live dinner limit. Demonstration mode is still available. Try Live again tomorrow." + suffix,
        recover: mode === "live" ? "Use demonstration mode" : "Start a new dinner",
        fallbackDemo: mode === "live",
      };
    }
    if (status === 429 && /host/i.test(detail)) {
      return {
        status: "Live dinner limit reached",
        banner: "This browser has reached today's live dinner limit. Demonstration mode is still available. Try Live again tomorrow." + suffix,
        recover: mode === "live" ? "Use demonstration mode" : "Start a new dinner",
        fallbackDemo: mode === "live",
      };
    }
    if (status === 429) {
      return {
        status: "Live dinner limit reached",
        banner: (detail || "Today's live dinner limit has been reached.") + " Demonstration mode is still available." + suffix,
        recover: mode === "live" ? "Use demonstration mode" : "Start a new dinner",
        fallbackDemo: mode === "live",
      };
    }
    if (status === 403) {
      return {
        status: "Request blocked",
        banner: "This request was blocked. Reload the page and try again." + suffix,
        recover: "Reload the page",
        reload: true,
      };
    }
    if (status === 503) {
      return {
        status: "Live planning unavailable",
        banner: (detail || "Live planning is turned off. Demonstration mode is still available.") + suffix,
        recover: "Use demonstration mode",
        fallbackDemo: true,
      };
    }
    if (status === 502 || status === 500 || (status && status >= 500)) {
      return {
        status: "Kitchen error",
        banner: "The kitchen had a server error. Try again in a moment." + suffix,
        recover: "Try again",
      };
    }
    if (!status) {
      return {
        status: "Kitchen unreachable",
        banner: "The kitchen could not be reached. Check your connection and try again." + suffix,
        recover: "Try again",
      };
    }
    return {
      status: "Dinner unavailable",
      banner: (detail && detail !== "HTTP " + status ? detail : "This dinner session couldn't be loaded.") + suffix,
      recover: "Start a new dinner",
    };
  }

  function start(options) {
    options = options || {};
    var seq = ++bootSeq;
    var mode = options.mode || window.localStorage.getItem(MODE_KEY) || publicConfig.default_mode || "live";
    requestedMode = mode;
    var fresh = Boolean(options.fresh);
    setReady(false);
    setStatus(mode === "demo" ? "Opening the demonstration…" : "Setting the table…");
    closeStream();

    var saved = !fresh ? readStored(mode) : null;
    var load = saved
      ? loadDinner(saved).catch(function (error) {
          if (error.status === 404) {
            clearStored(mode);
            return createDinner(mode);
          }
          throw error;
        })
      : createDinner(mode);

    return load
      .then(function (state) {
        if (seq !== bootSeq) return null;
        if (state.mode && state.mode !== mode && !fresh && options.mode) {
          return createDinner(mode).then(function (created) {
            if (mode === "live" && created && created.mode === "demo") {
              var blocked = new Error("Live planning is turned off. Demonstration mode is still available.");
              blocked.status = 503;
              throw blocked;
            }
            return created;
          });
        }
        return state;
      })
      .then(function (state) {
        if (!state || seq !== bootSeq) return null;
        openDinner(state);
        if (state.mode === "demo" && state.menu.is_empty && options.autostartDemo) {
          return request("/dinners/" + dinnerId + "/messages", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content: "Start the demo" }),
          });
        }
        return state;
      })
      .catch(function (error) {
        if (seq !== bootSeq) return;
        setReady(false);
        var problem = dinnerStartProblem(error, mode);
        setStatus(problem.status);
        recoverButton.textContent = problem.recover;
        recoverButton.dataset.action = problem.reload
          ? "reload"
          : problem.fallbackDemo
            ? "demo"
            : problem.recover === "Start a new dinner"
              ? "new"
              : "retry";
        showSessionProblem(problem.banner, Boolean(managerInput.value.trim() || savedDraft), "session");
        console.warn("dinner init failed", error && error.status, error && error.message);
      });
  }

  function userHasEnteredData() {
    if (!dinnerState) return false;
    var typed = (dinnerState.chat || []).some(function (message) {
      return message.role === "user";
    });
    return typed || Boolean(managerInput.value.trim());
  }

  function askConfirm(title, copy, acceptLabel) {
    document.getElementById("confirm-title").textContent = title;
    document.getElementById("confirm-copy").textContent = copy;
    document.getElementById("confirm-accept").textContent = acceptLabel;
    confirmDialog.returnValue = "cancel";
    confirmDialog.showModal();
    return new Promise(function (resolve) {
      confirmDialog.addEventListener("close", function onClose() {
        confirmDialog.removeEventListener("close", onClose);
        resolve(confirmDialog.returnValue === "confirm");
      });
    });
  }

  function restoreDraft(text) {
    if (!managerInput.value.trim()) {
      managerInput.value = text;
      resizeComposer();
    }
    savedDraft = text;
  }

  function sendMessage(text) {
    if (!text || sending) return;
    if (!ready || !dinnerId) {
      restoreDraft(text);
      showSessionProblem("Your dinner session couldn't be loaded. Your message has been saved.", true, "session");
      return;
    }
    sending = true;
    setReady(true);
    clearSessionProblem();
    request("/dinners/" + dinnerId + "/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: text }),
    })
      .then(function () {
        if (managerInput.value.trim() === text) managerInput.value = "";
        savedDraft = "";
        resizeComposer();
        sending = false;
        setReady(true);
        managerInput.focus();
      })
      .catch(function (error) {
        sending = false;
        restoreDraft(text);
        setReady(Boolean(dinnerId) && error.status !== 404);
        if (error.status === 404) {
          ready = false;
          setReady(false);
          showSessionProblem("Your dinner session couldn't be loaded. Your message has been saved.", true, "session");
        } else {
          showSessionProblem("That message didn't go through. Your message has been saved.", true, "session");
        }
        console.warn("message send failed", error && error.status, error && error.message);
        managerInput.focus();
      });
  }

  managerInput.addEventListener("input", resizeComposer);
  managerInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      managerForm.requestSubmit();
    }
  });

  managerForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = managerInput.value.trim();
    if (!text || sending) return;
    sendMessage(text);
  });

  document.getElementById("retry-button").addEventListener("click", function () {
    var text = managerInput.value.trim() || savedDraft;
    if (!text) return;
    if (!ready || !dinnerId) {
      start({ mode: dinnerMode }).then(function () {
        if (ready) sendMessage(text);
      });
      return;
    }
    sendMessage(text);
  });

  recoverButton.addEventListener("click", function () {
    if (recoverButton.dataset.action === "reload") {
      window.location.reload();
      return;
    }
    if (recoverButton.dataset.action === "demo") {
      start({ mode: "demo", autostartDemo: true });
      return;
    }
    if (bannerMode === "reload" && dinnerId) {
      start({ mode: requestedMode || dinnerMode || "live" });
      return;
    }
    var draft = managerInput.value;
    start({
      mode: requestedMode || dinnerMode || "live",
      fresh: recoverButton.dataset.action !== "retry",
    }).then(function () {
      if (draft && !managerInput.value) {
        managerInput.value = draft;
        resizeComposer();
      }
    });
  });

  retryShoppingButton.addEventListener("click", function () {
    retryShopping();
  });

  document.getElementById("demo-button").addEventListener("click", function () {
    if (dinnerMode === "demo" && ready) return;
    start({ mode: "demo", autostartDemo: true });
  });
  document.getElementById("live-button").addEventListener("click", function () {
    if (dinnerMode === "live" && ready) return;
    start({ mode: "live" });
  });

  document.getElementById("new-button").addEventListener("click", function () {
    closeMenu();
    var proceed = userHasEnteredData()
      ? askConfirm(
          "Start a new dinner?",
          "The current dinner stays saved for this browser, and a fresh dinner will open. Nothing is deleted.",
          "Start new dinner"
        )
      : Promise.resolve(true);
    proceed.then(function (ok) {
      if (!ok) return;
      start({ mode: dinnerMode || "live", fresh: true });
    });
  });

  document.getElementById("delete-button").addEventListener("click", function () {
    closeMenu();
    if (!dinnerId) return;
    askConfirm(
      "Delete this dinner?",
      "This removes the guest list, chat, menu, and cart for the current dinner. This cannot be undone.",
      "Delete dinner"
    ).then(function (ok) {
      if (!ok || !dinnerId) return;
      request("/dinners/" + dinnerId, { method: "DELETE" })
        .then(function () {
          clearStored(dinnerMode);
          dinnerId = null;
          start({ mode: dinnerMode || "live", fresh: true });
        })
        .catch(function (error) {
          showSessionProblem("The dinner couldn't be deleted. Your session is unchanged.", false, "session");
          console.warn("delete failed", error && error.message);
        });
    });
  });

  function closeMenu() {
    overflowMenu.hidden = true;
    menuButton.setAttribute("aria-expanded", "false");
  }

  menuButton.addEventListener("click", function (event) {
    event.stopPropagation();
    var open = overflowMenu.hidden;
    overflowMenu.hidden = !open;
    menuButton.setAttribute("aria-expanded", open ? "true" : "false");
  });
  document.addEventListener("click", function (event) {
    if (!overflowMenu.hidden && !event.target.closest(".overflow")) closeMenu();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      closeMenu();
      closeRecipe();
      closeCart();
      if (copyFallbackDialog && copyFallbackDialog.open) copyFallbackDialog.close();
      if (inviteDialog && inviteDialog.open) closeInviteModal(true);
      if (guestDialog && guestDialog.open) closeGuestModal();
    }
  });

  document.getElementById("courses").addEventListener("click", function (event) {
    var slot = event.target.closest(".course-slot.live");
    if (!slot) return;
    openRecipe(slot.getAttribute("data-course"));
  });
  document.getElementById("courses").addEventListener("keydown", function (event) {
    if (event.key !== "Enter" && event.key !== " ") return;
    var slot = event.target.closest(".course-slot.live");
    if (!slot) return;
    event.preventDefault();
    openRecipe(slot.getAttribute("data-course"));
  });
  document.getElementById("recipe-close").addEventListener("click", closeRecipe);
  var saveMenuButton = document.getElementById("save-menu");
  if (saveMenuButton) saveMenuButton.addEventListener("click", saveMenuPdf);
  var recipeCopyButton = document.getElementById("recipe-copy");
  if (recipeCopyButton) recipeCopyButton.addEventListener("click", copyCurrentRecipe);
  var copyFallbackClose = document.getElementById("copy-fallback-close");
  if (copyFallbackClose) copyFallbackClose.addEventListener("click", function () {
    if (copyFallbackDialog && copyFallbackDialog.open) copyFallbackDialog.close();
  });
  document.getElementById("cart-close").addEventListener("click", closeCart);
  if (cartExpand) cartExpand.addEventListener("click", openCart);

  function verificationStatus(text) {
    var status = document.getElementById("invite-verify-status");
    if (status) status.textContent = text || "";
  }

  var turnstileWidgetId = null;
  var turnstileReadyToken = "";

  function turnstileToken() {
    if (turnstileReadyToken) return turnstileReadyToken;
    if (window.turnstile && turnstileWidgetId !== null) {
      try {
        var widgetToken = window.turnstile.getResponse(turnstileWidgetId);
        if (widgetToken) return widgetToken;
      } catch (error) {}
    }
    var input = document.querySelector("#turnstile-box [name='cf-turnstile-response']");
    return input ? input.value : "";
  }

  function resetTurnstile() {
    turnstileReadyToken = "";
    if (window.turnstile && turnstileWidgetId !== null) {
      try { window.turnstile.reset(turnstileWidgetId); } catch (error) {}
    }
  }

  function renderTurnstile() {
    var box = document.getElementById("turnstile-box");
    if (!box || !window.turnstile || turnstileWidgetId !== null) return;
    turnstileWidgetId = window.turnstile.render(box, {
      sitekey: publicConfig.turnstile_site_key,
      callback: function (token) {
        turnstileReadyToken = token || "";
      },
      "expired-callback": function () {
        turnstileReadyToken = "";
      },
      "error-callback": function () {
        turnstileReadyToken = "";
      },
    });
  }

  function ensureTurnstile() {
    var box = document.getElementById("turnstile-box");
    if (!box || !publicConfig.turnstile_site_key) return;
    box.hidden = false;
    if (box.dataset.ready) return;
    box.dataset.ready = "1";
    if (window.turnstile) {
      renderTurnstile();
      return;
    }
    var script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    script.onload = renderTurnstile;
    document.head.appendChild(script);
  }

  function waitForTurnstile(timeoutMs) {
    if (!publicConfig.turnstile_site_key) return Promise.resolve("");
    ensureTurnstile();
    var existing = turnstileToken();
    if (existing) return Promise.resolve(existing);
    if (window.turnstile && turnstileWidgetId !== null && window.turnstile.isExpired && window.turnstile.isExpired(turnstileWidgetId)) {
      resetTurnstile();
    }
    var started = Date.now();
    return new Promise(function (resolve, reject) {
      (function poll() {
        var token = turnstileToken();
        if (token) return resolve(token);
        if (Date.now() - started > (timeoutMs || 20000)) {
          return reject(new Error("The anti-abuse check did not finish. Try again."));
        }
        setTimeout(poll, 150);
      })();
    });
  }

  document.getElementById("invite-verify-send").addEventListener("click", function () {
    if (!dinnerId) return;
    var email = (document.getElementById("invite-host-email").value || "").trim();
    waitForTurnstile().then(function (token) {
      return request("/dinners/" + dinnerId + "/verify/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email, turnstile_token: token }),
      }).then(function (result) {
        resetTurnstile();
        return result;
      }, function (error) {
        resetTurnstile();
        throw error;
      });
    }).then(function () {
      verificationStatus("Check your email for a 6-digit code.");
    }).catch(function (error) {
      verificationStatus((error && error.message) || "The verification email could not be sent.");
    });
  });
  document.getElementById("invite-verify-confirm").addEventListener("click", function () {
    if (!dinnerId) return;
    var code = (document.getElementById("invite-host-code").value || "").trim();
    request("/dinners/" + dinnerId + "/verify/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: code }),
    }).then(function (state) {
      verificationStatus("Email verified. You can confirm the invitations.");
      applyState(state);
    }).catch(function (error) {
      verificationStatus((error && error.message) || "That verification code could not be confirmed.");
    });
  });
  document.getElementById("invite-verify-switch").addEventListener("click", function () {
    if (!dinnerId) return;
    request("/dinners/" + dinnerId + "/verify/forget", { method: "POST" }).then(function (state) {
      var emailField = document.getElementById("invite-host-email");
      var codeField = document.getElementById("invite-host-code");
      if (emailField) emailField.value = "";
      if (codeField) codeField.value = "";
      verificationStatus("Enter the host email you want to verify.");
      applyState(state);
    }).catch(function (error) {
      verificationStatus((error && error.message) || "The verified email could not be changed.");
    });
  });
  document.getElementById("proceed-button").addEventListener("click", function () {
    if (!dinnerId) return;
    request("/dinners/" + dinnerId + "/proceed", { method: "POST" }).then(function () {
      reloadDinner();
    }).catch(function () {});
  });

  document.getElementById("invite-close").addEventListener("click", function () {
    closeInviteModal(true);
  });
  document.getElementById("invite-review").addEventListener("click", function () {
    window.sessionStorage.removeItem(inviteDismissKey());
    inviteOpenedFor = inviteRevisionKey(dinnerState);
    openInviteModal();
    var pending = document.getElementById("invite-pending");
    if (pending) pending.hidden = true;
  });
  document.getElementById("guest-status-toggle").addEventListener("click", function () {
    openGuestModal();
  });
  document.getElementById("guest-close").addEventListener("click", function () {
    closeGuestModal();
  });
  if (guestDialog) {
    guestDialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      closeGuestModal();
    });
    guestDialog.addEventListener("click", function (event) {
      if (event.target === guestDialog) closeGuestModal();
    });
  }
  if (inviteDialog) {
    inviteDialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      closeInviteModal(true);
    });
  }
  document.getElementById("invite-send").addEventListener("click", function () {
    if (!dinnerId || inviteSending) return;
    var errorBox = document.getElementById("invite-send-error");
    var hostField = document.getElementById("invite-host-name");
    var hostName = hostField && hostField.value.trim();
    inviteSending = true;
    document.getElementById("invite-send").disabled = true;
    if (errorBox) errorBox.hidden = true;
    var readySend = hostName
      ? request("/dinners/" + dinnerId + "/host", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ host_name: hostName }),
        })
      : Promise.resolve();
    readySend.then(function () {
      return request("/dinners/" + dinnerId + "/confirm?wait=true", { method: "POST" });
    }).then(function () {
      return request("/dinners/" + dinnerId);
    }).then(function (state) {
      inviteSending = false;
      applyState(state);
      if (state.confirmation) {
        if (errorBox) {
          errorBox.hidden = false;
          errorBox.textContent = "The invitations were not submitted. Review the details and try again.";
        }
        document.getElementById("invite-send").disabled = false;
        openInviteModal();
      }
    }).catch(function (error) {
      inviteSending = false;
      document.getElementById("invite-send").disabled = false;
      if (errorBox) {
        errorBox.hidden = false;
        errorBox.textContent = (error && error.message) || "The invitations could not be submitted. Try again.";
      }
      openInviteModal();
    });
  });
  document.getElementById("invite-edit").addEventListener("click", function () {
    var panel = document.getElementById("invite-edit-panel");
    if (panel) panel.hidden = false;
  });
  document.getElementById("invite-edit-cancel").addEventListener("click", function () {
    var panel = document.getElementById("invite-edit-panel");
    var guestsBox = document.getElementById("invite-edit-guests");
    if (panel) panel.hidden = true;
    if (guestsBox) guestsBox.dataset.dirty = "";
    ["invite-edit-date", "invite-edit-time", "invite-edit-cuisine", "invite-edit-budget"].forEach(function (id) {
      var field = document.getElementById(id);
      if (field) field.dataset.dirty = "";
    });
    if (dinnerState && dinnerState.confirmation) fillInviteEdit(dinnerState.confirmation);
  });
  ["invite-edit-date", "invite-edit-time", "invite-edit-cuisine", "invite-edit-budget"].forEach(function (id) {
    var field = document.getElementById(id);
    if (!field) return;
    field.addEventListener("input", function () { field.dataset.dirty = "1"; });
  });
  document.getElementById("invite-edit-guests").addEventListener("input", function () {
    document.getElementById("invite-edit-guests").dataset.dirty = "1";
  });
  document.getElementById("invite-edit-save").addEventListener("click", function () {
    if (!dinnerId) return;
    var errorBox = document.getElementById("invite-edit-error");
    var guests = [];
    document.querySelectorAll("#invite-edit-guests .invite-edit-guest").forEach(function (row) {
      var name = row.querySelector("[data-guest-name]");
      var email = row.querySelector("[data-guest-email]");
      guests.push({ name: name ? name.value.trim() : "", email: email ? email.value.trim() : "" });
    });
    var budgetField = document.getElementById("invite-edit-budget");
    request("/dinners/" + dinnerId + "/invitation-draft", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        host_name: (document.getElementById("invite-host-name").value || "").trim() || null,
        event_date: (document.getElementById("invite-edit-date").value || "").trim() || null,
        serve_time: (document.getElementById("invite-edit-time").value || "").trim() || null,
        cuisine: (document.getElementById("invite-edit-cuisine").value || "").trim() || null,
        budget: budgetField && budgetField.value ? Number(budgetField.value) : null,
        guests: guests,
      }),
    }).then(function (state) {
      if (errorBox) errorBox.hidden = true;
      var panel = document.getElementById("invite-edit-panel");
      if (panel) panel.hidden = true;
      var guestsBox = document.getElementById("invite-edit-guests");
      if (guestsBox) guestsBox.dataset.dirty = "";
      window.sessionStorage.removeItem(inviteDismissKey());
      applyState(state);
    }).catch(function (error) {
      if (errorBox) {
        errorBox.hidden = false;
        errorBox.textContent = (error && error.message) || "Those invitation details could not be saved.";
      }
    });
  });
  document.getElementById("cart-refresh-prices").addEventListener("click", function () {
    retryShopping();
  });

  document.getElementById("mobile-tabs").addEventListener("click", function (event) {
    var button = event.target.closest("button");
    if (!button) return;
    document.querySelectorAll("#mobile-tabs button").forEach(function (item) {
      item.classList.toggle("active", item === button);
    });
    document.body.setAttribute("data-pane", button.getAttribute("data-pane"));
  });
  crewThread.addEventListener("scroll", function () {
    crewPinned = nearBottom(crewThread);
  });
  document.body.setAttribute("data-pane", "chat");
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", syncInviteViewport);
    window.visualViewport.addEventListener("scroll", syncInviteViewport);
    window.visualViewport.addEventListener("resize", syncGuestViewport);
    window.visualViewport.addEventListener("scroll", syncGuestViewport);
  }

  setReady(false);
  resizeComposer();
  request("/config").then(function (config) {
    publicConfig = config || publicConfig;
    var savedMode = window.localStorage.getItem(MODE_KEY);
    var bootMode = savedMode || publicConfig.default_mode || "live";
    if (bootMode === "demo") {
      document.getElementById("demo-button").classList.add("active");
      document.getElementById("live-button").classList.remove("active");
    }
    start({ mode: bootMode, fresh: pendingNew });
  }).catch(function () {
    start({ mode: "live", fresh: pendingNew });
  });
})();
