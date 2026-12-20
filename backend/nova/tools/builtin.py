"""Core tools (web page actions are in tools/web.py). Each tool validates input, declares
its risk, and checks its own result."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from nova.computer.apps import APPS, find_app, window_matches
from nova.computer.base import AutomationError, is_file_dialog
from nova.security.paths import PathRejected
from nova.tools.base import Assessment, Risk, Tool, ToolContext, ToolRegistry, ToolResult

SENSITIVE_WORDS = (
    "delete", "remove", "send", "publish", "post", "pay", "buy", "purchase", "order", "checkout",
    "submit", "install", "uninstall", "sign in", "log in", "login", "sign out", "transfer",
    "format", "erase", "reset", "share", "upload",
)


def _sensitive(text: str) -> bool:
    t = text.lower()
    return any(w in t for w in SENSITIVE_WORDS)


def _deny(desc: str, reason: str) -> Assessment:
    return Assessment(risk=Risk.DENY, description=desc, deny_reason=reason)


async def _dialog_in_front(ctx: ToolContext) -> bool:
    return is_file_dialog(await ctx.auto(ctx.computer.apps.foreground))


BROWSER_APPS = {"chrome", "edge"}


def _is_browser(title: str) -> bool:
    return any(APPS[k].matches(title) for k in ("chrome", "edge"))


_USE_WEB_TOOLS = ("This is a web page in NOVA's browser. Use the web tools (list_page_parts, "
                  "click_web, fill_web_field, press_web_key, scroll_web). To copy text from a "
                  "web page, read it with read_web_page, then type it with type_text into "
                  "the other window. Do not use the clipboard.")


def _browser_block_reason(ctx: ToolContext) -> str:
    """Why keys or typing are refused in NOVA's browser, and what to do instead."""
    todo = sorted(required_launches(ctx.instruction, ctx.settings.allowed_apps) - ctx.launched_apps)
    if todo:
        # Seen with the real model: it kept typing into the browser instead of opening Notepad.
        return (f"NOVA's browser is in front. First open {APPS[todo[0]].display}: call "
                f"launch_app with app '{todo[0]}'. Then use type_text there.")
    return _USE_WEB_TOOLS


def _in_nova_browser(ctx: ToolContext, fg) -> bool:
    """Keys and typing in NOVA's browser window skip the web tools' safety checks."""
    return ctx.web_page_opened and fg is not None and _is_browser(fg.title)


_URLISH = re.compile(r"^\s*(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?\s*$", re.I)


def _looks_like_url(text: str) -> bool:
    return bool(_URLISH.match(text))


_URL_IN_TEXT = re.compile(r"\b((?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s'\"]*)?)", re.I)
_FILE_EXT = re.compile(r"\.(txt|md|docx?|xlsx?|csv|pdf|png|jpe?g|exe|py|json|log)$", re.I)


def url_in_text(text: str) -> str | None:
    """First web address mentioned in the user's instruction, if any (not file names)."""
    for m in _URL_IN_TEXT.finditer(text):
        candidate = m.group(1).rstrip(".,;:!?)")
        if "\\" in text[max(0, m.start() - 3):m.start()] or _FILE_EXT.search(candidate):
            continue
        return candidate
    return None


_LAUNCH_VERB = re.compile(r"\b(open|launch|start|run)\b", re.I)


def required_launches(instruction: str, allowed: list[str]) -> set[str]:
    """Apps the user explicitly asked to open, e.g. 'Launch Chrome' -> {'chrome'}."""
    if not _LAUNCH_VERB.search(instruction):
        return set()
    t = instruction.lower()
    out = set()
    for spec in APPS.values():
        if spec.key not in allowed:
            continue
        names = {spec.key, spec.display.lower(), *spec.aliases}
        if any(re.search(rf"\b{re.escape(n)}\b", t) for n in names):
            out.add(spec.key)
    return out


async def _foreign_window(ctx: ToolContext):
    """The window in front, if NOVA did not open it in this task (else None)."""
    fg = await ctx.auto(ctx.computer.apps.foreground)
    if fg is not None and fg.handle not in ctx.opened_windows:
        return fg
    return None


# ---------------------------------------------------------------- apps
_EXPLORER_ASKED = re.compile(r"\b(file )?explorer\b", re.I)


class LaunchApp(Tool):
    name = "launch_app"
    summary = "Open an allowed application: notepad, calculator, chrome, edge, explorer."

    class Args(BaseModel):
        app: str = Field(..., min_length=1, max_length=40)

    def describe(self, a):
        return f"Open {a.app}"

    async def assess(self, a, ctx):
        spec = find_app(a.app, ctx.settings.allowed_apps)
        if spec is None:
            return _deny(self.describe(a), f"'{a.app}' is not in the list of apps NOVA may open.")
        if (spec.key in BROWSER_APPS and url_in_text(ctx.instruction)
                and spec.key not in required_launches(ctx.instruction, ctx.settings.allowed_apps)):
            # Found in NOVA's own window: "Open example.com" made the model launch the
            # user's normal Chrome first, which then sat in front of later tasks.
            return _deny(self.describe(a), "Do not launch a browser for a website. "
                                           "open_web_page opens it in NOVA's own browser.")
        if spec.key == "explorer" and not _EXPLORER_ASKED.search(ctx.instruction):
            # Found on a real PC: asked to make a folder and move files, the model opened
            # File Explorer and got lost clicking around. The file tools do it exactly and
            # keep the approved-folder and confirmation checks.
            return _deny(self.describe(a), "Use the file tools (list_folder, create_folder, "
                                           "copy_files, move_files, rename_file, delete_files) "
                                           "for files and folders, not File Explorer.")
        return Assessment(risk=Risk.SAFE, description=f"Open {spec.display}")

    async def run(self, a, ctx):
        spec = find_app(a.app, ctx.settings.allowed_apps)
        assert spec is not None
        w = await ctx.auto(ctx.computer.apps.launch, spec.key, 20.0, timeout_s=30.0)
        fg = await ctx.auto(ctx.computer.apps.foreground)
        ok = spec.matches(w.title, w.class_name)
        msg = f"{spec.display} is open: window '{w.title}'."
        if ok:
            ctx.launched_apps.add(spec.key)
        if w.nova_opened:
            ctx.opened_windows.add(w.handle)
        else:
            # Never adopt the user's own window: typing or clicking there needs approval.
            msg += (" This window was already open (the user's own), so NOVA did not open a "
                    "new one. Do not type in it. For websites use open_web_page instead.")
        return ToolResult(ok=ok, verified=ok and fg is not None and fg.handle == w.handle,
                          message=msg, data={"handle": w.handle, "title": w.title,
                                             "nova_opened": w.nova_opened})


class ListWindows(Tool):
    name = "list_windows"
    summary = "List open windows and which one is in front."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "List open windows"

    async def run(self, a, ctx):
        ws = await ctx.auto(ctx.computer.apps.list_windows)
        lines = [f"{'* ' if w.focused else '- '}{w.title}" for w in ws[:30]]
        return ToolResult(ok=True, message="Open windows:\n" + ("\n".join(lines) or "(none)"))


class FocusWindow(Tool):
    name = "focus_window"
    summary = "Bring a window to the front by part of its title."

    class Args(BaseModel):
        title_contains: str = Field(..., min_length=1, max_length=200)

    def describe(self, a):
        return f"Switch to the window '{a.title_contains}'"

    async def run(self, a, ctx):
        w = await ctx.auto(ctx.computer.apps.focus, a.title_contains)
        fg = await ctx.auto(ctx.computer.apps.foreground)
        ok = fg is not None and fg.handle == w.handle
        if ok and w.handle not in ctx.opened_windows:
            return ToolResult(ok=True, verified=True, message=(
                f"'{w.title}' is in front. NOVA did not open this window, so typing into it "
                "will need the user's approval."))
        return ToolResult(ok=ok, verified=ok, message=f"'{w.title}' is in front." if ok else
                          f"Tried to switch to '{w.title}' but another window is in front.")


class CloseWindow(Tool):
    name = "close_window"
    summary = "Close a window by part of its title (asks the user first)."

    class Args(BaseModel):
        title_contains: str = Field(..., min_length=1, max_length=200)

    def describe(self, a):
        return f"Close the window '{a.title_contains}'. Unsaved work in it may be lost."

    async def assess(self, a, ctx):
        matches = [w for w in await ctx.auto(ctx.computer.apps.list_windows)
                   if window_matches(w.title, w.process, a.title_contains)]
        if not matches:
            return _deny(self.describe(a), f"No open window title contains '{a.title_contains}'.")
        target = matches[-1]
        if target.handle not in ctx.opened_windows and "close" not in ctx.instruction.lower():
            return _deny(self.describe(a), f"'{target.title}' is not a window NOVA opened, and "
                                           "the user did not ask to close windows. Leave it open. "
                                           "Other windows never need closing: launch_app brings "
                                           "an app to the front.")
        return Assessment(risk=Risk.CONFIRM, description=(
            f"Close the window '{target.title}'. Unsaved work in it may be lost."))

    async def run(self, a, ctx):
        w = await ctx.auto(ctx.computer.apps.focus, a.title_contains)
        await ctx.auto(ctx.computer.apps.close, w.handle)
        await asyncio.sleep(0.3)
        still = [x for x in await ctx.auto(ctx.computer.apps.list_windows) if x.handle == w.handle]
        return ToolResult(ok=not still, verified=not still,
                          message=f"Closed '{w.title}'." if not still else
                          f"'{w.title}' is still open (it may be asking to save).")


# ---------------------------------------------------------------- keyboard / mouse
class TypeText(Tool):
    name = "type_text"
    summary = "Type text into the window in front."

    class Args(BaseModel):
        text: str = Field(..., min_length=1, max_length=5000)

    def describe(self, a):
        preview = a.text if len(a.text) <= 80 else a.text[:77] + "..."
        return f"Type \"{preview}\""

    async def assess(self, a, ctx):
        if await _dialog_in_front(ctx):
            return _deny(self.describe(a),
                         "A file dialog is open. Use save_file to choose where to save.")
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if _in_nova_browser(ctx, fg):
            return _deny(self.describe(a), _browser_block_reason(ctx))
        if fg is not None and _is_browser(fg.title) and _looks_like_url(a.text):
            return _deny(self.describe(a), "Do not type web addresses into a browser window. "
                                           "Use open_web_page.")
        if fg is not None and (fg.handle, a.text.strip()) in ctx.typed:
            return _deny(self.describe(a), "This text was already typed into this window. "
                                           "Do not type it again; continue with the next step.")
        foreign = await _foreign_window(ctx)
        if foreign is not None:
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{self.describe(a)} into '{foreign.title}', a window NOVA did not open"))
        if fg is not None and await _would_replace_all(ctx, fg.handle):
            return Assessment(risk=Risk.CONFIRM, description=(
                f"Replace all the text in '{fg.title}' with \"{_preview(a.text)}\""))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return ToolResult(ok=False, message="No window is in front to type into.")
        ctx.all_selected = None
        timeout = max(ctx.settings.agent.action_timeout_s, len(a.text) * 0.05 + 10)
        await ctx.auto(ctx.computer.input.type_text, a.text, ctx.cancel, timeout_s=timeout)
        try:
            after = await ctx.auto(ctx.computer.reader.window_text, fg.handle, 20000)
        except AutomationError:
            after = ""
        wanted = a.text.replace("\r\n", "\n").strip()
        seen = bool(wanted) and wanted in after.replace("\r\n", "\n").replace("\r", "\n")
        if seen:
            ctx.typed.add((fg.handle, wanted))
            msg = f"Typed {len(a.text)} characters into '{fg.title}'. The text is correct."
            if _asked_to_save(ctx.instruction) and not ctx.saved:
                msg += " Next step: save it with save_file (do not type it again)."
            return ToolResult(ok=True, verified=True, message=msg)
        if not after:
            # Some windows (e.g. browsers) expose no readable text; report it honestly.
            ctx.typed.add((fg.handle, wanted))
            return ToolResult(ok=True, verified=False, message=(
                f"Typed {len(a.text)} characters into '{fg.title}', but this window's text "
                "cannot be read back to check it."))
        # Never suggest select-all-and-retype here: on a real PC that erased the user's
        # earlier text after Notepad autocorrected one word.
        return ToolResult(ok=False, verified=False, message=(
            f"The text in '{fg.title}' does not match what was meant to be typed. Do not save, "
            "and do not select, delete or retype anything. Use read_window to see what is "
            "there, then finish with status need_user and tell the user what you found."))


def _preview(text: str) -> str:
    return text if len(text) <= 60 else text[:57] + "..."


async def _would_replace_all(ctx: ToolContext, handle: int) -> bool:
    """True after ctrl+a in this window when it holds text that would be lost."""
    if ctx.all_selected != handle:
        return False
    try:
        text = await ctx.auto(ctx.computer.reader.window_text, handle, 2000)
    except AutomationError:
        return True  # cannot tell; ask rather than risk losing text
    return bool(text.strip())


_OCR_BELOW_CHARS = 20
_IMAGE_TITLE = re.compile(r"\.(png|jpe?g|gif|bmp|tiff?|webp|heic)\b", re.I)
_IMAGE_APPS = {"photos", "paint", "snipping tool", "microsoft.photos"}


async def _mostly_controls(ctx: ToolContext, fg, text: str) -> bool:
    """True when a window's readable text is only its buttons and menus, or it shows a
    picture. Seen on a real PC: Photos' button names (Minimize, Zoom, ...) were taken for
    the picture's text, so OCR never ran and the answer was wrong."""
    from nova.computer.apps import app_name

    if _IMAGE_TITLE.search(fg.title or "") or app_name(fg.process).lower() in _IMAGE_APPS:
        return True
    try:
        controls = await ctx.auto(ctx.computer.reader.list_elements, fg.handle, 150)
    except AutomationError:
        return False
    rest = text
    for el in sorted(controls, key=lambda e: len(e.name or ""), reverse=True):
        if el.name and el.control_type not in ("Document", "Edit", "Text"):
            rest = rest.replace(el.name, " ")
    rest = rest.replace(fg.title or "", " ")
    return len(re.sub(r"\s+", "", rest)) < _OCR_BELOW_CHARS
_NO_CHANGE = (" Nothing in the window seems to have changed; check whether it worked before "
              "going on.")


async def _fingerprint(ctx: ToolContext) -> tuple | None:
    """A cheap summary of the window in front, to notice actions that changed nothing."""
    try:
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return None
        text = await ctx.auto(ctx.computer.reader.window_text, fg.handle, 3000)
        return fg.handle, fg.title, hash(text)
    except AutomationError:
        return None


async def _changed_since(ctx: ToolContext, before: tuple | None) -> bool:
    if before is None:
        return True  # could not tell; do not claim nothing happened
    await asyncio.sleep(0.4)
    after = await _fingerprint(ctx)
    return after is None or after != before


SAFE_SHORTCUTS = {
    "enter", "tab", "shift+tab", "esc", "escape", "up", "down", "left", "right", "home", "end",
    "pageup", "pagedown", "backspace", "space", "ctrl+a", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z",
    "ctrl+y", "ctrl+n", "ctrl+t", "ctrl+l", "ctrl+f", "ctrl+home", "ctrl+end", "f5",
    "alt+tab",
}
# Keys that only move around and cannot change content.
NAVIGATION_KEYS = {"tab", "shift+tab", "esc", "escape", "up", "down", "left", "right", "home",
                   "end", "pageup", "pagedown", "ctrl+home", "ctrl+end", "ctrl+f", "ctrl+c",
                   "alt+tab"}
CONFIRM_SHORTCUTS = {"alt+f4": "close the window", "ctrl+w": "close the current tab or window",
                     "delete": "delete the selection", "ctrl+p": "print", "ctrl+q": "quit the app",
                     "ctrl+enter": "send or submit"}
BLOCKED_SHORTCUTS = {
    "ctrl+alt+delete": "Security screen shortcuts are blocked.",
    "ctrl+alt+del": "Security screen shortcuts are blocked.",
    "ctrl+shift+esc": "Opening Task Manager is blocked.",
    "ctrl+s": "Use save_file so the save location can be checked.",
    "ctrl+shift+s": "Use save_file so the save location can be checked.",
    "ctrl+o": "Opening files through dialogs is not supported yet.",
}


def normalise_combo(keys: list[str]) -> str:
    order = {"ctrl": 0, "control": 0, "alt": 1, "shift": 2, "win": 3}
    ks = [k.strip().lower().replace("control", "ctrl") for k in keys if k.strip()]
    mods = sorted((k for k in ks if k in order), key=lambda k: order[k])
    rest = [k for k in ks if k not in order]
    return "+".join(mods + rest)


class PressKeys(Tool):
    name = "press_keys"
    summary = 'Press a key or shortcut, e.g. ["enter"] or ["ctrl","a"].'

    class Args(BaseModel):
        keys: list[str] = Field(..., min_length=1, max_length=4)

    def describe(self, a):
        return f"Press {'+'.join(a.keys)}"

    async def assess(self, a, ctx):
        combo = normalise_combo(a.keys)
        if "win" in combo.split("+"):
            return _deny(self.describe(a), "Windows-key shortcuts are blocked.")
        if combo in BLOCKED_SHORTCUTS:
            return _deny(self.describe(a), BLOCKED_SHORTCUTS[combo])
        if await _dialog_in_front(ctx) and combo not in ("esc", "escape"):
            return _deny(self.describe(a), "A file dialog is open. Use save_file, or press esc.")
        if _in_nova_browser(ctx, await ctx.auto(ctx.computer.apps.foreground)):
            return _deny(self.describe(a), _browser_block_reason(ctx))
        if combo in ("backspace", "delete", "ctrl+x"):
            fg = await ctx.auto(ctx.computer.apps.foreground)
            if fg is not None and await _would_replace_all(ctx, fg.handle):
                return Assessment(risk=Risk.CONFIRM,
                                  description=f"Delete all the text in '{fg.title}'")
        if combo in SAFE_SHORTCUTS:
            foreign = await _foreign_window(ctx)
            if foreign is not None and combo not in NAVIGATION_KEYS:
                return Assessment(risk=Risk.CONFIRM, description=(
                    f"Press {combo} in '{foreign.title}', a window NOVA did not open"))
            return Assessment(risk=Risk.SAFE, description=self.describe(a))
        reason = CONFIRM_SHORTCUTS.get(combo, "an unlisted shortcut")
        return Assessment(risk=Risk.CONFIRM, description=f"Press {combo} ({reason})")

    async def run(self, a, ctx):
        before = await ctx.auto(ctx.computer.apps.foreground)
        await ctx.auto(ctx.computer.input.press_keys, a.keys)
        combo = normalise_combo(a.keys)
        if combo == "ctrl+a":
            ctx.all_selected = before.handle if before is not None else None
        elif combo != "ctrl+c":
            ctx.all_selected = None
        if before is not None and normalise_combo(a.keys) in ("ctrl+a", "backspace", "delete",
                                                                "ctrl+x", "ctrl+z"):
            ctx.typed = {t for t in ctx.typed if t[0] != before.handle}
        after = await ctx.auto(ctx.computer.apps.foreground)
        msg = f"Pressed {normalise_combo(a.keys)}."
        if after and (before is None or after.handle != before.handle):
            msg += f" Window in front is now '{after.title}'."
        return ToolResult(ok=True, message=msg)


class ListControls(Tool):
    name = "list_controls"
    summary = "List clickable controls (buttons, menus, text boxes) in the window in front."

    class Args(BaseModel):
        limit: int = Field(40, ge=1, le=150)

    def describe(self, a):
        return "Look at the buttons and controls in the window"

    async def run(self, a, ctx):
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return ToolResult(ok=False, message="No window is in front.")
        els = await ctx.auto(ctx.computer.reader.list_elements, fg.handle, a.limit)
        lines = [f"- {e.describe()}" for e in els]
        return ToolResult(ok=True, message=f"Controls in '{fg.title}':\n" + ("\n".join(lines) or
                                                                             "(none found)"))


class ClickControl(Tool):
    name = "click_control"
    summary = "Click a button or control by its name in the window in front (preferred way to click)."

    class Args(BaseModel):
        name: str = Field(..., min_length=1, max_length=200)
        control_type: str | None = Field(None, max_length=40)

    def describe(self, a):
        return f"Click '{a.name}'"

    async def assess(self, a, ctx):
        if _sensitive(a.name):
            return Assessment(risk=Risk.CONFIRM,
                              description=f"Click '{a.name}' (may change or send something)")
        foreign = await _foreign_window(ctx)
        if foreign is not None:
            return Assessment(risk=Risk.CONFIRM, description=(
                f"Click '{a.name}' in '{foreign.title}', a window NOVA did not open"))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return ToolResult(ok=False, message="No window is in front.")
        before = await _fingerprint(ctx)
        el = await ctx.auto(ctx.computer.reader.click_element, fg.handle, a.name, a.control_type)
        changed = await _changed_since(ctx, before)
        return ToolResult(ok=True, verified=changed, message=(
            f"Clicked {el.control_type} '{el.name}' in '{fg.title}'." + _NO_CHANGE * (not changed)))


class SetControl(Tool):
    name = "set_control"
    summary = ("Change a control by name in the window in front: toggle a check box, expand or "
               "collapse a list or menu, or select an item or tab.")

    class Args(BaseModel):
        name: str = Field(..., min_length=1, max_length=200)
        action: Literal["toggle", "expand", "collapse", "select"]
        control_type: str | None = Field(None, max_length=40)

    def describe(self, a):
        return f"{a.action.capitalize()} '{a.name}'"

    async def assess(self, a, ctx):
        if _sensitive(a.name):
            return Assessment(risk=Risk.CONFIRM,
                              description=f"{self.describe(a)} (may change or send something)")
        foreign = await _foreign_window(ctx)
        if foreign is not None:
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{self.describe(a)} in '{foreign.title}', a window NOVA did not open"))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return ToolResult(ok=False, message="No window is in front.")
        el = await ctx.auto(ctx.computer.reader.set_element_state, fg.handle, a.name, a.action,
                            a.control_type)
        expected = {"expand": ("expanded", True), "collapse": ("expanded", False),
                    "select": ("selected", True)}.get(a.action)
        ok = True if expected is None else getattr(el, expected[0]) in (expected[1], None)
        return ToolResult(ok=ok, verified=ok if expected else None,
                          message=f"{self.describe(a)} done. Now: {el.describe()}." if ok else
                          f"{self.describe(a)} did not take effect. Now: {el.describe()}.")


class ClickAt(Tool):
    name = "click_at"
    summary = "Click screen coordinates. Only when click_control cannot find the control."

    class Args(BaseModel):
        x: int = Field(..., ge=0, le=20000)
        y: int = Field(..., ge=0, le=20000)
        button: Literal["left", "right"] = "left"
        double: bool = False

    def describe(self, a):
        kind = "Double-click" if a.double else ("Right-click" if a.button == "right" else "Click")
        return f"{kind} at screen position ({a.x}, {a.y})"

    async def assess(self, a, ctx):
        if _in_nova_browser(ctx, await ctx.auto(ctx.computer.apps.foreground)):
            return _deny(self.describe(a), _browser_block_reason(ctx))
        # Coordinate clicks cannot be checked semantically, so the user confirms them.
        return Assessment(risk=Risk.CONFIRM, description=self.describe(a))

    async def run(self, a, ctx):
        before = await _fingerprint(ctx)
        await ctx.auto(ctx.computer.input.click_at, a.x, a.y, a.button, a.double)
        changed = await _changed_since(ctx, before)
        return ToolResult(ok=True, verified=changed,
                          message=f"{self.describe(a)} done." + _NO_CHANGE * (not changed))


class Scroll(Tool):
    name = "scroll"
    summary = "Scroll the window in front. Positive scrolls up, negative scrolls down."

    class Args(BaseModel):
        clicks: int = Field(..., ge=-50, le=50)

    def describe(self, a):
        return f"Scroll {'up' if a.clicks > 0 else 'down'} {abs(a.clicks)}"

    async def run(self, a, ctx):
        await ctx.auto(ctx.computer.input.scroll, a.clicks)
        return ToolResult(ok=True, message=f"{self.describe(a)} done.")


# ---------------------------------------------------------------- screen
class ReadWindow(Tool):
    name = "read_window"
    summary = ("Read the visible text of the window in front. Windows without readable text are "
               "read with OCR; set ocr to true to force it.")

    class Args(BaseModel):
        ocr: bool = False

    def describe(self, a):
        return "Read the text in the window" + (" with OCR" if a.ocr else "")

    async def run(self, a, ctx):
        fg = await ctx.auto(ctx.computer.apps.foreground)
        if fg is None:
            return ToolResult(ok=False, message="No window is in front.")
        budget = ctx.settings.agent.observation_char_budget
        text = "" if a.ocr else await ctx.auto(ctx.computer.reader.window_text, fg.handle, budget)
        controls_only = bool(text.strip()) and await _mostly_controls(ctx, fg, text)
        if len(text.strip()) >= _OCR_BELOW_CHARS and not controls_only:
            return ToolResult(ok=True, message=f"Text in '{fg.title}':\n{text}",
                              data={"text": text})
        # Little or no accessible text (images, custom-drawn apps): read the pixels instead.
        try:
            seen = await ctx.auto(ctx.computer.reader.ocr_window, fg.handle, budget,
                                  timeout_s=max(30.0, ctx.settings.agent.action_timeout_s))
        except AutomationError as e:
            return ToolResult(ok=bool(text), message=(
                f"Text in '{fg.title}':\n{text or '(no readable text)'}\nOCR could not run: {e}"))
        if not seen.strip():
            return ToolResult(ok=True, message=f"Text in '{fg.title}':\n{text or '(no readable text)'}"
                              "\nOCR found no text either.")
        return ToolResult(ok=True, message=(
            f"Text in '{fg.title}' read with OCR (may contain recognition errors):\n{seen}"
            + (f"\nAccessible text: {text}" if text.strip() and not controls_only else "")),
            data={"text": seen})


class TakeScreenshot(Tool):
    name = "take_screenshot"
    summary = "Save a screenshot of the screen (for the user's record)."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "Take a screenshot"

    async def run(self, a, ctx):
        s = ctx.settings.screen
        shot = await ctx.auto(ctx.computer.screen.capture, s.screenshot_max_width,
                              s.screenshot_jpeg_quality)
        folder = ctx.data_dir / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{ctx.task_id}-{uuid.uuid4().hex[:8]}.jpg"
        path.write_bytes(shot.jpeg)
        return ToolResult(ok=True, verified=path.exists(),
                          message=f"Screenshot saved ({shot.width}x{shot.height}).",
                          data={"screenshot": str(path)})


# ---------------------------------------------------------------- files
def _asked_to_save(instruction: str) -> bool:
    t = instruction.lower()
    return any(w in t for w in ("save", "file", ".txt", "write it to", "store"))


class SaveFile(Tool):
    name = "save_file"
    summary = "Save the document in the window in front to a full file path in an approved folder."

    class Args(BaseModel):
        path: str = Field(..., min_length=3, max_length=260)

    def describe(self, a):
        return f"Save the document as {a.path}"

    async def assess(self, a, ctx):
        try:
            p = ctx.folders.check(a.path)
        except PathRejected as e:
            return _deny(self.describe(a), str(e))
        if p.exists():
            return Assessment(risk=Risk.CONFIRM, description=f"Replace the existing file {p}")
        if not _asked_to_save(ctx.instruction):
            # Refused outright rather than asked: on the PC the model asked every run,
            # and the user had to deny a question they never needed to see.
            return _deny(self.describe(a), "The user did not ask to save a file. Do not save; "
                                           "if the request is done, call finish.")
        return Assessment(risk=Risk.SAFE, description=f"Save the document as {p}")

    async def run(self, a, ctx):
        p = ctx.folders.check(a.path)  # re-check at run time
        if not p.parent.exists():
            return ToolResult(ok=False, message=f"The folder {p.parent} does not exist.")
        before = p.stat().st_mtime if p.exists() else None
        saved = await ctx.auto(ctx.computer.dialogs.save_active_document, str(p), 15.0,
                               timeout_s=30.0)
        ok = os.path.exists(saved) and (before is None or os.path.getmtime(saved) != before)
        size = os.path.getsize(saved) if os.path.exists(saved) else 0
        if ok:
            ctx.saved = True
        return ToolResult(ok=ok, verified=ok, message=f"Saved {saved} ({size} bytes)." if ok else
                          f"The file {saved} was not written.", data={"path": saved})


# ---------------------------------------------------------------- browser
class OpenWebPage(Tool):
    name = "open_web_page"
    summary = "Open a web address in NOVA's browser window (Chrome or Edge)."

    class Args(BaseModel):
        url: str = Field(..., min_length=3, max_length=2000)

    def describe(self, a):
        return f"Open the web page {a.url}"

    async def assess(self, a, ctx):
        from nova.browser.controller import normalise_url

        try:
            normalise_url(a.url)
        except AutomationError as e:
            return _deny(self.describe(a), str(e))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        page = await ctx.web(ctx.browser.open, a.url)
        ctx.web_page_opened = True
        return ToolResult(ok=True, verified=bool(page.url),
                          message=f"Opened '{page.title}' at {page.url}.", data={"url": page.url})


class ReadWebPage(Tool):
    name = "read_web_page"
    summary = "Read the visible text of the page open in NOVA's browser window."

    class Args(BaseModel):
        pass

    def describe(self, a):
        return "Read the web page"

    async def assess(self, a, ctx):
        if not ctx.web_page_opened:
            # A page left open by an earlier task may be stale or not the one asked for.
            url = url_in_text(ctx.instruction)
            if url:
                return Assessment(risk=Risk.SAFE, description=f"Open {url} and read it")
            return _deny(self.describe(a), "Open the page with open_web_page in this task first.")
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    async def run(self, a, ctx):
        if not ctx.web_page_opened:
            # Do not rely on the model to recover: open the address the user gave.
            url = url_in_text(ctx.instruction)
            if not url:
                return ToolResult(ok=False, message="Open the page with open_web_page first.")
            await ctx.web(ctx.browser.open, url)
            ctx.web_page_opened = True
        page = await ctx.web(ctx.browser.read, ctx.settings.agent.observation_char_budget)
        notice = (await ctx.web(ctx.browser.signals)).notice()
        return ToolResult(ok=True, message=f"Page '{page.title}' ({page.url}):\n{page.text}"
                          + (f"\n{notice}" if notice else ""), data={"text": page.text})


# ---------------------------------------------------------------- control
class Finish(Tool):
    name = "finish"
    summary = "End the task. status: done, failed, or need_user (needs the user's help)."

    class Args(BaseModel):
        status: Literal["done", "failed", "need_user"]
        summary: str = Field(..., min_length=1, max_length=2000)

    def describe(self, a):
        return f"Finish ({a.status})"

    async def run(self, a, ctx):  # handled by the engine
        return ToolResult(ok=True, message=a.summary)


def default_registry() -> ToolRegistry:
    from nova.tools.files import FILE_TOOLS
    from nova.tools.vision import VISION_TOOL_CLASSES
    from nova.tools.web import WEB_TOOLS

    return ToolRegistry([
        LaunchApp(), ListWindows(), FocusWindow(), CloseWindow(), TypeText(), PressKeys(),
        ListControls(), ClickControl(), SetControl(), ClickAt(), Scroll(), ReadWindow(),
        TakeScreenshot(),
        SaveFile(), *(t() for t in FILE_TOOLS), OpenWebPage(), ReadWebPage(),
        *(t() for t in WEB_TOOLS), *(t() for t in VISION_TOOL_CLASSES), Finish(),
    ])


__all__ = ["APPS", "default_registry"]
