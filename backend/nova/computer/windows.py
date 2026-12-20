"""Windows implementation: UI Automation via pywinauto, input via SendInput, screenshots via mss.

NOT TESTED in the Linux development container. It is exercised by the Windows CI
job and the manual acceptance tests in docs/TESTING.md. Every method runs on the
single automation thread (see runner.py), which initialises COM.
"""

from __future__ import annotations

import ctypes
import io
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from nova.computer.apps import APPS, is_blank_document, window_matches
from nova.computer.base import (
    AutomationError,
    Cancelled,
    ComputerBackend,
    Rect,
    Screenshot,
    UIElement,
    WindowInfo,
    is_file_dialog,
)

# Keys the model may use, mapped to pywinauto send_keys syntax.
_MODIFIERS = {"ctrl": "^", "control": "^", "shift": "+", "alt": "%"}
_NAMED = {
    "enter": "{ENTER}", "return": "{ENTER}", "tab": "{TAB}", "esc": "{ESC}", "escape": "{ESC}",
    "backspace": "{BACKSPACE}", "delete": "{DELETE}", "del": "{DELETE}", "home": "{HOME}",
    "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}", "up": "{UP}", "down": "{DOWN}",
    "left": "{LEFT}", "right": "{RIGHT}", "space": "{SPACE}", "win": "{VK_LWIN}",
    **{f"f{i}": f"{{F{i}}}" for i in range(1, 13)},
}
_SEND_KEYS_SPECIAL = re.compile(r"([{}+^%~()\[\]])")


def _escape_text(text: str) -> str:
    return _SEND_KEYS_SPECIAL.sub(r"{\1}", text)


def keys_to_send_keys(keys: list[str]) -> str:
    mods, main = "", []
    for k in keys:
        kl = k.strip().lower()
        if kl in _MODIFIERS:
            mods += _MODIFIERS[kl]
        elif kl in _NAMED:
            main.append(_NAMED[kl])
        elif len(kl) == 1:
            main.append(_escape_text(kl))
        else:
            raise AutomationError(f"Unknown key '{k}'.")
    if "{VK_LWIN}" in main:
        # The Windows key is sent as down/up around the other keys.
        rest = "".join(m for m in main if m != "{VK_LWIN}")
        return "{VK_LWIN down}" + mods + rest + "{VK_LWIN up}"
    if not main:
        raise AutomationError("A shortcut needs at least one non-modifier key.")
    return mods + ("(" + "".join(main) + ")" if mods and len(main) > 1 else "".join(main))


# Different Windows versions name the same control differently, e.g. the modern
# Calculator says "Two"/"Plus" and the classic one (Windows Server) says "2"/"Add".
_SYNONYM_GROUPS = [
    {"zero", "0"}, {"one", "1"}, {"two", "2"}, {"three", "3"}, {"four", "4"}, {"five", "5"},
    {"six", "6"}, {"seven", "7"}, {"eight", "8"}, {"nine", "9"},
    {"plus", "add", "+"}, {"minus", "subtract", "-"}, {"multiply by", "multiply", "times", "*", "x"},
    {"divide by", "divide", "/"}, {"equals", "=", "equal"}, {"clear", "c"},
]


def control_synonyms(name: str) -> set[str]:
    n = name.strip().lower()
    for group in _SYNONYM_GROUPS:
        if n in group:
            return set(group)
    return {n}


def _send_unicode(chunk: str) -> None:
    import ctypes.wintypes as wt

    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, INPUT_KEYBOARD = 0x0002, 0x0004, 1
    VK_RETURN, VK_TAB = 0x0D, 0x09
    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _U)]

    events: list[INPUT] = []
    for ch in chunk:
        if ch in "\n\t":
            vk = VK_RETURN if ch == "\n" else VK_TAB
            for flags in (0, KEYEVENTF_KEYUP):
                events.append(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(vk, 0, flags, 0, 0))))
            continue
        units = ch.encode("utf-16-le")
        for j in range(0, len(units), 2):  # surrogate pairs become two events
            code = int.from_bytes(units[j:j + 2], "little")
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                events.append(INPUT(INPUT_KEYBOARD, _U(ki=KEYBDINPUT(0, code, flags, 0, 0))))
    arr = (INPUT * len(events))(*events)
    sent = ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
    if sent != len(events):
        raise AutomationError("Windows blocked the typing (the window may belong to an admin app).")


_BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}


def _process_path(pid: int) -> str:
    try:
        import psutil

        return psutil.Process(pid).exe()
    except Exception:  # noqa: BLE001
        return ""


def _editor_value(editor) -> str | None:
    try:
        return editor.iface_value.CurrentValue or ""
    except Exception:  # noqa: BLE001
        return None


def _all_selected(editor, value: str) -> bool:
    try:
        sel = editor.iface_text.GetSelection()
        if sel.Length != 1:
            return False
        return _same_text(sel.GetElement(0).GetText(-1), value)
    except Exception:  # noqa: BLE001
        return False


def _same_text(seen: str | None, wanted: str) -> bool:
    if seen is None:
        return False

    def norm(t: str) -> str:
        return t.replace("\r\n", "\n").replace("\r", "\n").strip()

    return norm(seen) == norm(wanted)


def _caret_at_end(editor) -> bool:
    """True when nothing is selected and the caret is after the last character."""
    try:
        tp = editor.iface_text
        sel = tp.GetSelection()
        if sel.Length != 1:
            return False
        rng, doc = sel.GetElement(0), tp.DocumentRange
        # TextPatternRangeEndpoint: Start = 0, End = 1.
        return rng.CompareEndpoints(0, doc, 1) == 0 and rng.CompareEndpoints(1, doc, 1) == 0
    except Exception:  # noqa: BLE001
        return False


def _caret_to_end(editor) -> None:
    """Put the caret after the last character, so further typing appends.

    Uses the text pattern (an empty selection at the end of the document); key presses
    were unreliable here: on Windows 11 Notepad a ctrl+end sent with keybd_event left the
    caret at the end of the first line, so the next text landed in the wrong place.
    """
    try:
        tp = editor.iface_text
        rng = tp.DocumentRange
        rng.MoveEndpointByRange(0, rng, 1)  # Start := End  (TextPatternRangeEndpoint)
        rng.Select()
        sel = tp.GetSelection()
        doc = tp.DocumentRange
        if sel.Length == 1 and sel.GetElement(0).CompareEndpoints(0, doc, 1) == 0:
            return  # caret confirmed at the end
    except Exception:  # noqa: BLE001
        pass
    from pywinauto.keyboard import send_keys

    send_keys("^{END}")


_LISTED_CONTROLS = ("Button", "Edit", "MenuItem", "TabItem", "Hyperlink", "CheckBox",
                    "RadioButton", "ComboBox", "ListItem", "TreeItem", "SplitButton", "DataItem",
                    "Slider")


_CLICKABLE = {"Button", "Hyperlink", "MenuItem", "TabItem", "ListItem", "CheckBox",
              "RadioButton", "SplitButton", "ComboBox", "TreeItem", "Edit"}


def _element_model(el) -> UIElement:
    """A control with the states its UI Automation patterns report (each one optional)."""
    ei = el.element_info
    r = ei.rectangle
    m = UIElement(name=ei.name or "", control_type=ei.control_type or "",
                  automation_id=ei.automation_id or "",
                  rect=Rect(left=r.left, top=r.top, right=r.right, bottom=r.bottom),
                  enabled=bool(ei.enabled))
    try:
        m.toggled = {0: False, 1: True}.get(int(el.iface_toggle.CurrentToggleState))
    except Exception:  # noqa: BLE001
        pass
    try:
        state = int(el.iface_expand_collapse.CurrentExpandCollapseState)
        m.expanded = {0: False, 1: True, 2: True}.get(state)  # 3 = leaf, no state
    except Exception:  # noqa: BLE001
        pass
    try:
        m.selected = bool(el.iface_selection_item.CurrentIsSelected)
    except Exception:  # noqa: BLE001
        pass
    if ei.control_type in ("Edit", "ComboBox", "Slider"):
        try:
            m.value = str(el.iface_value.CurrentValue)
        except Exception:  # noqa: BLE001
            pass
    return m


def _scroll_into_view(el) -> None:
    try:
        el.iface_scroll_item.ScrollIntoView()
    except Exception:  # noqa: BLE001
        pass


def _ocr_image(img) -> str:
    """OCR a PIL image with Windows.Media.Ocr in the user's display languages."""
    import asyncio

    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise AutomationError("Windows has no text recognition language installed "
                              "(Settings > Time & language > Language).")
    limit = int(OcrEngine.max_image_dimension)
    # Small text reads better enlarged; stay within the engine's size limit.
    scale = 2.0 if max(img.size) * 2 <= limit and img.width < 1600 else 1.0
    if max(img.size) * scale > limit:
        scale = limit / max(img.size)
    if scale != 1.0:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    bgra = img.convert("RGBA").tobytes("raw", "BGRA")
    writer = DataWriter()
    writer.write_bytes(bgra)
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8,
                                                    img.width, img.height)

    async def recognise():
        return await engine.recognize_async(bitmap)

    result = asyncio.run(recognise())
    return "\n".join(line.text for line in result.lines).strip()


def _set_dpi_aware() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _app_path(exe: str) -> str | None:
    """Resolve an executable through the registry 'App Paths' key, then PATH."""
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                val, _ = winreg.QueryValueEx(k, None)
                if val and Path(val.strip('"')).exists():
                    return val.strip('"')
        except OSError:
            continue
    return shutil.which(exe)


class WindowsComputer:
    def __init__(self):
        _set_dpi_aware()
        from pywinauto import Desktop  # imported lazily: Windows only

        self._desktop = Desktop(backend="uia")
        self._win32 = Desktop(backend="win32")

    # ---- helpers ----
    def _wrapper(self, handle: int):
        try:
            return self._desktop.window(handle=handle).wrapper_object()
        except Exception as e:
            raise AutomationError(f"Window {handle} is no longer available.") from e

    def _info(self, w, fg: int | None) -> WindowInfo:
        ei = w.element_info
        proc = ""
        try:
            import psutil

            proc = psutil.Process(ei.process_id).name()
        except Exception:  # noqa: BLE001
            pass
        return WindowInfo(handle=ei.handle or 0, title=ei.name or "", process=proc,
                          class_name=ei.class_name or "", focused=(ei.handle == fg))

    @staticmethod
    def _fg_handle() -> int | None:
        h = ctypes.windll.user32.GetForegroundWindow()
        return int(h) if h else None

    # ---- AppController ----
    def list_windows(self) -> list[WindowInfo]:
        fg = self._fg_handle()
        out = []
        for w in self._desktop.windows(visible_only=True):
            ei = w.element_info
            if not ei.name or not ei.handle:
                continue
            out.append(self._info(w, fg))
        return out

    def foreground(self) -> WindowInfo | None:
        fg = self._fg_handle()
        if not fg:
            return None
        try:
            return self._info(self._desktop.window(handle=fg).wrapper_object(), fg)
        except Exception:  # noqa: BLE001
            return None

    def launch(self, app: str, timeout_s: float) -> WindowInfo:
        spec = APPS[app]
        before = {w.handle for w in self.list_windows()}
        exe = next((p for p in (_app_path(e) for e in spec.executables) if p), None)
        if exe is None:
            raise AutomationError(f"{spec.display} does not seem to be installed.")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([exe, *spec.launch_args], close_fds=True, creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        start = time.monotonic()
        deadline = start + timeout_s
        new_window = None
        existing = None
        while time.monotonic() < deadline:
            for w in self.list_windows():
                if spec.matches(w.title, w.class_name):
                    if w.handle not in before:
                        new_window = w
                        break
                    existing = existing or w
            if new_window:
                break
            # A single-instance app that was already open will not make a new window;
            # do not wait the full timeout for one.
            if existing and time.monotonic() - start > 5:
                break
            time.sleep(0.3)
        candidate = new_window or existing
        if candidate is None:
            raise AutomationError(f"{spec.display} did not open a window within {timeout_s:.0f} s.")
        info = self.focus_handle(candidate.handle)
        owned = new_window is not None
        if spec.new_document_keys and (not owned or not is_blank_document(info.title)):
            # The app reused a window that may hold the user's documents (Windows 11
            # Notepad adds tabs to an open window and restores old ones). Always open a
            # new blank document, even if the current one looks blank: an unsaved
            # "Untitled" tab can be the user's own note.
            from pywinauto.keyboard import send_keys

            old_title = info.title
            send_keys(keys_to_send_keys(list(spec.new_document_keys)))
            end = time.monotonic() + 5
            ok = False
            while time.monotonic() < end:
                time.sleep(0.3)
                fg = self.foreground()
                if fg and fg.handle == candidate.handle and is_blank_document(fg.title) and \
                        not self._document_text(candidate.handle).strip():
                    info, ok = fg, True
                    break
            if not ok:
                raise AutomationError(
                    f"{spec.display} opened an existing document ('{old_title}') and NOVA could "
                    "not open a new blank one, so it stopped to protect your file.")
            owned = True  # NOVA created this blank document
        return info.model_copy(update={"nova_opened": owned})

    def focus_handle(self, handle: int) -> WindowInfo:
        w = self._wrapper(handle)
        try:
            if w.is_minimized():
                w.restore()
            w.set_focus()
        except Exception as e:
            raise AutomationError(f"Could not bring '{w.element_info.name}' to the front: {e}") from e
        time.sleep(0.2)
        return self._info(w, self._fg_handle())

    def focus(self, title_contains: str) -> WindowInfo:
        for w in self.list_windows():
            if window_matches(w.title, w.process, title_contains):
                return self.focus_handle(w.handle)
        raise AutomationError(f"No open window title or app name contains '{title_contains}'.")

    def close(self, handle: int) -> None:
        self._wrapper(handle).close()

    # ---- InputController ----
    def type_text(self, text: str, cancel: threading.Event) -> None:
        # Measured on a real PC while the model was running: Unicode SendInput batches of
        # 5-20 letters were garbled in 16 of 21 attempts ("NOVA test note" became
        # "NOVA eeeeeeeee"), because letters arrived faster than Notepad handled them.
        # Setting the text through UI Automation and one-letter-at-a-time typing were
        # exact every time. So: when the focused editor is empty (or all its text is
        # selected, so typing would replace it anyway) set the text directly and check it,
        # correcting it ourselves if needed. When the caret is at the end of existing text,
        # set old + new text the same way. Otherwise type one letter at a time.
        text = text.replace("\r\n", "\n")
        if cancel.is_set():
            raise Cancelled()
        editor = self._focused_editor()
        if editor is not None:
            before = _editor_value(editor)
            if before is not None and (not before.strip() or _all_selected(editor, before)):
                for attempt in ("set", "keys", "set"):
                    if cancel.is_set():
                        raise Cancelled()
                    try:
                        if attempt == "set":
                            editor.iface_value.SetValue(text.replace("\n", "\r\n"))
                        else:
                            editor.iface_value.SetValue("")
                            self._type_letters(text, cancel)
                    except Cancelled:
                        raise
                    except Exception:  # noqa: BLE001
                        continue
                    time.sleep(0.2)
                    if _same_text(_editor_value(editor), text):
                        _caret_to_end(editor)
                        return
                raise AutomationError("The text could not be entered correctly in this window.")
            if before is not None and _caret_at_end(editor):
                # Adding to existing text: set the old text plus the new text in one go.
                # Exact, and Notepad's autocorrect (which turned "harbour" into "harbor"
                # on a real PC) does not touch it. If the result is wrong, the old text is
                # put back before anything else happens, so nothing is ever lost.
                old = before.replace("\r\n", "\n")
                wanted = old + text
                try:
                    editor.iface_value.SetValue(wanted.replace("\n", "\r\n"))
                    time.sleep(0.2)
                    if _same_text(_editor_value(editor), wanted):
                        _caret_to_end(editor)
                        return
                    editor.iface_value.SetValue(before)
                    time.sleep(0.2)
                except Exception:  # noqa: BLE001
                    pass
                if not _same_text(_editor_value(editor), old):
                    raise AutomationError("The text in this window changed unexpectedly while "
                                          "typing. Check it before doing anything else.")
                _caret_to_end(editor)
        self._type_letters(text, cancel)

    def _type_letters(self, text: str, cancel: threading.Event) -> None:
        for ch in text:
            if cancel.is_set():
                raise Cancelled()
            _send_unicode(ch)
            time.sleep(0.02)

    def _focused_editor(self):
        """The focused text editor of the foreground window, if it can be set directly.

        Only Document/Edit controls in non-browser windows: web pages often ignore
        values set through UI Automation, so browsers always get real key presses.
        """
        try:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_defines import IUIA
            from pywinauto.uia_element_info import UIAElementInfo

            el = UIAWrapper(UIAElementInfo(IUIA().iuia.GetFocusedElement()))
            if el.element_info.control_type not in ("Document", "Edit"):
                return None
            top = el.top_level_parent()
            if top.handle != ctypes.windll.user32.GetForegroundWindow():
                return None
            exe = os.path.basename(_process_path(top.element_info.process_id) or "").lower()
            if exe in _BROWSER_EXES:
                return None
            if el.iface_value.CurrentIsReadOnly:
                return None
            return el
        except Exception:  # noqa: BLE001
            return None

    def press_keys(self, keys: list[str]) -> None:
        from pywinauto.keyboard import send_keys

        send_keys(keys_to_send_keys(keys), pause=0.03)

    def click_at(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        from pywinauto import mouse

        (mouse.double_click if double else mouse.click)(button=button, coords=(x, y))

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        from pywinauto import mouse

        if x is None or y is None:
            import ctypes.wintypes

            pt = ctypes.wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            x, y = pt.x, pt.y
        mouse.scroll(coords=(x, y), wheel_dist=clicks)

    def _document_text(self, handle: int) -> str:
        """Text of the main editing area only (not buttons, menus or tab names)."""
        w = self._wrapper(handle)
        for ct in ("Document", "Edit"):
            for el in w.descendants(control_type=ct):
                try:
                    if not el.is_visible():
                        continue
                    return el.iface_value.CurrentValue or ""
                except Exception:  # noqa: BLE001
                    try:
                        return el.window_text() or ""
                    except Exception:  # noqa: BLE001
                        continue
        return ""

    # ---- ScreenReader ----
    def window_text(self, handle: int, char_budget: int) -> str:
        w = self._wrapper(handle)
        parts: list[str] = []
        used = 0
        try:
            descendants = w.descendants()
        except Exception as e:
            raise AutomationError(f"Could not read the window: {e}") from e
        for el in descendants:
            ct = el.element_info.control_type
            if ct not in ("Edit", "Document", "Text", "Hyperlink", "ListItem", "Button"):
                continue
            txt = ""
            if ct in ("Edit", "Document"):
                try:
                    txt = el.iface_value.CurrentValue
                except Exception:  # noqa: BLE001
                    try:
                        txt = el.window_text()
                    except Exception:  # noqa: BLE001
                        txt = ""
            else:
                txt = el.element_info.name or ""
            txt = (txt or "").strip()
            if not txt:
                continue
            line = f"[{ct}] {txt}"
            parts.append(line)
            used += len(line) + 1
            if used >= char_budget:
                break
        return "\n".join(parts)[:char_budget]

    def list_elements(self, handle: int, limit: int) -> list[UIElement]:
        w = self._wrapper(handle)
        out: list[UIElement] = []
        for el in w.descendants():
            ei = el.element_info
            if ei.control_type not in _LISTED_CONTROLS:
                continue
            if not ei.name:
                continue
            out.append(_element_model(el))
            if len(out) >= limit:
                break
        return out

    def set_element_state(self, handle: int, name: str, action: str,
                          control_type: str | None) -> UIElement:
        el = self._wait_for_control(handle, name, control_type)
        _scroll_into_view(el)
        try:
            if action == "toggle":
                el.iface_toggle.Toggle()
            elif action == "expand":
                el.iface_expand_collapse.Expand()
            elif action == "collapse":
                el.iface_expand_collapse.Collapse()
            elif action == "select":
                el.iface_selection_item.Select()
            else:
                raise AutomationError(f"Unknown action '{action}'.")
        except AutomationError:
            raise
        except Exception as e:  # noqa: BLE001
            raise AutomationError(f"'{el.element_info.name}' cannot be {action}d "
                                  f"({el.element_info.control_type}).") from e
        time.sleep(0.2)
        return _element_model(el)

    def ocr_window(self, handle: int, char_budget: int) -> str:
        """Read a window's pixels with Windows' built-in offline OCR (Windows.Media.Ocr).

        Used only when UI Automation gives no readable text. Nothing leaves the PC.
        """
        import mss
        from PIL import Image

        w = self._wrapper(handle)
        r = w.rectangle()
        width, height = max(1, r.right - r.left), max(1, r.bottom - r.top)
        with mss.mss() as sct:
            raw = sct.grab({"left": r.left, "top": r.top, "width": width, "height": height})
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return _ocr_image(img)[:char_budget]

    def element_at(self, x: int, y: int) -> UIElement | None:
        """The control at a screen point. The point often hits a picture or label inside a
        button, so climb a little to the clickable control around it."""
        try:
            el = self._desktop.from_point(x, y)
        except Exception:  # noqa: BLE001
            return None
        hit = el
        for _ in range(3):
            if (el.element_info.control_type or "") in _CLICKABLE:
                hit = el
                break
            try:
                parent = el.parent()
            except Exception:  # noqa: BLE001
                break
            if parent is None or (parent.element_info.control_type or "") == "Window":
                break
            el = parent
        try:
            return _element_model(hit)
        except Exception:  # noqa: BLE001
            return None

    def _find_control(self, handle: int, name: str, control_type: str | None):
        w = self._wrapper(handle)
        needles = control_synonyms(name)
        for d in w.descendants(control_type=control_type) if control_type else w.descendants():
            ei = d.element_info
            if (ei.name or "").strip().lower() in needles or \
                    (ei.automation_id or "").strip().lower() in needles:
                return w, d
        return w, None

    def _wait_for_control(self, handle: int, name: str, control_type: str | None):
        # UWP apps (Calculator) fill in their controls a moment after the window appears.
        deadline = time.monotonic() + 3.0
        w, el = self._find_control(handle, name, control_type)
        while el is None and time.monotonic() < deadline:
            time.sleep(0.3)
            w, el = self._find_control(handle, name, control_type)
        if el is None:
            raise AutomationError(f"No '{name}' control found in '{w.element_info.name}'.")
        return el

    def click_element(self, handle: int, name: str, control_type: str | None) -> UIElement:
        el = self._wait_for_control(handle, name, control_type)
        _scroll_into_view(el)
        try:
            el.invoke()
        except Exception:  # noqa: BLE001
            el.click_input()
        return _element_model(el)

    def set_edit_text(self, handle: int, name: str | None, text: str) -> None:
        w = self._wrapper(handle)
        edits = w.descendants(control_type="Edit")
        if name:
            edits = [e for e in edits if (e.element_info.name or "").lower().startswith(name.lower())]
        if not edits:
            raise AutomationError("No text box found.")
        edits[0].set_edit_text(text)

    # ---- ScreenCapture ----
    def capture(self, max_width: int, jpeg_quality: int) -> Screenshot:
        import mss
        from PIL import Image

        with mss.mss() as sct:
            mon = sct.monitors[1]  # primary monitor
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        ow, oh = img.size
        if ow > max_width:
            img = img.resize((max_width, int(oh * max_width / ow)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg_quality)
        return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                          original_width=ow, original_height=oh)

    def capture_window(self, handle: int, max_width: int, jpeg_quality: int) -> Screenshot:
        import mss
        from PIL import Image

        r = self._wrapper(handle).rectangle()
        with mss.mss() as sct:
            screen = sct.monitors[0]  # all monitors together
            left = max(r.left, screen["left"])
            top = max(r.top, screen["top"])
            right = min(r.right, screen["left"] + screen["width"])
            bottom = min(r.bottom, screen["top"] + screen["height"])
            if right - left < 8 or bottom - top < 8:
                raise AutomationError("The window is not on the screen.")
            raw = sct.grab({"left": left, "top": top, "width": right - left,
                            "height": bottom - top})
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        ow, oh = img.size
        if ow > max_width:
            img = img.resize((max_width, int(oh * max_width / ow)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg_quality)
        return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                          original_width=ow, original_height=oh, left=left, top=top)

    # ---- FileDialogs ----
    def _find_dialog(self, timeout_s: float):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            fg = self.foreground()
            if is_file_dialog(fg):
                return fg
            # Windows 11 Notepad hosts the dialog as a child; look for it by class too.
            for w in self.list_windows():
                if is_file_dialog(w):
                    return w
            time.sleep(0.2)
        return None

    def save_active_document(self, path: str, timeout_s: float) -> str:
        from pywinauto.keyboard import send_keys

        fg = self.foreground()
        if fg is None:
            raise AutomationError("No window is focused.")
        dialog = fg if is_file_dialog(fg) else None
        if dialog is None:
            # Always "Save As" (Ctrl+Shift+S), never Ctrl+S: Ctrl+S silently overwrites a
            # document that already has a file, without our folder and overwrite checks.
            # The dialog can take several seconds to open while the model is running (it
            # did not appear within 5 s on CI and on the PC). Wait longer, and press the
            # shortcut once more only if the document window is still in front.
            send_keys("^+s")
            dialog = self._find_dialog(min(timeout_s, 8.0))
            if dialog is None:
                again = self.foreground()
                if again is not None and again.handle == fg.handle:
                    send_keys("^+s")
                    dialog = self._find_dialog(min(timeout_s, 8.0))
        if dialog is None:
            raise AutomationError("The Save As dialog did not appear, so nothing was saved.")
        dlg = self._wrapper(dialog.handle)
        # The dialog window appears before its controls are ready: on a real PC the File
        # name box was missing in 3 of 5 saves when looked for at once. Wait for it, and
        # check that the path really went in before pressing Save.
        box = None
        deadline = time.monotonic() + max(8.0, min(timeout_s, 15.0))
        while time.monotonic() < deadline:
            try:
                edits = [e for e in dlg.descendants(control_type="Edit")
                         if (e.element_info.name or "").lower().startswith("file name")]
            except Exception:  # noqa: BLE001 - dialog still building
                edits = []
            if edits:
                box = edits[0]
                try:
                    box.set_edit_text(path)
                except Exception:  # noqa: BLE001
                    try:
                        box.iface_value.SetValue(path)
                    except Exception:  # noqa: BLE001
                        pass
                time.sleep(0.2)
                if _same_text(_editor_value(box), path):
                    break
            box = None
            time.sleep(0.3)
        if box is None:
            raise AutomationError("Could not find the File name box in the Save dialog, so "
                                  "nothing was saved.")
        try:
            dlg.set_focus()
        except Exception:  # noqa: BLE001
            pass
        try:
            dlg.child_window(auto_id="1", control_type="Button").invoke()  # the Save button
        except Exception:  # noqa: BLE001
            send_keys("{ENTER}")
        # If Windows asks to replace an existing file, our policy already got the user's
        # approval for overwriting, so confirm with Yes.
        time.sleep(0.5)
        for w in self.list_windows():
            if w.class_name == "#32770" and "confirm save as" in w.title.lower():
                self._wrapper(w.handle).child_window(title="Yes", control_type="Button").invoke()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if os.path.exists(path):
                return path
            time.sleep(0.2)
        raise AutomationError(f"The file was not saved to {path}.")


def windows_backend() -> ComputerBackend:
    wc = WindowsComputer()
    return ComputerBackend(apps=wc, input=wc, reader=wc, screen=wc, dialogs=wc, name="windows")
