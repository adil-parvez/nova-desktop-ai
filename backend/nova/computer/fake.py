"""In-memory computer used for tests and for running NOVA on non-Windows dev machines.

It simulates just enough of Windows for the agent loop to be tested end to end:
launching apps opens windows, typing goes to the focused window, Ctrl+S in Notepad
opens a Save As dialog, and saving writes a real file to disk.
"""

from __future__ import annotations

import io
import itertools
import threading
from dataclasses import dataclass, field
from pathlib import Path

from nova.computer.apps import APPS, window_matches
from nova.computer.base import (
    AutomationError,
    Cancelled,
    ComputerBackend,
    Rect,
    Screenshot,
    UIElement,
    WindowInfo,
)


@dataclass
class FakeWindow:
    handle: int
    app: str
    title: str
    class_name: str = ""
    text: str = ""
    saved_path: str | None = None
    elements: list[UIElement] = field(default_factory=list)
    calc_display: str = "0"
    ocr_text: str = ""  # what OCR "sees" in windows without readable text


class FakeComputer:
    def __init__(self, *, unresponsive_apps: set[str] | None = None, launch_fails: set[str] = (),  # type: ignore[assignment]
                 already_open: dict[str, str] | None = None):
        self.windows: list[FakeWindow] = []
        self.focused: int | None = None
        self._ids = itertools.count(1000)
        self.lock = threading.RLock()
        self.unresponsive_apps = unresponsive_apps or set()
        self.launch_fails = set(launch_fails)
        self.log: list[str] = []
        # Apps the "user" already has open and that reuse their window (like Chrome).
        for app, title in (already_open or {}).items():
            self.windows.append(FakeWindow(handle=next(self._ids), app=app, title=title))
            self.focused = self.windows[-1].handle

    # ---- helpers ----
    def _win(self, handle: int) -> FakeWindow:
        for w in self.windows:
            if w.handle == handle:
                return w
        raise AutomationError(f"Window {handle} no longer exists.")

    def _info(self, w: FakeWindow) -> WindowInfo:
        return WindowInfo(handle=w.handle, title=w.title, process=f"{w.app}.exe",
                          class_name=w.class_name, focused=w.handle == self.focused)

    def focused_window(self) -> FakeWindow | None:
        return next((w for w in self.windows if w.handle == self.focused), None)

    # ---- AppController ----
    def launch(self, app: str, timeout_s: float) -> WindowInfo:
        with self.lock:
            self.log.append(f"launch {app}")
            if app in self.launch_fails:
                raise AutomationError(f"{app} did not open a window within {timeout_s:.0f} s.")
            spec = APPS[app]
            existing = next((w for w in self.windows if w.app == app and app == "chrome"), None)
            if existing is not None:  # single-instance: returns the user's window
                self.focused = existing.handle
                return self._info(existing).model_copy(update={"nova_opened": False})
            title = {"notepad": "Untitled - Notepad", "chrome": "New Tab - Google Chrome",
                     "edge": "New tab - Microsoft Edge", "explorer": "Home - File Explorer"}.get(
                         app, spec.display)
            w = FakeWindow(handle=next(self._ids), app=app, title=title,
                           class_name="CabinetWClass" if app == "explorer" else "")
            if app == "calculator":
                w.elements = [UIElement(name=n, control_type="Button",
                                        rect=Rect(left=i * 50, top=300, right=i * 50 + 40, bottom=340))
                              for i, n in enumerate(
                                  ["One", "Two", "Three", "Plus", "Minus", "Multiply by", "Equals",
                                   "Clear"])]
            self.windows.append(w)
            self.focused = w.handle
            return self._info(w).model_copy(update={"nova_opened": True})

    def list_windows(self) -> list[WindowInfo]:
        with self.lock:
            return [self._info(w) for w in self.windows]

    def foreground(self) -> WindowInfo | None:
        with self.lock:
            w = self.focused_window()
            return self._info(w) if w else None

    def focus(self, title_contains: str) -> WindowInfo:
        with self.lock:
            for w in reversed(self.windows):
                if window_matches(w.title, f"{w.app}.exe", title_contains):
                    self.focused = w.handle
                    return self._info(w)
            raise AutomationError(f"No open window title or app name contains '{title_contains}'.")

    def close(self, handle: int) -> None:
        with self.lock:
            self.windows = [w for w in self.windows if w.handle != handle]
            if self.focused == handle:
                self.focused = self.windows[-1].handle if self.windows else None

    # ---- InputController ----
    def type_text(self, text: str, cancel: threading.Event) -> None:
        with self.lock:
            w = self.focused_window()
            if w is None:
                raise AutomationError("No window is focused.")
            if w.app in self.unresponsive_apps:
                raise AutomationError(f"{w.title} is not responding.")
            for ch in text:
                if cancel.is_set():
                    raise Cancelled()
                w.text += ch
            if w.app == "notepad" and not w.title.startswith("*"):
                w.title = "*" + w.title

    def press_keys(self, keys: list[str]) -> None:
        with self.lock:
            combo = "+".join(k.lower() for k in keys)
            self.log.append(f"keys {combo}")
            w = self.focused_window()
            if w is None:
                raise AutomationError("No window is focused.")
            if combo == "ctrl+s" and w.app == "notepad" and w.saved_path is None:
                d = FakeWindow(handle=next(self._ids), app="notepad", title="Save As",
                               class_name="#32770")
                d.elements = [UIElement(name="File name:", control_type="Edit")]
                self.windows.append(d)
                self.focused = d.handle
            elif combo == "ctrl+a":
                pass
            elif combo == "alt+f4":
                self.close(w.handle)

    def click_at(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        with self.lock:
            self.log.append(f"click {x},{y} {button}{' double' if double else ''}")
            w = self.focused_window()
            el = self.element_at(x, y)
            if w is not None and el is not None and el.name:
                self.log.append(f"clicked {el.name}")
                if w.app == "calculator":
                    self._calc_press(w, el.name)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        with self.lock:
            self.log.append(f"scroll {clicks}")

    # ---- ScreenReader ----
    def window_text(self, handle: int, char_budget: int) -> str:
        with self.lock:
            w = self._win(handle)
            if w.app == "calculator":
                return f"Display is {w.calc_display}"[:char_budget]
            return w.text[:char_budget]

    def list_elements(self, handle: int, limit: int) -> list[UIElement]:
        with self.lock:
            return self._win(handle).elements[:limit]

    def click_element(self, handle: int, name: str, control_type: str | None) -> UIElement:
        with self.lock:
            w = self._win(handle)
            for el in w.elements:
                if el.name.lower() == name.lower() and (control_type is None or
                                                       el.control_type.lower() == control_type.lower()):
                    self.log.append(f"click_element {el.name}")
                    if w.app == "calculator":
                        self._calc_press(w, el.name)
                    return el
            raise AutomationError(f"No '{name}' control found in {w.title}.")

    def _calc_press(self, w: FakeWindow, name: str) -> None:
        digits = {"One": "1", "Two": "2", "Three": "3"}
        ops = {"Plus": "+", "Minus": "-", "Multiply by": "*"}
        expr = getattr(w, "_expr", "")
        if name in digits:
            expr += digits[name]
            w.calc_display = digits[name]
        elif name in ops:
            expr += ops[name]
        elif name == "Equals":
            w.calc_display = str(eval(expr, {"__builtins__": {}}))
            expr = ""
        elif name == "Clear":
            expr, w.calc_display = "", "0"
        w._expr = expr  # type: ignore[attr-defined]

    def set_edit_text(self, handle: int, name: str | None, text: str) -> None:
        raise AutomationError("Not supported in the fake computer.")

    def set_element_state(self, handle: int, name: str, action: str,
                          control_type: str | None) -> UIElement:
        with self.lock:
            w = self._win(handle)
            for i, el in enumerate(w.elements):
                if el.name.lower() != name.lower():
                    continue
                field, value = {"toggle": ("toggled", not el.toggled), "expand": ("expanded", True),
                                "collapse": ("expanded", False), "select": ("selected", True)}[action]
                if getattr(el, field) is None:
                    raise AutomationError(f"'{el.name}' cannot be {action}d.")
                w.elements[i] = el.model_copy(update={field: value})
                self.log.append(f"{action} {el.name}")
                return w.elements[i]
            raise AutomationError(f"No '{name}' control found in {w.title}.")

    def ocr_window(self, handle: int, char_budget: int) -> str:
        with self.lock:
            return self._win(handle).ocr_text[:char_budget]

    def element_at(self, x: int, y: int) -> UIElement | None:
        with self.lock:
            w = self.focused_window()
            for el in (w.elements if w else []):
                r = el.rect
                if r and r.left <= x < r.right and r.top <= y < r.bottom:
                    return el
            return None

    def window_rect(self, handle: int) -> Rect:
        i = next(i for i, w in enumerate(self.windows) if w.handle == handle)
        return Rect(left=100 + i * 40, top=100 + i * 40, right=900 + i * 40, bottom=700 + i * 40)

    # ---- ScreenCapture ----
    def capture(self, max_width: int, jpeg_quality: int) -> Screenshot:
        from PIL import Image, ImageDraw

        with self.lock:
            img = Image.new("RGB", (1920, 1080), (30, 30, 40))
            d = ImageDraw.Draw(img)
            for i, w in enumerate(self.windows):
                d.rectangle([100 + i * 40, 100 + i * 40, 900 + i * 40, 700 + i * 40],
                            outline=(200, 200, 255) if w.handle == self.focused else (90, 90, 90))
                d.text((110 + i * 40, 110 + i * 40), w.title, fill=(255, 255, 255))
                d.text((110 + i * 40, 140 + i * 40), w.text[:200], fill=(220, 220, 220))
            ratio = min(1.0, max_width / img.width)
            if ratio < 1:
                img = img.resize((int(img.width * ratio), int(img.height * ratio)))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=jpeg_quality)
            return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                              original_width=1920, original_height=1080)

    def capture_window(self, handle: int, max_width: int, jpeg_quality: int) -> Screenshot:
        from PIL import Image

        with self.lock:
            self._win(handle)
            r = self.window_rect(handle)
            full = self.capture(1920, 90)
            img = Image.open(io.BytesIO(full.jpeg)).crop((r.left, r.top, r.right, r.bottom))
            ow, oh = img.size
            if ow > max_width:
                img = img.resize((max_width, int(oh * max_width / ow)))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=jpeg_quality)
            return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                              original_width=ow, original_height=oh, left=r.left, top=r.top)

    # ---- FileDialogs ----
    def save_active_document(self, path: str, timeout_s: float) -> str:
        with self.lock:
            w = self.focused_window()
            if w is None:
                raise AutomationError("No window is focused.")
            doc = w
            if w.class_name != "#32770":
                if w.app != "notepad":
                    raise AutomationError(f"Saving is not supported for {w.title}.")
                if w.saved_path is None:
                    self.press_keys(["ctrl", "s"])
            dialog = self.focused_window()
            if dialog and dialog.class_name == "#32770":
                self.close(dialog.handle)
                doc = self.focused_window()
            if doc is None:
                raise AutomationError("The document window disappeared.")
            target = Path(path)
            target.write_text(doc.text, encoding="utf-8")
            doc.saved_path = str(target)
            doc.title = f"{target.name} - Notepad"
            return str(target)


def fake_backend(**kw) -> tuple[ComputerBackend, FakeComputer]:
    fc = FakeComputer(**kw)
    return ComputerBackend(apps=fc, input=fc, reader=fc, screen=fc, dialogs=fc, name="fake"), fc
