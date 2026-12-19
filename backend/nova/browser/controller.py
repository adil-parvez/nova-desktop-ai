"""Minimal browser control for the MVP: open a URL in a NOVA-owned browser window and
read its visible text. Form filling and clicking page elements are Phase 2.

Uses Playwright's sync API on its own thread. It drives the installed Chrome or
Edge (``channel``) with a separate NOVA profile, so the user's own browser profile,
passwords and cookies are never touched.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

from pydantic import BaseModel

from nova.computer.base import AutomationError


class PageText(BaseModel):
    url: str
    title: str
    text: str


class BrowserController(Protocol):
    def open(self, url: str) -> PageText: ...
    def read(self, char_budget: int) -> PageText: ...
    def close(self) -> None: ...


ALLOWED_SCHEMES = {"http", "https"}


def normalise_url(raw: str) -> str:
    raw = raw.strip()
    # "javascript:x" or "file:..." has a scheme; "example.com:8080" does not.
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", raw):
        raw = "https://" + raw
    u = urlparse(raw)
    if u.scheme.lower() not in ALLOWED_SCHEMES:
        raise AutomationError(f"Only http and https web addresses are allowed, not '{u.scheme}'.")
    if not u.netloc:
        raise AutomationError(f"'{raw}' is not a valid web address.")
    return raw


class PlaywrightBrowser:
    def __init__(self, profile_dir: Path, channels: tuple[str, ...] = ("chrome", "msedge")):
        self.profile_dir = profile_dir
        self.channels = channels
        self._pw = None
        self._ctx = None
        self._page = None

    def _ensure(self):
        if self._page is not None and not self._page.is_closed():
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise AutomationError("Browser support is not installed.") from e
        if self._pw is None:
            self._pw = sync_playwright().start()
        last: Exception | None = None
        for ch in self.channels:
            try:
                self._ctx = self._pw.chromium.launch_persistent_context(
                    str(self.profile_dir), channel=ch, headless=False, no_viewport=True,
                    # Playwright disables Chrome's sandbox by default; keep it on.
                    chromium_sandbox=True)
                break
            except Exception as e:  # noqa: BLE001
                last = e
        if self._ctx is None:
            raise AutomationError(f"Could not start Chrome or Edge: {last}")
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self._page

    def open(self, url: str) -> PageText:
        target = normalise_url(url)
        page = self._ensure()
        try:
            page.goto(target, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:  # noqa: BLE001
            if "closed" not in str(e).lower():
                raise AutomationError(f"Could not open {target}: {e}") from e
            self._page = self._ctx = None  # browser was closed; start a new one once
            page = self._ensure()
            page.goto(target, wait_until="domcontentloaded", timeout=30000)
        return PageText(url=page.url, title=page.title(), text="")

    def read(self, char_budget: int) -> PageText:
        if self._page is None or self._page.is_closed():
            raise AutomationError("No NOVA browser window is open. Open a web page first.")
        try:
            text = self._page.inner_text("body", timeout=10000)
        except Exception as e:  # noqa: BLE001
            if "closed" in str(e).lower():
                # The user (or a crash) closed NOVA's browser. Reset so the next
                # open_web_page starts a fresh one.
                self._page = self._ctx = None
                raise AutomationError("NOVA's browser window was closed. Open the page again "
                                      "with open_web_page.") from e
            raise AutomationError(f"Could not read the page: {e}") from e
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return PageText(url=self._page.url, title=self._page.title(),
                        text="\n".join(lines)[:char_budget])

    def close(self) -> None:
        try:
            if self._ctx is not None:
                self._ctx.close()
            if self._pw is not None:
                self._pw.stop()
        finally:
            self._ctx = self._pw = self._page = None


class FakeBrowser:
    """Serves canned pages for tests."""

    def __init__(self, pages: dict[str, PageText] | None = None):
        self.pages = pages or {}
        self.current: PageText | None = None

    def open(self, url: str) -> PageText:
        u = normalise_url(url)
        host = urlparse(u).netloc
        self.current = self.pages.get(host) or PageText(url=u, title=host, text=f"Welcome to {host}")
        return PageText(url=self.current.url, title=self.current.title, text="")

    def read(self, char_budget: int) -> PageText:
        if self.current is None:
            raise AutomationError("No NOVA browser window is open. Open a web page first.")
        return PageText(url=self.current.url, title=self.current.title,
                        text=self.current.text[:char_budget])

    def close(self) -> None:
        self.current = None
