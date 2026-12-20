"""Known applications the agent may launch, and how to recognise their windows."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AppSpec:
    key: str
    display: str
    # Executable names tried in order (resolved through Windows "App Paths" or PATH).
    executables: tuple[str, ...]
    # Regex matched against the window title (zero-width spaces removed first).
    title_pattern: str
    class_name: str | None = None
    aliases: tuple[str, ...] = ()
    # Shortcut that opens a new blank document, for apps that reopen old documents
    # on launch (Windows 11 Notepad restores previous tabs).
    new_document_keys: tuple[str, ...] = ()
    # Extra command-line arguments, e.g. ask a browser for a new window.
    launch_args: tuple[str, ...] = ()

    def matches(self, title: str, class_name: str = "") -> bool:
        if self.class_name and class_name == self.class_name:
            return True
        return re.search(self.title_pattern, clean_title(title), re.IGNORECASE) is not None


def clean_title(title: str) -> str:
    # Edge puts a zero-width space in "Microsoft\u200b Edge".
    return title.replace("\u200b", "").replace("\u200e", "")


_APP_NAMES = {"notepad": "Notepad", "calculatorapp": "Calculator", "calculator": "Calculator",
              "chrome": "Chrome", "msedge": "Edge", "explorer": "File Explorer",
              "photos": "Photos", "microsoft.photos": "Photos", "winword": "Word",
              "excel": "Excel", "powerpnt": "PowerPoint", "mspaint": "Paint",
              "applicationframehost": ""}


def app_name(process: str) -> str:
    """A friendly app name from a process name: 'Photos.exe' -> 'Photos'."""
    base = (process or "").lower().removesuffix(".exe")
    if base in _APP_NAMES:
        return _APP_NAMES[base]
    return base.removeprefix("microsoft.").replace("_", " ").title() if base else ""


def window_matches(title: str, process: str, needle: str) -> bool:
    """A window matches by part of its title or by its app's name.

    Found on a real PC: Windows 11 Photos titles a picture window just "ocr.png", so asking
    for the "Photos" window found nothing.
    """
    n = needle.strip().lower()
    if not n:
        return False
    return (n in clean_title(title).lower() or n in app_name(process).lower()
            or n in (process or "").lower().removesuffix(".exe"))


APPS: dict[str, AppSpec] = {
    a.key: a
    for a in [
        AppSpec("notepad", "Notepad", ("notepad.exe",), r"notepad$", aliases=("text editor",),
                new_document_keys=("ctrl", "n")),
        AppSpec("calculator", "Calculator", ("calc.exe",), r"^calculator$", aliases=("calc",)),
        AppSpec("chrome", "Google Chrome", ("chrome.exe",), r"google chrome$",
                aliases=("google chrome",), launch_args=("--new-window",)),
        AppSpec("edge", "Microsoft Edge", ("msedge.exe",), r"microsoft\s*edge$",
                aliases=("microsoft edge", "msedge"), launch_args=("--new-window",)),
        AppSpec("explorer", "File Explorer", ("explorer.exe",), r"file explorer$",
                class_name="CabinetWClass", aliases=("file explorer", "files")),
    ]
}


def find_app(name: str, allowed: list[str]) -> AppSpec | None:
    n = name.strip().lower().removesuffix(".exe")
    for spec in APPS.values():
        if spec.key not in allowed:
            continue
        if n == spec.key or n == spec.display.lower() or n in spec.aliases:
            return spec
        if any(n == e.removesuffix(".exe") for e in spec.executables):
            return spec
    return None


def is_blank_document(title: str) -> bool:
    """True for a new, never-saved document title such as 'Untitled - Notepad'."""
    t = clean_title(title).lstrip("*").strip().lower()
    return t.startswith("untitled")
