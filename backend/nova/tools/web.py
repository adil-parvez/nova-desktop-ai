"""Phase 2 web tools: act on the parts of a page in NOVA's own browser.

The model sees a page as an outline of parts with references (``e7``) from
``list_page_parts`` and acts on a part by its reference. Every action is checked
against the part's real details first:

- Buttons that submit, send, publish, buy, pay, sign in or change settings, any submit
  button of a form, Enter inside a form, and downloads need the user's approval.
- NOVA never types passwords, one-time codes, card numbers or similar secrets, and
  never solves CAPTCHAs. Pages that ask for them get a note telling the model to hand
  that step to the user.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from nova.browser.controller import PAGE_KEYS, FormField, search_url
from nova.computer.base import AutomationError
from nova.tools.base import Assessment, Risk, Tool, ToolContext, ToolResult

_SENSITIVE_CLICK = re.compile(
    r"\b(submit|send|publish|post|buy|pay|payment|order|checkout|check out|purchase|"
    r"sign ?in|log ?in|sign ?up|register|subscribe|unsubscribe|delete|remove|confirm|"
    r"transfer|donate|upload|share|book|reserve|save changes|update settings)\b", re.I)
_SECRET_FIELD = re.compile(
    r"password|passcode|passwd|\bpin\b|one.?time|\botp\b|verification code|security code|"
    r"\bcvv\b|\bcvc\b|card.?number|credit card|debit card|\biban\b|\bssn\b|social security",
    re.I)
_SECRET_AUTOCOMPLETE = ("current-password", "new-password", "one-time-code", "cc-")
_DOWNLOAD_EXT = re.compile(r"\.(exe|msi|msix|bat|cmd|ps1|zip|7z|rar|dmg|apk|iso|pdf|docx?|xlsx?)"
                           r"(\?|#|$)", re.I)


def _deny(desc: str, reason: str) -> Assessment:
    return Assessment(risk=Risk.DENY, description=desc, deny_reason=reason)


def _luhn_card(text: str) -> bool:
    digits = re.sub(r"[\s-]", "", text)
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def secret_field_reason(el) -> str | None:
    """Why a field must never be filled by NOVA, or None."""
    if el.type == "password":
        return "password"
    if any(el.autocomplete.startswith(a) or a in el.autocomplete for a in _SECRET_AUTOCOMPLETE):
        return "password, code or card"
    if _SECRET_FIELD.search(" ".join([el.name, el.label, el.placeholder])):
        return "password, code or card"
    return None


async def _need_page(ctx: ToolContext, desc: str) -> Assessment | None:
    if not ctx.web_page_opened:
        return _deny(desc, "Open a page with open_web_page or search_web in this task first.")
    return None


async def _element(ctx: ToolContext, ref: str):
    return await ctx.web(ctx.browser.element, ref)


_VALUE_END = r"(?=\s*(?:,|;|\band\b|\bthen\b|\.\s|\.$|$))"


def _label_keys(label: str) -> list[str]:
    words = re.findall(r"[a-z]+", label.lower())
    keys = [" ".join(words)] if words else []
    keys += [w for w in (words[-1:] + words[:1]) if len(w) > 2 and w not in keys]
    return keys


def expected_values(instruction: str, fields: list[FormField]) -> dict[str, str]:
    """Values the user gave for form fields: "with name Test User, topic Support, ..."

    Returns label -> value. For a drop-down list, the option named in the instruction."""
    text = instruction or ""
    out: dict[str, str] = {}
    for f in fields:
        if f.secret:
            continue
        for key in _label_keys(f.label):
            m = re.search(rf"\b{re.escape(key)}\s*(?:is|=|:|as)?\s*[\"']?(?P<v>[^,;\n\"']+?)"
                          rf"[\"']?{_VALUE_END}", text, re.I)
            if m and m.group("v").strip():
                out[f.label] = m.group("v").strip()
                break
        if f.options:
            named = [o for o in f.options
                     if re.search(rf"\b{re.escape(o)}\b", text, re.I)]
            given = out.get(f.label, "")
            pick = next((o for o in named if o.lower() == given.lower()), None)
            if pick is None and len(named) == 1:
                pick = named[0]
            if pick is not None:
                out[f.label] = pick
            else:
                out.pop(f.label, None)
    return out


def form_problems(instruction: str, fields: list[FormField]) -> tuple[list[str], list[str]]:
    """(values that differ from what the user gave, other empty fields)."""
    want = expected_values(instruction, fields)
    wrong, empty = [], []
    for f in fields:
        if f.label in want and f.value.strip().lower() != want[f.label].strip().lower():
            now = f"'{f.value}'" if f.value.strip() else "empty"
            wrong.append(f"{f.label} should be '{want[f.label]}' but is {now}")
        elif f.empty:
            empty.append(f.label)
    return wrong, empty


async def _form_progress(ctx: ToolContext, ref: str) -> tuple[str, dict]:
    """After filling a field: what is still to do in this form, or that it is ready to send.

    Seen with the real model: it filled the last field again and again and never sent."""
    try:
        fields = await ctx.web(ctx.browser.form_fields, ref)
    except AutomationError:
        return "", {}
    if not fields or not expected_values(ctx.instruction, fields):
        return "", {}
    wrong, empty = form_problems(ctx.instruction, fields)
    if wrong:
        return " Still to do: " + "; ".join(wrong) + ".", {}
    button = await ctx.web(ctx.browser.submit_button, ref)
    where = f" '{button[0]}' ({button[1]})" if button else ""
    left = f" (still empty, not given by the user: {', '.join(empty)})" if empty else ""
    return (f" Every field the user gave is filled in correctly{left}. Do not fill them again. "
            f"Next: click the send button{where} with click_web."), {"form_complete": True}


async def _page_url(ctx: ToolContext) -> str:
    try:
        return (await ctx.web(ctx.browser.read, 1)).url
    except AutomationError:
        return ""


async def page_view(ctx: ToolContext, lead: str) -> str:
    """The page's parts after an action, so the model needs no extra step to look."""
    budget = ctx.settings.browser.snapshot_char_budget
    snap = await ctx.web(ctx.browser.snapshot, budget)
    notice = (await ctx.web(ctx.browser.signals)).notice()
    parts = [f"{lead} Now on '{snap.title}' ({snap.url}). Page parts:", snap.text]
    if notice:
        parts.append(notice)
    return "\n".join(parts)


class ListPageParts(Tool):
    name = "list_page_parts"
    summary = ("List the links, buttons and fields of the page in NOVA's browser, each with a "
               "ref such as e7 to use with click_web or fill_web_field.")

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "Look at the parts of the web page"

    async def assess(self, a, ctx):
        return await _need_page(ctx, self.describe(a)) or Assessment(
            risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        return ToolResult(ok=True, message=await page_view(ctx, "Listed the page."))


class ClickWeb(Tool):
    name = "click_web"
    summary = "Click a link or button on the web page by its ref from list_page_parts."

    class Args(BaseModel):
        ref: str = Field(..., min_length=2, max_length=12, description="e.g. e7")

    def describe(self, a):
        return f"Click {a.ref} on the web page"

    async def assess(self, a, ctx):
        if (d := await _need_page(ctx, self.describe(a))) is not None:
            return d
        try:
            el = await _element(ctx, a.ref)
        except AutomationError as e:
            return _deny(self.describe(a), str(e))
        label = (el.text or el.label or el.name or el.href or a.ref).strip()[:80]
        desc = f"Click '{label}' on the web page"
        signals = await ctx.web(ctx.browser.signals)
        if el.download or (el.href and _DOWNLOAD_EXT.search(el.href)):
            if not ctx.folders.approved:
                return _deny(desc, "This link downloads a file, and there is no approved folder "
                                   "to save it in.")
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{desc}. It downloads a file into {ctx.folders.approved[0]}"))
        if el.is_submit:
            # Check the form against the request before it goes (the real model sent a form
            # with the message empty, and another time with the wrong topic).
            fields = await ctx.web(ctx.browser.form_fields, a.ref)
            wrong, empty = form_problems(ctx.instruction, fields)
            key = f"{await _page_url(ctx)}#{a.ref}"
            tries = ctx.form_checks.get(key, 0)
            if wrong and tries < 2:
                ctx.form_checks[key] = tries + 1
                return _deny(desc, "Not sent yet: " + "; ".join(wrong) + ". Fix these with "
                                   "fill_web_field (it also chooses drop-down options), then "
                                   "send again.")
            if empty and key not in ctx.warned_forms:
                ctx.warned_forms.add(key)
                return _deny(desc, "Not sent yet: these fields are still empty: "
                                   + ", ".join(empty) + ". Fill them with fill_web_field "
                                   "first. If they should stay empty, click again.")
            shown = "; ".join(f.shown() for f in fields)
            warn = (" WARNING, not as the user asked: " + "; ".join(wrong)) if wrong else ""
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{desc}. It submits the form" + (f" with: {shown}" if shown else "") + warn))
        if _SENSITIVE_CLICK.search(el.words()):
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{desc}. It may send, buy, sign in or change something"))
        if el.in_form and (signals.password_field or signals.card_field or signals.one_time_code):
            return Assessment(risk=Risk.CONFIRM, description=f"{desc} on a sign-in or payment form")
        return Assessment(risk=Risk.SAFE, description=desc)

    async def run(self, a, ctx):
        el = await _element(ctx, a.ref)
        downloads = el.download or bool(el.href and _DOWNLOAD_EXT.search(el.href))
        await ctx.web(ctx.browser.set_download_dir,
                      ctx.folders.approved[0] if downloads and ctx.folders.approved else None)
        sent, sent_data = "", {}
        if el.is_submit:
            # Report what was really sent, so the summary is not built from what the model
            # believes it typed.
            fields = await ctx.web(ctx.browser.form_fields, a.ref)
            sent = " The form was sent with: " + "; ".join(f.shown() for f in fields) + "."
            sent_data = {"sent": [f.shown() for f in fields if not f.secret]}
        try:
            await ctx.web(ctx.browser.click, a.ref)
        finally:
            if downloads:
                await ctx.web(ctx.browser.set_download_dir, None)
        return ToolResult(ok=True, message=await page_view(ctx, f"Clicked {a.ref}.{sent}"),
                          data=sent_data)


def _matching_option(options: list[str], text: str) -> str | None:
    want = text.strip().lower()
    for o in options:
        if o.strip().lower() == want:
            return o
    return None


class FillWebField(Tool):
    name = "fill_web_field"
    summary = "Type text into a field on the web page by its ref (replaces what is there)."

    class Args(BaseModel):
        ref: str = Field(..., min_length=2, max_length=12)
        text: str = Field(..., max_length=5000)

    def describe(self, a):
        preview = a.text if len(a.text) <= 60 else a.text[:57] + "..."
        return f"Type \"{preview}\" into {a.ref} on the web page"

    async def assess(self, a, ctx):
        if (d := await _need_page(ctx, self.describe(a))) is not None:
            return d
        try:
            el = await _element(ctx, a.ref)
        except AutomationError as e:
            return _deny(self.describe(a), str(e))
        field = (el.label or el.name or el.placeholder or a.ref).strip()[:60]
        desc = f"Type \"{a.text[:60]}\" into '{field}' on the web page"
        reason = secret_field_reason(el)
        if reason:
            return _deny(desc, f"This is a {reason} field. NOVA never types passwords, codes or "
                               "card details: finish with status need_user and ask the user to "
                               "type it in NOVA's browser.")
        if _luhn_card(a.text):
            return _deny(desc, "That looks like a card number. NOVA never types card details.")
        if el.tag == "select":
            # The model often "fills" a drop-down with the option it wants (seen with the
            # real model: it got stuck on the Topic list). Choosing that option is the same
            # thing, so do it when the text names one of the options.
            if _matching_option(el.options, a.text) is not None:
                return Assessment(risk=Risk.SAFE,
                                  description=f"Choose '{a.text[:60]}' in '{field}' on the web page")
            return _deny(desc, f"{a.ref} is a drop-down list. Use choose_web_option with one of: "
                               + ", ".join(el.options[:20]))
        if not el.editable:
            return _deny(desc, f"{a.ref} is not a text field. Use click_web or choose_web_option.")
        return Assessment(risk=Risk.SAFE, description=desc)

    async def run(self, a, ctx):
        el = await _element(ctx, a.ref)
        if el.tag == "select":
            option = _matching_option(el.options, a.text) or a.text
            chosen = await ctx.web(ctx.browser.choose, a.ref, option)
            ok = chosen.strip().lower() == option.strip().lower()
            note, data = await _form_progress(ctx, a.ref) if ok else ("", {})
            return ToolResult(ok=ok, verified=ok, data=data, message=(
                f"{a.ref} is a drop-down list; chose '{chosen}'.{note}"))
        value = await ctx.web(ctx.browser.fill, a.ref, a.text)
        ok = value.strip() == a.text.strip()
        if not ok:
            return ToolResult(ok=False, verified=False, message=(
                f"The field {a.ref} says \"{value[:200]}\", not the text that was meant. "
                "Try again."))
        note, data = await _form_progress(ctx, a.ref)
        return ToolResult(ok=True, verified=True, data=data, message=(
            f"Typed into {a.ref}; the field now says \"{value[:200]}\".{note}"))


class ChooseWebOption(Tool):
    name = "choose_web_option"
    summary = "Choose an option in a dropdown on the web page by its ref and the option's name."

    class Args(BaseModel):
        ref: str = Field(..., min_length=2, max_length=12)
        option: str = Field(..., min_length=1, max_length=200)

    def describe(self, a):
        return f"Choose '{a.option}' in {a.ref} on the web page"

    async def assess(self, a, ctx):
        if (d := await _need_page(ctx, self.describe(a))) is not None:
            return d
        try:
            el = await _element(ctx, a.ref)
        except AutomationError as e:
            return _deny(self.describe(a), str(e))
        if el.tag != "select":
            return _deny(self.describe(a), f"{a.ref} is not a dropdown.")
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        chosen = await ctx.web(ctx.browser.choose, a.ref, a.option)
        ok = chosen.strip().lower() == a.option.strip().lower()
        note, data = await _form_progress(ctx, a.ref) if ok else ("", {})
        return ToolResult(ok=ok, verified=ok, data=data,
                          message=f"{a.ref} now shows '{chosen}'.{note}")


class PressWebKey(Tool):
    name = "press_web_key"
    summary = "Press a key in NOVA's browser page, e.g. Enter, Tab, Escape, PageDown."

    class Args(BaseModel):
        key: Literal[tuple(sorted(PAGE_KEYS))]  # type: ignore[valid-type]

    def describe(self, a):
        return f"Press {a.key} on the web page"

    async def assess(self, a, ctx):
        if (d := await _need_page(ctx, self.describe(a))) is not None:
            return d
        if a.key == "Enter":
            el = await ctx.web(ctx.browser.focused)
            if el is not None and el.in_form:
                return Assessment(risk=Risk.CONFIRM, description=(
                    "Press Enter in a form on the web page. It may submit the form"))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        await ctx.web(ctx.browser.press, a.key)
        if a.key in ("Enter", "Space"):
            return ToolResult(ok=True, message=await page_view(ctx, f"Pressed {a.key}."))
        return ToolResult(ok=True, message=f"Pressed {a.key}.")


class ScrollWeb(Tool):
    name = "scroll_web"
    summary = "Scroll the web page up or down to see more parts."

    class Args(BaseModel):
        direction: Literal["up", "down"]

    def describe(self, a):
        return f"Scroll the web page {a.direction}"

    async def assess(self, a, ctx):
        return await _need_page(ctx, self.describe(a)) or Assessment(
            risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        await ctx.web(ctx.browser.scroll, a.direction)
        return ToolResult(ok=True, message=await page_view(ctx, f"Scrolled {a.direction}."))


class GoBack(Tool):
    name = "go_back"
    summary = "Go back to the previous page in NOVA's browser."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "Go back to the previous web page"

    async def assess(self, a, ctx):
        return await _need_page(ctx, self.describe(a)) or Assessment(
            risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        await ctx.web(ctx.browser.back)
        return ToolResult(ok=True, message=await page_view(ctx, "Went back."))


class ListTabs(Tool):
    name = "list_tabs"
    summary = "List the tabs open in NOVA's browser."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "List NOVA's browser tabs"

    async def run(self, a, ctx):
        tabs = await ctx.web(ctx.browser.tabs)
        if not tabs:
            return ToolResult(ok=True, message="NOVA's browser is not open.")
        lines = [f"{t.index}: {t.title} ({t.url}){'  <- current' if t.current else ''}"
                 for t in tabs]
        return ToolResult(ok=True, message="\n".join(lines))


class SwitchTab(Tool):
    name = "switch_tab"
    summary = "Switch to another tab of NOVA's browser by its number from list_tabs."

    class Args(BaseModel):
        index: int = Field(..., ge=0, le=50)

    def describe(self, a):
        return f"Switch to browser tab {a.index}"

    async def assess(self, a, ctx):
        return await _need_page(ctx, self.describe(a)) or Assessment(
            risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        await ctx.web(ctx.browser.switch_tab, a.index)
        return ToolResult(ok=True, message=await page_view(ctx, f"Switched to tab {a.index}."))


class SearchWeb(Tool):
    name = "search_web"
    summary = "Search the web in NOVA's browser and read the results page."

    class Args(BaseModel):
        query: str = Field(..., min_length=1, max_length=300)

    def describe(self, a):
        return f"Search the web for \"{a.query}\""

    async def assess(self, a, ctx):
        try:
            search_url(ctx.settings.browser.search_url, a.query)
        except AutomationError as e:
            return _deny(self.describe(a), str(e))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        url = search_url(ctx.settings.browser.search_url, a.query)
        await ctx.web(ctx.browser.open, url)
        ctx.web_page_opened = True
        results = await ctx.web(ctx.browser.search_results, 10)
        if results:
            lines = []
            for i, r in enumerate(results, 1):
                lines.append(f"{i}. {r.title}\n   {r.url}")
                if r.snippet:
                    lines.append(f"   {r.snippet}")
            return ToolResult(ok=True, message=(
                f"Search results for \"{a.query}\", in order (the line after each number is "
                "the result's title):\n" + "\n".join(lines) +
                "\nTo open a result, use open_web_page with its address."))
        page = await ctx.web(ctx.browser.read, ctx.settings.agent.observation_char_budget)
        return ToolResult(ok=True, message=(
            f"Search results for \"{a.query}\" ({page.url}):\n{page.text}\n"
            "To open a result, use list_page_parts and click_web."))


WEB_TOOLS = [ListPageParts, ClickWeb, FillWebField, ChooseWebOption, PressWebKey, ScrollWeb,
             GoBack, ListTabs, SwitchTab, SearchWeb]
