"""Personalized menu and recipe PDF export. Uses stored dinner data only."""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from xml.sax.saxutils import escape

from reportlab.lib.colors import Color
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from . import dinners
from .recipes import COURSES, ingredient_name, natural_ingredient_line

FONT_DIR = Path(__file__).resolve().parent / "fonts"
PAGE_W, PAGE_H = letter
SITE_URL = "https://sleigh-the-menu-production.up.railway.app"
SITE_LABEL = "sleigh-the-menu-production.up.railway.app"

CREAM = Color(1.0, 0.973, 0.945)
IVORY = Color(1.0, 0.980, 0.957)
INK = Color(0.165, 0.078, 0.094)
MUTED = Color(0.478, 0.325, 0.298)
CRANBERRY = Color(0.616, 0.141, 0.204)
EVERGREEN = Color(0.078, 0.420, 0.271)
GOLD = Color(0.769, 0.612, 0.275)
GOLD_DEEP = Color(0.553, 0.353, 0.133)
RULE = Color(0.820, 0.690, 0.520)

COURSE_LABELS = {
    "starter": "Starter",
    "main": "Main",
    "side": "Side",
    "dessert": "Dessert",
}
COURSE_COPY = {
    "starter": "Starter",
    "main": "Main Course",
    "side": "Side",
    "dessert": "Dessert",
}

EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)
FRACTION_FALLBACK = {
    "⅓": "1/3",
    "⅔": "2/3",
    "⅕": "1/5",
    "⅖": "2/5",
    "⅗": "3/5",
    "⅘": "4/5",
    "⅙": "1/6",
    "⅚": "5/6",
    "⅛": "1/8",
    "⅜": "3/8",
    "⅝": "5/8",
    "⅞": "7/8",
}

_FONTS_READY = False
_FONT_CMAPS: dict[str, set[int]] = {}


def register_fonts() -> None:
    global _FONTS_READY
    if _FONTS_READY:
        return
    faces = {
        "Cormorant": "CormorantGaramond-Regular.ttf",
        "Cormorant-Medium": "CormorantGaramond-Medium.ttf",
        "Cormorant-Semibold": "CormorantGaramond-SemiBold.ttf",
        "Cormorant-Italic": "CormorantGaramond-Italic.ttf",
        "Outfit": "Outfit-Regular.ttf",
        "Outfit-Medium": "Outfit-Medium.ttf",
        "Outfit-Semibold": "Outfit-SemiBold.ttf",
    }
    for name, filename in faces.items():
        path = FONT_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"Cookbook font missing: {filename}")
        font = TTFont(name, str(path))
        pdfmetrics.registerFont(font)
        _FONT_CMAPS[name] = set(font.face.charToGlyph)
    pdfmetrics.registerFontFamily(
        "Cormorant",
        normal="Cormorant",
        bold="Cormorant-Semibold",
        italic="Cormorant-Italic",
        boldItalic="Cormorant-Semibold",
    )
    _FONTS_READY = True


def _glyph_safe(text: str, font_name: str) -> str:
    register_fonts()
    cmap = _FONT_CMAPS.get(font_name) or set()
    out = []
    for char in text:
        code = ord(char)
        if code < 32 and char not in "\n\t":
            continue
        if code in cmap or char in "\n\t ":
            out.append(char)
            continue
        out.append(FRACTION_FALLBACK.get(char, char if code < 128 else ""))
    return "".join(out)


def _private_tokens(did: str) -> list[str]:
    tokens: set[str] = {did}
    details = dinners.dinner_details(did)
    host = str(details.get("host_name") or "").strip()
    if host:
        tokens.add(host)
    for guest in dinners.guest_list(did):
        name = str(guest.get("name") or "").strip()
        email = str(guest.get("email") or "").strip()
        if name:
            tokens.add(name)
        if email:
            tokens.add(email)
            local = email.split("@", 1)[0]
            if local:
                tokens.add(local)
        reply = guest.get("reply") or {}
        if isinstance(reply, dict):
            for key in ("email", "name"):
                value = str(reply.get(key) or "").strip()
                if value:
                    tokens.add(value)
    return sorted((token for token in tokens if len(token) >= 3), key=len, reverse=True)


def sanitize_text(value: str | None, tokens: list[str] | None = None) -> str:
    text = str(value or "")
    text = EMAIL_RE.sub("", text)
    for token in tokens or []:
        text = re.sub(rf"\b{re.escape(token)}\b", "a guest", text, flags=re.I)
        text = re.sub(rf"{re.escape(token)}'s\b", "a guest's", text, flags=re.I)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return text.strip(" \t,;:-")


def safe_http_url(url: str | None) -> str | None:
    raw = str(url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None
    return raw


def source_label(recipe: dict) -> str | None:
    url = safe_http_url(recipe.get("source_url"))
    if not url:
        return None
    name = str(recipe.get("source_name") or "").strip()
    if name:
        return name
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or "Original recipe"


def recipe_complete(recipe: dict | None) -> bool:
    if not recipe:
        return False
    ingredients = recipe.get("ingredients") or []
    steps = [str(step).strip() for step in (recipe.get("steps") or []) if str(step).strip()]
    return bool(ingredients and steps and str(recipe.get("dish") or "").strip())


def recipes_ready(did: str) -> bool:
    menu = dinners.menu(did)
    if menu.get("is_empty") or not all(course.get("dish") for course in menu.get("courses") or []):
        return False
    recipes = dinners.list_recipes_readonly(did)
    return all(recipe_complete(recipes.get(course)) for course in COURSES)


def _minutes_phrase(value) -> str | None:
    if value is None or value == "":
        return None
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    if minutes <= 0:
        return None
    if minutes >= 60:
        hours, mins = divmod(minutes, 60)
        label = f"{hours} hour" + ("s" if hours != 1 else "")
        if mins:
            label += f" {mins} minute" + ("s" if mins != 1 else "")
        return label
    return f"{minutes} minute" + ("s" if minutes != 1 else "")


def _iso_date(value: str | None) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%m/%d/%Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})", text)
    if match:
        return match.group(0)
    return None


def _slug(value: str | None, fallback: str = "") -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    return text[:48] or fallback


def export_filename(payload: dict) -> str:
    parts = ["Sleigh-the-Menu"]
    cuisine = _slug(payload.get("cuisine"))
    title = _slug(payload.get("title"), "Christmas-Dinner")
    if cuisine:
        parts.append(cuisine)
    parts.append(title)
    date = _iso_date(payload.get("event_date"))
    if date:
        parts.append(date)
    return "-".join(parts) + ".pdf"


def _ingredient_line(item: dict, tokens: list[str]) -> str:
    line = str(item.get("line") or "").strip()
    if not line:
        line = natural_ingredient_line(
            item.get("quantity"),
            ingredient_name(item),
            None,
            item.get("unit"),
            item.get("notes"),
        )
    return sanitize_text(line, tokens)


_AMOUNT = (
    r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+[½¼¾⅓⅔⅛⅜⅝⅞]|[½¼¾⅓⅔⅛⅜⅝⅞]|\d+(?:\.\d+)?)"
)
_UNIT = (
    r"(?:fl\.?\s*oz|fluid ounces?|tablespoons?|teaspoons?|tbsp|tsp|cups?|"
    r"pounds?|ounces?|lbs?|oz|grams?|kilograms?|kg|milliliters?|ml|liters?|"
    r"cloves?|stalks?|heads?|bunche?s?|cans?|packages?|pkgs?|bags?|boxes?|"
    r"jars?|bottles?|slices?|sprigs?|leaves?|leaf|loaves?|loaf|pinche?s?|"
    r"dashe?s?|pints?|quarts?|gallons?|inches?|inch|pieces?|cartons?|"
    r"envelopes?|packets?|bulbs?|whole|small|large|medium)"
)
_CONTAINER = r"(?:bags?|cans?|bottles?|boxes?|jars?|packages?|bunche?s?)"
_INGREDIENT_SPLIT = re.compile(
    rf"^((?:{_AMOUNT}(?:\s*(?:-|to|–)\s*{_AMOUNT})?)(?:\s+{_UNIT})?(?:\s+{_CONTAINER})?)\s+(.+)$",
    re.I,
)


def _split_ingredient(line: str) -> tuple[str, str]:
    text = line.strip()
    lowered = text.lower()
    if lowered.endswith("to taste"):
        name = re.sub(r",?\s*to taste$", "", text, flags=re.I).strip(" ,")
        return "to taste", name or text
    if lowered.startswith("pinch of "):
        return "pinch", text[9:].strip()
    match = _INGREDIENT_SPLIT.match(text)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return "", text


def build_export_payload(did: str) -> dict:
    if not recipes_ready(did):
        raise ValueError("The menu and recipes are not ready to save yet.")
    tokens = _private_tokens(did)
    menu = dinners.menu(did)
    details = dinners.dinner_details(did)
    recipes = dinners.list_recipes_readonly(did)
    servings = details.get("diner_count") or next(
        (recipes[course].get("servings") for course in COURSES if recipes.get(course) and recipes[course].get("servings")),
        None,
    )
    courses = []
    for course in menu.get("courses") or []:
        key = course.get("course")
        recipe = recipes.get(key) or {}
        dish = sanitize_text(recipe.get("dish") or course.get("dish"), tokens)
        courses.append(
            {
                "course": key,
                "label": COURSE_LABELS.get(key, str(key or "").title()),
                "dish": dish,
                "time_label": sanitize_text(recipe.get("time_label") or course.get("time_label") or "", tokens),
            }
        )
    cleaned_recipes = {}
    for key in COURSES:
        recipe = recipes[key]
        notes = [sanitize_text(note, tokens) for note in (recipe.get("dietary_notes") or []) if sanitize_text(note, tokens)]
        cleaned_recipes[key] = {
            "course": key,
            "label": COURSE_COPY.get(key, COURSE_LABELS.get(key, key.title())),
            "dish": sanitize_text(recipe.get("dish"), tokens),
            "description": sanitize_text(recipe.get("description"), tokens),
            "servings": recipe.get("servings") or servings,
            "prep_minutes": recipe.get("prep_minutes"),
            "cook_minutes": recipe.get("cook_minutes"),
            "rest_minutes": recipe.get("rest_minutes"),
            "chill_minutes": recipe.get("chill_minutes"),
            "total_minutes": recipe.get("total_minutes"),
            "time_label": sanitize_text(recipe.get("time_label"), tokens),
            "ingredients": [_ingredient_line(item, tokens) for item in recipe.get("ingredients") or []],
            "steps": [sanitize_text(step, tokens) for step in recipe.get("steps") or [] if sanitize_text(step, tokens)],
            "dietary_notes": notes,
            "source_url": safe_http_url(recipe.get("source_url")),
            "source_name": source_label(recipe),
        }
    title = sanitize_text(menu.get("title") or "Christmas Dinner", tokens) or "Christmas Dinner"
    if re.search(r"christmas dinner", title, re.I):
        title = "Christmas Dinner"
    return {
        "title": title,
        "event_date": sanitize_text(details.get("event_date"), tokens),
        "serve_time": sanitize_text(menu.get("serve_time"), tokens),
        "cuisine": sanitize_text(details.get("cuisine"), tokens),
        "servings": servings,
        "courses": courses,
        "recipes": cleaned_recipes,
    }


def copy_recipe_text(recipe: dict, tokens: list[str] | None = None) -> str:
    tokens = tokens or []
    dish = sanitize_text(recipe.get("dish") or "Recipe", tokens)
    course = COURSE_COPY.get(str(recipe.get("course") or "").lower(), str(recipe.get("course") or "").title())
    lines = [dish, course, ""]
    if recipe.get("servings"):
        lines.append(f"Serves: {recipe['servings']}")
    prep = _minutes_phrase(recipe.get("prep_minutes"))
    cook = _minutes_phrase(recipe.get("cook_minutes"))
    rest = _minutes_phrase(recipe.get("rest_minutes"))
    chill = _minutes_phrase(recipe.get("chill_minutes"))
    total = _minutes_phrase(recipe.get("total_minutes"))
    if prep:
        lines.append(f"Preparation time: {prep}")
    if cook:
        lines.append(f"Cooking time: {cook}")
    if rest:
        lines.append(f"Resting time: {rest}")
    if chill:
        lines.append(f"Chilling time: {chill}")
    if total:
        lines.append(f"Total time: {total}")
    description = sanitize_text(recipe.get("description"), tokens)
    if description:
        lines.extend(["", description])
    lines.extend(["", "INGREDIENTS", ""])
    for item in recipe.get("ingredients") or []:
        line = item if isinstance(item, str) else _ingredient_line(item, tokens)
        if line:
            lines.append(f"• {line}")
    lines.extend(["", "INSTRUCTIONS", ""])
    steps = recipe.get("steps") or []
    for index, step in enumerate(steps, start=1):
        text = sanitize_text(step if isinstance(step, str) else "", tokens)
        if text:
            lines.append(f"{index}. {text}")
            lines.append("")
    notes = [sanitize_text(note, tokens) for note in (recipe.get("dietary_notes") or []) if sanitize_text(note, tokens)]
    if notes:
        lines.extend(["NOTES", ""])
        lines.extend(notes)
        lines.append("")
    url = safe_http_url(recipe.get("source_url"))
    if url:
        lines.extend(["SOURCE", "", url, ""])
    return "\n".join(lines).strip() + "\n"


def _xml(text: str, font_name: str = "Cormorant") -> str:
    return escape(_glyph_safe(text, font_name)).replace("\n", "<br/>")


def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    words = _glyph_safe(text, font).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        if pdfmetrics.stringWidth(trial, font, size) <= width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


class CookbookCanvas(pdfcanvas.Canvas):
    def __init__(self, *args, **kwargs):
        self._saved_page_states = []
        super().__init__(*args, **kwargs)

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        page_count = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_number(page_count)
            super().showPage()
        super().save()

    def _draw_page_number(self, page_count: int):
        page = self._pageNumber
        if page <= 1:
            return
        self.setFillColor(MUTED)
        self.setFont("Outfit", 8.5)
        label = f"{page}  ·  {page_count}"
        self.drawRightString(PAGE_W - 0.72 * inch, 0.42 * inch, label)


class StartRecipe(PageBreak):
    def __init__(self, title: str):
        super().__init__()
        self.starts_recipe = title


class RecipeTitle(Spacer):
    def __init__(self, anchor: str, title: str):
        super().__init__(1, 0)
        self.recipe_anchor = anchor
        self.recipe_title = title


class CookbookDoc(BaseDocTemplate):
    def __init__(self, payload: dict, buffer: io.BytesIO):
        self.payload = payload
        self.current_recipe = ""
        self.show_running_title = False
        super().__init__(
            buffer,
            pagesize=letter,
            title=f"{payload.get('title') or 'Christmas Dinner'} · Sleigh the Menu",
            author="Sleigh the Menu",
            creator="Sleigh the Menu",
            subject="Christmas dinner menu and recipes",
        )
        cover_frame = Frame(0.7 * inch, 0.7 * inch, PAGE_W - 1.4 * inch, PAGE_H - 1.4 * inch, id="cover", showBoundary=0)
        recipe_frame = Frame(
            0.78 * inch,
            0.68 * inch,
            PAGE_W - 1.56 * inch,
            PAGE_H - 1.58 * inch,
            id="recipe",
            showBoundary=0,
        )
        self.addPageTemplates(
            [
                PageTemplate(id="cover", frames=[cover_frame], onPage=self._draw_cover),
                PageTemplate(id="recipe", frames=[recipe_frame], onPage=self._draw_recipe_chrome),
            ]
        )

    def handle_flowable(self, flowables):
        flowable = flowables[0]
        if isinstance(flowable, StartRecipe):
            self.current_recipe = flowable.starts_recipe
            self.show_running_title = False
        super().handle_flowable(flowables)

    def afterFlowable(self, flowable):
        name = getattr(flowable, "recipe_anchor", None)
        if name:
            self.canv.bookmarkPage(name)
            self.canv.addOutlineEntry(getattr(flowable, "recipe_title", name), name, level=0, closed=False)
            self.current_recipe = getattr(flowable, "recipe_title", "") or self.current_recipe

    def _draw_cover(self, canv: pdfcanvas.Canvas, _doc):
        payload = self.payload
        canv.saveState()
        canv.setFillColor(CREAM)
        canv.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
        canv.setStrokeColor(CRANBERRY)
        canv.setLineWidth(1.35)
        canv.roundRect(0.42 * inch, 0.42 * inch, PAGE_W - 0.84 * inch, PAGE_H - 0.84 * inch, 8, fill=0, stroke=1)
        canv.setStrokeColor(GOLD)
        canv.setLineWidth(0.6)
        canv.roundRect(0.52 * inch, 0.52 * inch, PAGE_W - 1.04 * inch, PAGE_H - 1.04 * inch, 6, fill=0, stroke=1)
        canv.setStrokeColor(EVERGREEN)
        canv.setLineWidth(0.45)
        canv.roundRect(0.60 * inch, 0.60 * inch, PAGE_W - 1.20 * inch, PAGE_H - 1.20 * inch, 5, fill=0, stroke=1)
        for x, y in (
            (0.52 * inch, 0.52 * inch),
            (PAGE_W - 0.52 * inch, 0.52 * inch),
            (0.52 * inch, PAGE_H - 0.52 * inch),
            (PAGE_W - 0.52 * inch, PAGE_H - 0.52 * inch),
        ):
            canv.setFillColor(GOLD)
            canv.saveState()
            canv.translate(x, y)
            canv.rotate(45)
            canv.rect(-3.1, -3.1, 6.2, 6.2, fill=1, stroke=0)
            canv.restoreState()

        y = PAGE_H - 1.18 * inch
        canv.setFillColor(GOLD_DEEP)
        canv.setFont("Outfit-Semibold", 9)
        canv.drawCentredString(PAGE_W / 2, y, "SLEIGH THE MENU")
        y -= 38
        canv.setFillColor(INK)
        title = payload.get("title") or "Christmas Dinner"
        title_size = 34 if pdfmetrics.stringWidth(title, "Cormorant-Medium", 34) < 430 else 28
        canv.setFont("Cormorant-Medium", title_size)
        for line in _wrap(title, "Cormorant-Medium", title_size, 430):
            canv.drawCentredString(PAGE_W / 2, y, line)
            y -= title_size + 2
        y -= 6
        canv.setFillColor(MUTED)
        canv.setFont("Cormorant-Italic", 13)
        if payload.get("event_date"):
            canv.drawCentredString(PAGE_W / 2, y, _glyph_safe(payload["event_date"], "Cormorant-Italic"))
            y -= 18
        if payload.get("serve_time"):
            canv.drawCentredString(PAGE_W / 2, y, _glyph_safe(payload["serve_time"], "Cormorant-Italic"))
            y -= 20
        meta = []
        if payload.get("cuisine"):
            meta.append(payload["cuisine"])
        if payload.get("servings"):
            count = int(payload["servings"])
            meta.append(f"Serves {count}")
        if meta:
            canv.setFillColor(EVERGREEN)
            canv.setFont("Outfit-Medium", 10)
            canv.drawCentredString(PAGE_W / 2, y, _glyph_safe("  ·  ".join(meta), "Outfit-Medium"))
            y -= 22

        self._draw_rule(canv, y)
        y -= 28
        max_width = 400
        for course in payload.get("courses") or []:
            canv.setFillColor(CRANBERRY)
            canv.setFont("Outfit-Semibold", 8.5)
            canv.drawCentredString(PAGE_W / 2, y, course["label"].upper())
            y -= 20
            dish = course.get("dish") or ""
            dish_size = 20
            lines = _wrap(dish, "Cormorant-Medium", dish_size, max_width)
            canv.setFillColor(INK)
            canv.setFont("Cormorant-Medium", dish_size)
            block_top = y + 14
            for line in lines:
                canv.drawCentredString(PAGE_W / 2, y, line)
                y -= 22
            block_bottom = y + 8
            dest = course.get("course")
            if dest:
                canv.linkRect("", dest, (PAGE_W / 2 - max_width / 2, block_bottom, PAGE_W / 2 + max_width / 2, block_top), relative=0, thickness=0)
            if course.get("time_label"):
                canv.setFillColor(MUTED)
                canv.setFont("Cormorant-Italic", 11)
                canv.drawCentredString(PAGE_W / 2, y, _glyph_safe(course["time_label"], "Cormorant-Italic"))
                y -= 16
            y -= 12

        self._draw_rule(canv, 0.92 * inch)
        canv.setFillColor(GOLD_DEEP)
        canv.setFont("Outfit-Medium", 8.5)
        canv.drawCentredString(PAGE_W / 2, 0.70 * inch, "Sleigh the Menu")
        canv.setFillColor(EVERGREEN)
        canv.setFont("Outfit", 8)
        canv.drawCentredString(PAGE_W / 2, 0.56 * inch, SITE_LABEL)
        canv.linkURL(SITE_URL, (PAGE_W / 2 - 130, 0.50 * inch, PAGE_W / 2 + 130, 0.66 * inch), relative=0, thickness=0)
        canv.restoreState()

    def _draw_rule(self, canv: pdfcanvas.Canvas, y: float):
        mid = PAGE_W / 2
        canv.setStrokeColor(RULE)
        canv.setLineWidth(0.6)
        canv.line(mid - 118, y, mid - 12, y)
        canv.line(mid + 12, y, mid + 118, y)
        canv.setFillColor(CRANBERRY)
        canv.saveState()
        canv.translate(mid, y)
        canv.rotate(45)
        canv.rect(-2.6, -2.6, 5.2, 5.2, fill=1, stroke=0)
        canv.restoreState()

    def _draw_recipe_chrome(self, canv: pdfcanvas.Canvas, doc: CookbookDoc):
        canv.saveState()
        canv.setFillColor(IVORY)
        canv.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
        canv.setStrokeColor(Color(0.86, 0.78, 0.68))
        canv.setLineWidth(0.6)
        canv.line(0.72 * inch, PAGE_H - 0.52 * inch, PAGE_W - 0.72 * inch, PAGE_H - 0.52 * inch)
        canv.setFillColor(GOLD_DEEP)
        canv.setFont("Outfit-Medium", 8)
        canv.drawString(0.78 * inch, PAGE_H - 0.42 * inch, "SLEIGH THE MENU")
        if doc.show_running_title and doc.current_recipe:
            canv.setFillColor(MUTED)
            canv.setFont("Cormorant-Italic", 9)
            canv.drawRightString(PAGE_W - 0.78 * inch, PAGE_H - 0.42 * inch, _glyph_safe(doc.current_recipe, "Cormorant-Italic")[:54])
        doc.show_running_title = True
        canv.setStrokeColor(Color(0.86, 0.78, 0.68))
        canv.line(0.72 * inch, 0.52 * inch, PAGE_W - 0.72 * inch, 0.52 * inch)
        canv.setFillColor(MUTED)
        canv.setFont("Outfit", 8)
        canv.drawString(0.78 * inch, 0.38 * inch, "Sleigh the Menu")
        canv.restoreState()


class RecipeMarker(RecipeTitle):
    pass


def _styles() -> dict[str, ParagraphStyle]:
    return {
        "course": ParagraphStyle(
            "course",
            fontName="Outfit-Semibold",
            fontSize=9,
            leading=12,
            textColor=EVERGREEN,
            alignment=TA_LEFT,
            spaceAfter=4,
        ),
        "title": ParagraphStyle(
            "title",
            fontName="Cormorant-Medium",
            fontSize=26,
            leading=29,
            textColor=INK,
            alignment=TA_LEFT,
            spaceAfter=6,
        ),
        "deck": ParagraphStyle(
            "deck",
            fontName="Cormorant-Italic",
            fontSize=12,
            leading=16,
            textColor=MUTED,
            alignment=TA_LEFT,
            spaceAfter=8,
        ),
        "meta": ParagraphStyle(
            "meta",
            fontName="Outfit",
            fontSize=9.5,
            leading=13,
            textColor=INK,
            alignment=TA_LEFT,
        ),
        "h": ParagraphStyle(
            "h",
            fontName="Cormorant-Semibold",
            fontSize=15,
            leading=18,
            textColor=CRANBERRY,
            spaceBefore=8,
            spaceAfter=6,
        ),
        "qty": ParagraphStyle(
            "qty",
            fontName="Outfit-Medium",
            fontSize=10,
            leading=13.5,
            textColor=EVERGREEN,
            alignment=TA_LEFT,
        ),
        "ing": ParagraphStyle(
            "ing",
            fontName="Cormorant",
            fontSize=12,
            leading=16,
            textColor=INK,
        ),
        "stepn": ParagraphStyle(
            "stepn",
            fontName="Outfit-Semibold",
            fontSize=10,
            leading=14,
            textColor=CRANBERRY,
            alignment=TA_RIGHT,
        ),
        "step": ParagraphStyle(
            "step",
            fontName="Cormorant",
            fontSize=12,
            leading=16.5,
            textColor=INK,
            alignment=TA_JUSTIFY,
        ),
        "note": ParagraphStyle(
            "note",
            fontName="Cormorant-Italic",
            fontSize=11,
            leading=15,
            textColor=MUTED,
        ),
        "source": ParagraphStyle(
            "source",
            fontName="Outfit",
            fontSize=9.5,
            leading=13,
            textColor=EVERGREEN,
        ),
        "continued": ParagraphStyle(
            "continued",
            fontName="Cormorant-Italic",
            fontSize=11,
            leading=14,
            textColor=MUTED,
        ),
    }


def _meta_line(recipe: dict) -> str:
    bits = []
    if recipe.get("servings"):
        bits.append(f"Serves {recipe['servings']}")
    prep = _minutes_phrase(recipe.get("prep_minutes"))
    cook = _minutes_phrase(recipe.get("cook_minutes"))
    rest = _minutes_phrase(recipe.get("rest_minutes"))
    chill = _minutes_phrase(recipe.get("chill_minutes"))
    total = _minutes_phrase(recipe.get("total_minutes"))
    if prep:
        bits.append(f"Prep {prep}")
    if cook:
        bits.append(f"Cook {cook}")
    if rest:
        bits.append(f"Rest {rest}")
    if chill:
        bits.append(f"Chill {chill}")
    if total:
        bits.append(f"Total {total}")
    return "   ·   ".join(bits)


def _recipe_flowables(recipe: dict, styles: dict[str, ParagraphStyle]) -> list:
    story = [
        RecipeMarker(recipe["course"], recipe["dish"]),
        Paragraph(_xml(recipe["label"].upper(), "Outfit-Semibold"), styles["course"]),
        Paragraph(_xml(recipe["dish"], "Cormorant-Medium"), styles["title"]),
    ]
    if recipe.get("description"):
        story.append(Paragraph(_xml(recipe["description"], "Cormorant-Italic"), styles["deck"]))
    meta = _meta_line(recipe)
    if meta:
        story.append(Paragraph(_xml(meta, "Outfit"), styles["meta"]))
    story.append(Spacer(1, 8))
    story.append(CondPageBreak(130))
    story.append(Paragraph("Ingredients", styles["h"]))
    rows = []
    for line in recipe.get("ingredients") or []:
        qty, name = _split_ingredient(line)
        rows.append(
            [
                Paragraph(_xml(qty, "Outfit-Medium"), styles["qty"]),
                Paragraph(_xml(name, "Cormorant"), styles["ing"]),
            ]
        )
    if rows:
        table = Table(rows, colWidths=[1.55 * inch, 5.05 * inch])
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (0, -1), 8),
                    ("RIGHTPADDING", (1, 0), (1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LINEBELOW", (0, 0), (-1, -2), 0.2, Color(0.90, 0.84, 0.76)),
                ]
            )
        )
        story.append(table)
    story.append(Spacer(1, 8))
    story.append(CondPageBreak(120))
    story.append(Paragraph("Instructions", styles["h"]))
    for index, step in enumerate(recipe.get("steps") or [], start=1):
        block = Table(
            [
                [
                    Paragraph(str(index), styles["stepn"]),
                    Paragraph(_xml(step, "Cormorant"), styles["step"]),
                ]
            ],
            colWidths=[0.32 * inch, 6.28 * inch],
        )
        block.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (0, -1), 8),
                    ("RIGHTPADDING", (1, 0), (1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]
            )
        )
        story.append(KeepTogether([block]))
    notes = recipe.get("dietary_notes") or []
    if notes:
        story.append(CondPageBreak(90))
        story.append(Paragraph("Notes", styles["h"]))
        for note in notes:
            story.append(Paragraph(_xml(note, "Cormorant-Italic"), styles["note"]))
            story.append(Spacer(1, 4))
        if not any("packaging" in note.lower() or "verify" in note.lower() for note in notes):
            story.append(
                Paragraph(
                    _xml("Please verify ingredients, packaging, and preparation before cooking or serving.", "Cormorant-Italic"),
                    styles["note"],
                )
            )
    if recipe.get("source_url") and recipe.get("source_name"):
        story.append(Spacer(1, 8))
        label = _xml(f"Recipe adapted from {recipe['source_name']}", "Outfit")
        href = escape(recipe["source_url"], {'"': "&quot;"})
        story.append(Paragraph(f'<link href="{href}" color="#146B45">{label}</link>', styles["source"]))
    return story


def render_pdf(payload: dict) -> bytes:
    register_fonts()
    buffer = io.BytesIO()
    doc = CookbookDoc(payload, buffer)
    styles = _styles()
    story: list = [NextPageTemplate("recipe"), PageBreak()]
    for index, course in enumerate(COURSES):
        recipe = payload["recipes"][course]
        if index:
            story.append(StartRecipe(recipe["dish"]))
        story.extend(_recipe_flowables(recipe, styles))
    doc.build(story, canvasmaker=CookbookCanvas)
    return buffer.getvalue()


def build_pdf(did: str) -> tuple[bytes, str]:
    payload = build_export_payload(did)
    return render_pdf(payload), export_filename(payload)
