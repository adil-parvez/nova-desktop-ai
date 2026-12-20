"""Tools that use the optional local vision model (Phase 2, package 3).

They are offered to the model only when vision is turned on in Settings, and the prompt
says to use them only when the control list or OCR cannot help (for example a button that
is only an icon). A vision step is slow on a CPU, so each one is a single, visible step:

* find_by_look   - find something by how it looks; NOVA checks what is really at that
                   point (UI Automation, or the web page itself) and remembers it;
* click_found    - click what find_by_look found, with the usual safety checks on the
                   real control there, not on the vision model's guess alone;
* look_at_screen - ask a question about what the window shows.
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass

from pydantic import BaseModel, Field

from nova.ai.base import AIError
from nova.browser.controller import WebElement
from nova.computer.base import AutomationError, Screenshot, UIElement
from nova.tools.base import Assessment, Risk, Tool, ToolContext, ToolResult

VISION_TOOLS = ["find_by_look", "click_found", "look_at_screen"]

# Words that make a click need approval, also when they only appear in what the vision
# model or the user called the thing (an unnamed bin icon is still a delete button).
_RISKY_LOOKS = re.compile(
    r"\b(trash|bin|garbage|delete|remove|send|submit|pay|buy|cart|checkout|publish|post|share|"
    r"upload|sign ?in|log ?in|sign ?out|log ?out|install|uninstall|erase|reset|transfer|"
    r"close|exit|quit)\b", re.I)


@dataclass
class FoundTarget:
    """What find_by_look found, kept for click_found."""

    where: str                      # "web" or "desktop"
    description: str                # the words the model searched for
    label: str                      # what the vision model says it is
    x: int                          # page pixels (web) or screen pixels (desktop)
    y: int
    handle: int | None = None       # desktop: the window it is in
    url: str = ""                   # web: the page it is on
    element: UIElement | WebElement | None = None

    def words(self) -> str:
        el = self.element
        own = el.words() if isinstance(el, WebElement) else (el.name if el else "")
        return " ".join([self.description, self.label, own]).lower()


def _vision_off(ctx: ToolContext) -> str | None:
    if ctx.vision is None or not ctx.vision.enabled:
        return ("Vision is turned off, so NOVA cannot find things by how they look. Use "
                "list_controls or list_page_parts, or finish and tell the user.")
    return None


async def _in_browser(ctx: ToolContext) -> bool:
    """Look at NOVA's browser page when one is open and no other window is in front."""
    if not ctx.web_page_opened:
        return False
    from nova.tools.builtin import _is_browser

    fg = await ctx.auto(ctx.computer.apps.foreground)
    return fg is None or _is_browser(fg.title)


async def _picture(ctx: ToolContext) -> tuple[Screenshot, str, str, int | None, str]:
    """(picture, kind, words for the prompt, window handle, page address)."""
    ms = ctx.settings.model
    if await _in_browser(ctx):
        shot = await ctx.web(ctx.browser.screenshot, ms.vision_max_width, 85)
        page = await ctx.web(ctx.browser.read, 1)
        return shot, "web", f"a web page titled '{page.title}'", None, page.url
    fg = await ctx.auto(ctx.computer.apps.foreground)
    if fg is None:
        raise AutomationError("No window is in front.")
    shot = await ctx.auto(ctx.computer.screen.capture_window, fg.handle, ms.vision_max_width, 85)
    return shot, "desktop", f"the window '{fg.title}'", fg.handle, ""


def _save_picture(ctx: ToolContext, shot: Screenshot, mark: tuple[float, float] | None) -> str:
    """Keep the picture the vision model saw, with a ring where it pointed, for the history."""
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(shot.jpeg)).convert("RGB")
    if mark is not None:
        x, y = mark[0] * img.width, mark[1] * img.height
        d = ImageDraw.Draw(img)
        for r, width in ((18, 4), (4, 4)):
            d.ellipse([x - r, y - r, x + r, y + r], outline=(230, 40, 40), width=width)
    folder = ctx.data_dir / "screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{ctx.task_id}-look-{uuid.uuid4().hex[:8]}.jpg"
    img.save(path, "JPEG", quality=80)
    return str(path)


def _describe(el: UIElement | WebElement | None) -> str:
    if el is None:
        return "nothing NOVA can identify"
    if isinstance(el, WebElement):
        name = (el.name or el.label or el.text or el.href).strip()[:80]
        kind = el.role or el.tag or "part"
        return f"a {kind}" + (f" named '{name}'" if name else " with no name")
    return el.describe() if el.name else f"a {el.control_type or 'control'} with no name"


class FindByLook(Tool):
    name = "find_by_look"
    summary = ("Find something on the screen by how it looks (for example 'the gear icon at "
               "the top right') with the vision model. Slow: use it only when list_controls or "
               "list_page_parts does not show it by name. Then use click_found to click it.")

    class Args(BaseModel):
        description: str = Field(..., min_length=2, max_length=200)

    def describe(self, a):
        return f"Look for {a.description} with the vision model"

    async def assess(self, a, ctx):
        if (reason := _vision_off(ctx)) is not None:
            return Assessment(risk=Risk.DENY, description=self.describe(a), deny_reason=reason)
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        ctx.found = None
        shot, kind, where, handle, url = await _picture(ctx)
        try:
            point = await ctx.vision.locate(shot.jpeg, a.description, where)
        except AIError as e:
            return ToolResult(ok=False, message=f"The vision model could not run: {e}")
        if point is None:
            path = _save_picture(ctx, shot, None)
            return ToolResult(ok=False, data={"screenshot": path}, message=(
                f"The vision model did not find {a.description} in {where}. Describe it "
                "differently (shape, colour, position), or finish and tell the user."))
        x, y = shot.to_screen(point.x, point.y)
        if kind == "web":
            el = await ctx.web(ctx.browser.element_at, x, y)
        else:
            el = await ctx.auto(ctx.computer.reader.element_at, x, y)
        ctx.found = FoundTarget(where=kind, description=a.description, label=point.label, x=x,
                                y=y, handle=handle, url=url, element=el)
        path = _save_picture(ctx, shot, (point.x, point.y))
        place = "on the page" if kind == "web" else "on the screen"
        return ToolResult(ok=True, data={"screenshot": path}, message=(
            f"The vision model found '{point.label}' at ({x}, {y}) {place}. NOVA checked that "
            f"point: it is {_describe(el)}. To click it, call click_found."))


class ClickFound(Tool):
    name = "click_found"
    summary = "Click what find_by_look just found."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "Click what the vision model found"

    async def assess(self, a, ctx):
        from nova.tools.builtin import _foreign_window
        from nova.tools.web import _DOWNLOAD_EXT, _SENSITIVE_CLICK

        t: FoundTarget | None = ctx.found
        if t is None:
            return Assessment(risk=Risk.DENY, description=self.describe(a),
                              deny_reason="Nothing has been found yet. Use find_by_look first.")
        desc = f"Click '{t.label}' (found by look: {_describe(t.element)})"
        risky = bool(_RISKY_LOOKS.search(t.words()))
        if t.where == "web":
            el = t.element if isinstance(t.element, WebElement) else None
            if el is not None and (el.is_submit or el.download or
                                   (el.href and _DOWNLOAD_EXT.search(el.href))):
                return Assessment(risk=Risk.DENY, description=desc, deny_reason=(
                    "That is a send button or a download. Use list_page_parts and click_web for "
                    "it, so NOVA can check the form or the download first."))
            if el is not None and el.editable:
                return Assessment(risk=Risk.DENY, description=desc, deny_reason=(
                    "That is a text field. Use list_page_parts and fill_web_field for it."))
            signals = await ctx.web(ctx.browser.signals)
            if risky or (el is not None and _SENSITIVE_CLICK.search(el.words())):
                return Assessment(risk=Risk.CONFIRM,
                                  description=f"{desc}. It may send, buy, delete or change something")
            if el is not None and el.in_form and (signals.password_field or signals.card_field
                                                  or signals.one_time_code):
                return Assessment(risk=Risk.CONFIRM, description=f"{desc} on a sign-in or payment form")
            return Assessment(risk=Risk.SAFE, description=desc + " on the web page")
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None or fg.handle != t.handle:
            return Assessment(risk=Risk.DENY, description=desc, deny_reason=(
                "A different window is in front now than when it was found. Use find_by_look "
                "again."))
        if risky:
            return Assessment(risk=Risk.CONFIRM,
                              description=f"{desc}. It may delete, send or change something")
        if await _foreign_window(ctx) is not None:
            return Assessment(risk=Risk.CONFIRM,
                              description=f"{desc} in '{fg.title}', a window NOVA did not open")
        if t.element is None or not isinstance(t.element, UIElement):
            # Nothing NOVA could identify there: the user decides, as for any click by position.
            return Assessment(risk=Risk.CONFIRM, description=f"{desc} at ({t.x}, {t.y})")
        return Assessment(risk=Risk.SAFE, description=desc)

    async def run(self, a, ctx):
        from nova.tools.builtin import _NO_CHANGE, _changed_since, _fingerprint
        from nova.tools.web import page_view

        t: FoundTarget | None = ctx.found
        if t is None:
            return ToolResult(ok=False, message="Nothing has been found yet. Use find_by_look first.")
        ctx.found = None  # one click per look: the screen changes after a click
        if t.where == "web":
            await ctx.web(ctx.browser.click_found)
            return ToolResult(ok=True, message=await page_view(ctx, f"Clicked '{t.label}'."))
        before = await _fingerprint(ctx)
        await ctx.auto(ctx.computer.input.click_at, t.x, t.y, "left", False)
        changed = await _changed_since(ctx, before)
        return ToolResult(ok=True, verified=changed, message=(
            f"Clicked '{t.label}' at ({t.x}, {t.y})." + _NO_CHANGE * (not changed)))


class LookAtScreen(Tool):
    name = "look_at_screen"
    summary = ("Ask the vision model a question about what the window or page shows (for "
               "example which icon is highlighted). Slow: use it only when read_window, OCR "
               "or read_web_page cannot answer.")

    class Args(BaseModel):
        question: str = Field(..., min_length=3, max_length=300)

    def describe(self, a):
        return f"Ask the vision model: {a.question}"

    async def assess(self, a, ctx):
        if (reason := _vision_off(ctx)) is not None:
            return Assessment(risk=Risk.DENY, description=self.describe(a), deny_reason=reason)
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        shot, _kind, where, _handle, _url = await _picture(ctx)
        try:
            answer = await ctx.vision.ask(shot.jpeg, a.question, where)
        except AIError as e:
            return ToolResult(ok=False, message=f"The vision model could not run: {e}")
        path = _save_picture(ctx, shot, None)
        if not answer:
            return ToolResult(ok=False, data={"screenshot": path},
                              message="The vision model gave no answer.")
        return ToolResult(ok=True, data={"screenshot": path, "text": answer}, message=(
            f"The vision model says about {where} (it can be wrong): {answer}"))


VISION_TOOL_CLASSES = [FindByLook, ClickFound, LookAtScreen]
