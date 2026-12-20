"""Interfaces for controlling the computer.

The agent only talks to these interfaces. ``windows.py`` implements them with
Windows UI Automation (pywinauto), SendInput and mss; ``fake.py`` implements them
in memory so the agent can be tested on any OS.

All methods are synchronous and are run on one dedicated automation thread
(see ``runner.py``), because UI Automation / COM objects are thread-bound.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel


class WindowInfo(BaseModel):
    handle: int
    title: str
    process: str = ""
    class_name: str = ""
    focused: bool = False
    # Set by launch(): True only if NOVA opened this window (or a new blank document
    # in it). An app that was already open returns the user's window with False.
    nova_opened: bool = False


class Rect(BaseModel):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2


class UIElement(BaseModel):
    name: str
    control_type: str
    automation_id: str = ""
    rect: Rect | None = None
    enabled: bool = True
    # States read through UI Automation patterns, when the control has them.
    value: str | None = None
    toggled: bool | None = None      # check boxes, toggle buttons
    expanded: bool | None = None     # combo boxes, tree items, menus
    selected: bool | None = None     # list items, tabs, radio buttons

    def describe(self) -> str:
        bits = [f"{self.control_type} '{self.name}'"]
        if self.value:
            bits.append(f"value '{self.value[:60]}'")
        for state, on, off in ((self.toggled, "on", "off"), (self.expanded, "open", "closed"),
                               (self.selected, "selected", "")):
            if state is not None and (on if state else off):
                bits.append(on if state else off)
        if not self.enabled:
            bits.append("disabled")
        if self.rect:
            bits.append(f"at {self.rect.center}")
        return ", ".join(bits)


ControlAction = Literal["toggle", "expand", "collapse", "select"]


class Screenshot(BaseModel):
    jpeg: bytes
    width: int
    height: int
    original_width: int
    original_height: int
    # Screen position of the captured area's top left corner (a window capture).
    left: int = 0
    top: int = 0

    def to_screen(self, fx: float, fy: float) -> tuple[int, int]:
        """A point given as fractions of the picture, in screen pixels."""
        return (self.left + round(fx * self.original_width),
                self.top + round(fy * self.original_height))


class AutomationError(Exception):
    """An automation step failed; message is shown to the user and the model."""


class Cancelled(AutomationError):
    def __init__(self):
        super().__init__("Stopped by the user.")


class AppController(Protocol):
    def launch(self, app: str, timeout_s: float) -> WindowInfo: ...
    def list_windows(self) -> list[WindowInfo]: ...
    def foreground(self) -> WindowInfo | None: ...
    def focus(self, title_contains: str) -> WindowInfo: ...
    def close(self, handle: int) -> None: ...


class InputController(Protocol):
    def type_text(self, text: str, cancel: threading.Event) -> None: ...
    def press_keys(self, keys: list[str]) -> None: ...
    def click_at(self, x: int, y: int, button: str = "left", double: bool = False) -> None: ...
    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None: ...


class ScreenReader(Protocol):
    def window_text(self, handle: int, char_budget: int) -> str: ...
    def list_elements(self, handle: int, limit: int) -> list[UIElement]: ...
    def click_element(self, handle: int, name: str, control_type: str | None) -> UIElement: ...
    def set_edit_text(self, handle: int, name: str | None, text: str) -> None: ...
    def set_element_state(self, handle: int, name: str, action: ControlAction,
                          control_type: str | None) -> UIElement: ...
    def ocr_window(self, handle: int, char_budget: int) -> str: ...
    def element_at(self, x: int, y: int) -> UIElement | None:
        """The control at a screen point, as UI Automation sees it (None if nothing)."""
        ...


class ScreenCapture(Protocol):
    def capture(self, max_width: int, jpeg_quality: int) -> Screenshot: ...
    def capture_window(self, handle: int, max_width: int, jpeg_quality: int) -> Screenshot:
        """Only one window's area, for the vision model (smaller picture, more detail)."""
        ...


class FileDialogs(Protocol):
    def save_active_document(self, path: str, timeout_s: float) -> str:
        """Save the document in the foreground app to ``path`` via its Save dialog.

        Returns the final saved path. ``path`` has already been validated by the
        folder guard; implementations must not change it.
        """
        ...


@dataclass
class ComputerBackend:
    apps: AppController
    input: InputController
    reader: ScreenReader
    screen: ScreenCapture
    dialogs: FileDialogs
    name: str = "unknown"


SAVE_DIALOG_TITLES = ("save as", "save file", "save")


def is_file_dialog(w: WindowInfo | None) -> bool:
    """True when a Save/Open dialog has focus. Raw typing there is blocked by policy,
    so file paths can only be entered through the validated save tool."""
    if w is None:
        return False
    t = w.title.strip().lower()
    return w.class_name == "#32770" and (t in SAVE_DIALOG_TITLES or t in ("open", "save as"))
