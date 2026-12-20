"""NOVA's own browser: open pages, read them, and act on their parts.

Uses Playwright's sync API on its own thread. It drives the installed Chrome or
Edge (``channel``) with a separate NOVA profile, so the user's own browser profile,
passwords and cookies are never touched.

Pages are shown to the model as an accessibility snapshot in Playwright's "ai" mode:
a short outline of links, buttons and fields, each with a reference such as ``e7``.
The model acts on a part by its reference (``get_by_ref``), never by guessing pixels.
Before any action the tools read the part's details (``element``) and the page's
sensitive signals (``signals``) so the safety policy can decide.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol
from urllib.parse import quote_plus, urljoin, urlparse

from pydantic import BaseModel

from nova.computer.base import AutomationError, Screenshot


class PageText(BaseModel):
    url: str
    title: str
    text: str


class WebElement(BaseModel):
    """What the safety policy needs to know about one part of a page."""

    ref: str
    tag: str = ""
    type: str = ""           # input type, lower case
    role: str = ""
    name: str = ""           # name / aria-label / id
    label: str = ""          # text of its <label>s
    text: str = ""           # visible text or value
    placeholder: str = ""
    autocomplete: str = ""
    href: str = ""
    download: bool = False   # <a download>
    target: str = ""         # link target, e.g. _blank
    in_form: bool = False
    form_action: str = ""
    is_submit: bool = False
    editable: bool = False   # can be filled
    options: list[str] = []

    def words(self) -> str:
        return " ".join([self.name, self.label, self.text, self.placeholder,
                         self.autocomplete, self.type]).lower()


class PageSignals(BaseModel):
    """Things on the page that NOVA must leave to the user."""

    password_field: bool = False
    one_time_code: bool = False
    card_field: bool = False
    captcha: bool = False

    def notice(self) -> str:
        found = [n for n, on in (("a password field", self.password_field),
                                 ("a one-time code field", self.one_time_code),
                                 ("card payment fields", self.card_field),
                                 ("a CAPTCHA or human check", self.captcha)) if on]
        if not found:
            return ""
        return ("NOTE: this page has " + ", ".join(found) + ". NOVA never types passwords, codes "
                "or card details and never solves CAPTCHAs. If the task needs that step, call "
                "finish with status need_user and ask the user to do it in NOVA's browser.")


class FormField(BaseModel):
    label: str
    value: str = ""
    kind: str = ""          # input type or tag
    secret: bool = False    # password, card or one-time-code field: value never shown
    options: list[str] = []  # for drop-down lists

    @property
    def empty(self) -> bool:
        return not self.value.strip() and self.kind in _TEXT_KINDS

    def shown(self) -> str:
        if self.secret:
            return f"{self.label} = (hidden)"
        return f"{self.label} = " + (f"'{self.value}'" if self.value.strip() else "(empty)")


_TEXT_KINDS = {"text", "email", "tel", "url", "number", "search", "textarea", "", "input"}


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str = ""


class TabInfo(BaseModel):
    index: int
    title: str
    url: str
    current: bool


class BrowserController(Protocol):
    def open(self, url: str) -> PageText: ...
    def read(self, char_budget: int) -> PageText: ...
    def snapshot(self, char_budget: int) -> PageText: ...
    def element(self, ref: str) -> WebElement: ...
    def focused(self) -> WebElement | None: ...
    def signals(self) -> PageSignals: ...
    def search_results(self, limit: int) -> list[SearchResult]: ...
    def form_fields(self, ref: str | None) -> list[FormField]: ...
    def submit_button(self, ref: str) -> tuple[str, str] | None: ...
    def click(self, ref: str) -> PageText: ...
    def fill(self, ref: str, text: str) -> str: ...
    def choose(self, ref: str, option: str) -> str: ...
    def press(self, key: str) -> PageText: ...
    def scroll(self, direction: str) -> None: ...
    def back(self) -> PageText: ...
    def tabs(self) -> list[TabInfo]: ...
    def switch_tab(self, index: int) -> PageText: ...
    def set_download_dir(self, folder: Path | None) -> None: ...
    # Optional vision (package 3): a picture of the visible page, the part at a point of it
    # (marked so it can be clicked), and a click on that marked part.
    def screenshot(self, max_width: int, jpeg_quality: int) -> Screenshot: ...
    def element_at(self, x: int, y: int) -> WebElement | None: ...
    def click_found(self) -> PageText: ...
    def close(self) -> None: ...


ALLOWED_SCHEMES = {"http", "https"}
PAGE_KEYS = {"Enter", "Tab", "Shift+Tab", "Escape", "ArrowDown", "ArrowUp", "ArrowLeft",
             "ArrowRight", "PageDown", "PageUp", "Home", "End", "Space"}
_REF = re.compile(r"^(f\d{1,4})?e\d{1,5}$")  # "e7", or "f1e7" after a navigation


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


def search_url(template: str, query: str) -> str:
    return normalise_url(template.replace("{query}", quote_plus(query.strip())))


def check_ref(ref: str) -> str:
    ref = ref.strip()
    if not _REF.match(ref):
        raise AutomationError(f"'{ref}' is not a page part reference. Use a ref such as e7 "
                              "from list_page_parts.")
    return ref


_NOISE = re.compile(r" \[(?:active|cursor=pointer)\]")
_BARE_GENERIC = re.compile(r"^(\s*)- generic \[ref=(f\d+)?e\d+\]:?\s*$")


def compact_snapshot(snap: str, base_url: str, char_budget: int) -> str:
    """Shorten an "ai" snapshot for a small model: drop unnamed wrapper lines and noise,
    make links absolute, and cut to the budget at a line boundary."""
    out: list[str] = []
    for line in snap.splitlines():
        line = _NOISE.sub("", line)
        if _BARE_GENERIC.match(line):
            continue
        stripped = line.lstrip()
        if stripped.startswith("- /url:"):
            url = stripped[len("- /url:"):].strip()
            line = line[: len(line) - len(stripped)] + "- /url: " + urljoin(base_url, url)
        out.append(line)
    text = "\n".join(out)
    if len(text) > char_budget:
        cut = text.rfind("\n", 0, char_budget)
        text = text[: cut if cut > 0 else char_budget] + "\n- (more parts below; use scroll_web)"
    return text


_ELEMENT_JS = """e => {
  const tag = e.tagName.toLowerCase();
  const type = (e.getAttribute('type') || '').toLowerCase();
  const f = e.form || e.closest('form');
  const labels = e.labels ? Array.from(e.labels).map(l => l.innerText).join(' ') : '';
  const editable = (tag === 'input' && !['submit','button','image','reset','checkbox','radio',
                     'file','hidden','range','color'].includes(type)) || tag === 'textarea'
                   || e.isContentEditable;
  const submitBtn = (tag === 'button' && (type === '' || type === 'submit') && !!f)
                    || (tag === 'input' && (type === 'submit' || type === 'image'));
  return {
    tag, type, role: e.getAttribute('role') || '',
    name: e.getAttribute('aria-label') || e.getAttribute('name') || e.id || '',
    label: labels.slice(0, 200),
    text: ((tag === 'input' || tag === 'textarea') ? '' : (e.innerText || '')).slice(0, 200),
    placeholder: e.getAttribute('placeholder') || '',
    autocomplete: (e.getAttribute('autocomplete') || '').toLowerCase(),
    href: e.href ? String(e.href) : '',
    download: e.hasAttribute && e.hasAttribute('download'),
    target: (e.getAttribute && e.getAttribute('target')) || '',
    in_form: !!f, form_action: f ? (f.getAttribute('action') || '') : '',
    is_submit: submitBtn, editable,
    options: tag === 'select' ? Array.from(e.options).map(o => o.label || o.text) : [],
  };
}"""

_CONTROLS = ("input:not([type=hidden]), select, textarea, button, a[href], "
             "[contenteditable=''], [contenteditable='true']")
_WRAPS_ONE_CONTROL_JS = (f"e => !e.matches({_CONTROLS!r}) && "
                         f"e.querySelectorAll({_CONTROLS!r}).length === 1")

# The part at a point of the page: climb from what was hit (often an icon inside a button)
# to the clickable part around it, and mark it so a later click finds exactly that part.
_LOOK_ATTR = "data-nova-look"
_AT_POINT_JS = """([x, y]) => {
  document.querySelectorAll('[data-nova-look]').forEach(e => e.removeAttribute('data-nova-look'));
  const hit = document.elementFromPoint(x, y);
  if (!hit) return null;
  const el = hit.closest('a[href], button, input, select, textarea, summary, label, ' +
    '[role=button], [role=link], [role=menuitem], [role=tab], [role=checkbox], [role=switch], ' +
    '[onclick], [tabindex]') || hit;
  el.setAttribute('data-nova-look', '1');
  return el;
}"""

# The fields of the form a part belongs to, with their current values, so NOVA can check
# them before sending (the real model once sent a form with the message left empty).
_FORM_FIELDS_JS = """e => {
  const form = e.form || e.closest('form');
  if (!form) return [];
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const own = l => Array.from(l.childNodes).filter(n => n.nodeType === 3)
                     .map(n => n.textContent).join(' ').trim() || l.innerText;
  const out = [];
  for (const f of form.elements) {
    const tag = f.tagName.toLowerCase(), type = (f.type || '').toLowerCase();
    if (!vis(f) || tag === 'button' || tag === 'fieldset' || tag === 'output' || tag === 'object'
        || ['hidden', 'submit', 'button', 'reset', 'image', 'file'].includes(type)) continue;
    const label = (f.labels && f.labels.length ? Array.from(f.labels).map(own).join(' ') : '')
      || f.getAttribute('aria-label') || f.placeholder || f.name || f.id || tag;
    let value = '';
    if (tag === 'select') value = f.selectedIndex >= 0 ? (f.options[f.selectedIndex].label || f.value) : '';
    else if (type === 'checkbox' || type === 'radio') value = f.checked ? 'checked' : 'not checked';
    else value = f.value || '';
    const ac = (f.getAttribute('autocomplete') || '').toLowerCase();
    out.push({label: label.replace(/\\s+/g, ' ').trim().slice(0, 60),
              value: String(value).slice(0, 80),
              kind: tag === 'input' ? (type || 'text') : tag,
              secret: type === 'password' || /cc-|one-time-code/.test(ac),
              options: tag === 'select' ? Array.from(f.options).map(o => o.label || o.text) : []});
  }
  return out;
}"""

# The page's text, one line per heading, paragraph, list item or standalone link, marked
# "# " (heading), "- " (list item), "[link] " and "[button] ". With plain text the model could
# not tell a page's heading and link from its paragraph and copied all three.
_READ_JS = """() => {
  const SKIP = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'SELECT', 'svg']);
  const BLOCKS = 'h1,h2,h3,h4,h5,h6,p,li,div,table,ul,ol,section,article,form,header,footer';
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  const inline = el => ['inline', 'inline-block', 'contents'].includes(getComputedStyle(el).display);
  const out = [];
  const walk = el => {
    let parts = [];
    const flush = () => {
      const t = clean(parts.map(p => p.text).join(''));
      const real = parts.filter(p => clean(p.text));
      if (t) out.push(real.length === 1 && real[0].mark ? real[0].mark + t : t);
      parts = [];
    };
    for (const n of el.childNodes) {
      if (n.nodeType === 3) { parts.push({text: n.textContent}); continue; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName) || !vis(n)) continue;
      if (n.tagName === 'BR') { flush(); continue; }
      if (inline(n) && !n.querySelector(BLOCKS)) {
        const mark = n.tagName === 'A' ? '[link] ' : n.tagName === 'BUTTON' ? '[button] ' : '';
        parts.push({text: ' ' + n.innerText + ' ', mark});
        continue;
      }
      flush();
      const t = clean(n.innerText);
      if (/^H[1-6]$/.test(n.tagName)) { if (t) out.push('#'.repeat(+n.tagName[1]) + ' ' + t); }
      else if (n.tagName === 'LI' && !n.querySelector('ul,ol,p,div')) { if (t) out.push('- ' + t); }
      else walk(n);
    }
    flush();
  };
  if (document.body) walk(document.body);
  return out.join('\\n');
}"""

# Result titles, links and snippets from a search results page. Plain page text starts with
# menus (DuckDuckGo lists every region first), and on a real PC the model took a snippet for
# a title, so results are read from the page structure instead.
_RESULTS_JS = """() => {
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  const out = [], seen = new Set();
  const add = (a, snip) => {
    if (!a || !vis(a)) return;
    let href = a.href || '';
    try { const t = new URL(href).searchParams.get('uddg'); if (t) href = t; } catch (e) {}
    const heading = a.querySelector('h2, h3, .title');
    const title = clean(heading ? heading.innerText : a.innerText);
    if (!title || !/^https?:/i.test(href) || seen.has(href)) return;
    seen.add(href);
    out.push({title: title.slice(0, 200), url: href,
              snippet: clean(snip ? snip.innerText : '').slice(0, 300)});
  };
  document.querySelectorAll('.result:not(.result--ad)').forEach(r =>
    add(r.querySelector('a.result__a'), r.querySelector('.result__snippet')));       // DuckDuckGo
  document.querySelectorAll('li.b_algo').forEach(r =>
    add(r.querySelector('h2 a'), r.querySelector('.b_caption p, p')));               // Bing
  document.querySelectorAll('#results .snippet[data-type="web"]').forEach(r =>
    add(r.querySelector('a'), r.querySelector('.snippet-description, .generic-snippet')));  // Brave
  document.querySelectorAll('#search a h3').forEach(h => {                           // Google
    const a = h.closest('a'), box = a && a.closest('div.g, div[data-hveid]');
    add(a, box && box.querySelector('.VwiC3b, [data-sncf]'));
  });
  if (!out.length) document.querySelectorAll('main h2 a, main h3 a, h2 > a, h3 > a')
    .forEach(a => add(a, null));
  return out;
}"""

_SIGNALS_JS = """() => {
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const inputs = Array.from(document.querySelectorAll('input')).filter(vis);
  const ac = i => (i.getAttribute('autocomplete') || '').toLowerCase();
  const words = i => [i.name, i.id, i.placeholder, i.getAttribute('aria-label')].join(' ');
  const frames = Array.from(document.querySelectorAll('iframe')).map(f => f.src || '');
  const text = (document.body ? document.body.innerText : '').slice(0, 20000);
  return {
    password_field: inputs.some(i => i.type === 'password'),
    one_time_code: inputs.some(i => ac(i).includes('one-time-code')),
    card_field: inputs.some(i => /cc-(number|csc|exp)/.test(ac(i))
                 || /card.?number|cvv|cvc|security.?code/i.test(words(i))),
    captcha: frames.some(s => /recaptcha|hcaptcha|turnstile|captcha/i.test(s))
             || /verify you are (a )?human|i'm not a robot|complete the captcha/i.test(text),
  };
}"""


class PlaywrightBrowser:
    def __init__(self, profile_dir: Path, channels: tuple[str, ...] = ("chrome", "msedge"), *,
                 executable_path: str | None = None, headless: bool = False,
                 sandbox: bool = True):
        self.profile_dir = profile_dir
        self.channels = channels
        self.executable_path = executable_path  # tests only
        self.headless = headless                # tests only
        self.sandbox = sandbox                  # tests only; Chrome's sandbox stays on for users
        self.download_dir: Path | None = None
        self._pw = None
        self._ctx = None
        self._page = None

    # ------------------------------------------------------------ lifecycle
    def _launch(self, **kw):
        assert self._pw is not None
        return self._pw.chromium.launch_persistent_context(
            str(self.profile_dir), headless=self.headless, no_viewport=not self.headless,
            # Playwright disables Chrome's sandbox by default; keep it on.
            chromium_sandbox=self.sandbox, accept_downloads=True, **kw)

    def _ensure(self):
        if self._page is not None and not self._page.is_closed():
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise AutomationError("Browser support is not installed.") from e
        if self._pw is None:
            self._pw = sync_playwright().start()
        if self._ctx is None:
            last: Exception | None = None
            attempts = [{"executable_path": self.executable_path}] if self.executable_path \
                else [{"channel": ch} for ch in self.channels]
            for kw in attempts:
                try:
                    self._ctx = self._launch(**kw)
                    break
                except Exception as e:  # noqa: BLE001
                    last = e
            if self._ctx is None:
                raise AutomationError(f"Could not start Chrome or Edge: {last}")
            # Links that open a new tab: follow them, so the model sees the new page.
            self._ctx.on("page", self._adopt)
        live = [p for p in self._ctx.pages if not p.is_closed()]
        self._page = live[-1] if live else self._ctx.new_page()
        self._watch(self._page)
        return self._page

    def _adopt(self, page) -> None:
        self._page = page
        self._watch(page)

    def _watch(self, page) -> None:
        page.on("download", self._on_download)

    def _on_download(self, download) -> None:
        # Only to an approved folder chosen by the tool that allowed the click.
        if self.download_dir is None:
            download.cancel()
            return
        name = Path(download.suggested_filename).name or "download"
        target = self.download_dir / name
        stem, suffix, n = target.stem, target.suffix, 1
        while target.exists():
            target = self.download_dir / f"{stem} ({n}){suffix}"
            n += 1
        download.save_as(str(target))

    def set_download_dir(self, folder: Path | None) -> None:
        self.download_dir = folder

    def _current(self):
        if self._page is None or self._page.is_closed():
            if self._ctx is not None:
                live = [p for p in self._ctx.pages if not p.is_closed()]
                if live:
                    self._page = live[-1]
                    return self._page
            raise AutomationError("No NOVA browser window is open. Open a web page first.")
        return self._page

    def _closed(self, e: Exception) -> AutomationError | None:
        if "closed" in str(e).lower():
            # The user (or a crash) closed NOVA's browser. Reset so the next
            # open_web_page starts a fresh one.
            self._page = self._ctx = None
            return AutomationError("NOVA's browser window was closed. Open the page again "
                                   "with open_web_page.")
        return None

    def _settle(self, page) -> None:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:  # noqa: BLE001
            pass

    def _locate(self, ref: str):
        page = self._current()
        loc = page.get_by_ref(check_ref(ref))
        try:
            if loc.count() == 0:
                raise AutomationError(f"There is no part {ref} on the page now. The page may have "
                                      "changed: call list_page_parts again.")
        except AutomationError:
            raise
        except Exception as e:  # noqa: BLE001
            raise AutomationError(f"There is no part {ref} on the page now. Call "
                                  "list_page_parts again.") from e
        # On a real page the model picked the line around a drop-down ("Topic", a <p> with
        # a <label>) instead of the drop-down inside it. A part that is not a control but
        # holds exactly one control means that control: inspect and act on it instead.
        try:
            if loc.first.evaluate(_WRAPS_ONE_CONTROL_JS):
                return loc.first.locator(_CONTROLS).first
        except Exception:  # noqa: BLE001 - keep the part itself
            pass
        return loc

    # ------------------------------------------------------------ reading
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
        page = self._current()
        try:
            text = page.evaluate(_READ_JS)
            if not (text or "").strip():  # e.g. a page still building: plain text instead
                text = page.inner_text("body", timeout=10000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not read the page: {e}") from e
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return PageText(url=page.url, title=page.title(), text="\n".join(lines)[:char_budget])

    def snapshot(self, char_budget: int) -> PageText:
        page = self._current()
        try:
            snap = page.aria_snapshot(mode="ai", timeout=10000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not read the page: {e}") from e
        return PageText(url=page.url, title=page.title(),
                        text=compact_snapshot(snap, page.url, char_budget))

    def element(self, ref: str) -> WebElement:
        loc = self._locate(ref)
        try:
            info = loc.first.evaluate(_ELEMENT_JS)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not inspect {ref}: {e}") from e
        return WebElement(ref=ref, **info)

    def focused(self) -> WebElement | None:
        page = self._current()
        try:
            handle = page.evaluate_handle("() => document.activeElement")
            el = handle.as_element()
            if el is None:
                return None
            info = el.evaluate(_ELEMENT_JS)
        except Exception:  # noqa: BLE001
            return None
        if info.get("tag") in ("body", "html"):
            return None
        return WebElement(ref="", **info)

    def signals(self) -> PageSignals:
        page = self._current()
        try:
            return PageSignals(**page.evaluate(_SIGNALS_JS))
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not check the page: {e}") from e

    def search_results(self, limit: int) -> list[SearchResult]:
        page = self._current()
        try:
            found = page.evaluate(_RESULTS_JS)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not read the results: {e}") from e
        return [SearchResult(**r) for r in found[:limit]]

    def submit_button(self, ref: str) -> tuple[str, str] | None:
        """(text, ref) of the send button of the form a part belongs to."""
        page = self._current()
        try:
            text = self._locate(ref).first.evaluate(
                "e => { const f = e.form || e.closest('form'); if (!f) return '';"
                " const b = f.querySelector('button[type=submit], input[type=submit],"
                " button:not([type])'); return b ? (b.innerText || b.value || '').trim() : ''; }")
            if not text:
                return None
            snap = page.aria_snapshot(mode="ai", timeout=10000)
        except Exception:  # noqa: BLE001 - only a hint
            return None
        m = re.search(r'button "' + re.escape(text) + r'"[^\n]*?\[ref=([a-z0-9]+)\]', snap)
        return (text, m.group(1)) if m else None

    def form_fields(self, ref: str | None) -> list[FormField]:
        page = self._current()
        try:
            if ref is None:
                handle = page.evaluate_handle("() => document.activeElement")
                el = handle.as_element()
                found = el.evaluate(_FORM_FIELDS_JS) if el is not None else []
            else:
                found = self._locate(ref).first.evaluate(_FORM_FIELDS_JS)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not read the form: {e}") from e
        return [FormField(**f) for f in found]

    # ------------------------------------------------------------ acting
    def click(self, ref: str) -> PageText:
        loc = self._locate(ref)
        page = self._current()
        before = len(self._ctx.pages) if self._ctx is not None else 0
        try:
            new_tab = (loc.first.get_attribute("target", timeout=2000) or "") == "_blank"
            loc.first.click(timeout=10000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not click {ref}: {e}") from e
        return self._after_click(page, before, new_tab)

    def screenshot(self, max_width: int, jpeg_quality: int) -> Screenshot:
        import io

        from PIL import Image

        page = self._current()
        try:
            raw = page.screenshot(type="jpeg", quality=90, scale="css", timeout=15000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not take a picture of the page: "
                                                     f"{e}") from e
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        ow, oh = img.size
        if ow > max_width:
            img = img.resize((max_width, int(oh * max_width / ow)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg_quality)
        return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                          original_width=ow, original_height=oh)

    def element_at(self, x: int, y: int) -> WebElement | None:
        page = self._current()
        try:
            handle = page.evaluate_handle(_AT_POINT_JS, [x, y])
            el = handle.as_element()
            if el is None:
                return None
            info = el.evaluate(_ELEMENT_JS)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not inspect the page: {e}") from e
        return WebElement(ref="(found by look)", **info)

    def click_found(self) -> PageText:
        page = self._current()
        loc = page.locator(f"[{_LOOK_ATTR}]")
        before = len(self._ctx.pages) if self._ctx is not None else 0
        try:
            if loc.count() == 0:
                raise AutomationError("The part NOVA found is not on the page any more (the page "
                                      "changed). Use find_by_look again.")
            new_tab = (loc.first.get_attribute("target", timeout=2000) or "") == "_blank"
            loc.first.click(timeout=10000)
        except AutomationError:
            raise
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not click it: {e}") from e
        return self._after_click(page, before, new_tab)

    def _after_click(self, page, before: int, new_tab: bool) -> PageText:
        # Let a new tab (target=_blank or window.open) arrive; it becomes the current page.
        waited = 0
        while waited < (3000 if new_tab else 300):
            page.wait_for_timeout(100)
            waited += 100
            if self._ctx is not None and len(self._ctx.pages) > before:
                break
        page = self._current()
        self._settle(page)
        return PageText(url=page.url, title=page.title(), text="")

    def fill(self, ref: str, text: str) -> str:
        loc = self._locate(ref)
        try:
            loc.first.fill(text, timeout=10000)
            return loc.first.input_value(timeout=5000) if loc.first.evaluate(
                "e => 'value' in e") else loc.first.inner_text(timeout=5000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not fill {ref}: {e}") from e

    def choose(self, ref: str, option: str) -> str:
        loc = self._locate(ref)
        try:
            try:
                loc.first.select_option(label=option, timeout=5000)
            except Exception:  # noqa: BLE001
                loc.first.select_option(value=option, timeout=5000)
            return loc.first.evaluate("e => e.options[e.selectedIndex] ? "
                                      "(e.options[e.selectedIndex].label || e.value) : ''")
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(
                f"Could not choose '{option}' in {ref}. Check the option names with "
                "list_page_parts.") from e

    def press(self, key: str) -> PageText:
        if key not in PAGE_KEYS:
            raise AutomationError(f"Key '{key}' is not allowed. Use one of: {', '.join(sorted(PAGE_KEYS))}.")
        page = self._current()
        try:
            page.keyboard.press(key)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not press {key}: {e}") from e
        page = self._current()
        self._settle(page)
        return PageText(url=page.url, title=page.title(), text="")

    def scroll(self, direction: str) -> None:
        page = self._current()
        try:
            page.mouse.wheel(0, 700 if direction == "down" else -700)
            page.wait_for_timeout(300)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not scroll: {e}") from e

    def back(self) -> PageText:
        page = self._current()
        try:
            page.go_back(wait_until="domcontentloaded", timeout=15000)
        except Exception as e:  # noqa: BLE001
            raise self._closed(e) or AutomationError(f"Could not go back: {e}") from e
        return PageText(url=page.url, title=page.title(), text="")

    def tabs(self) -> list[TabInfo]:
        if self._ctx is None:
            return []
        cur = self._page
        return [TabInfo(index=i, title=p.title(), url=p.url, current=p is cur)
                for i, p in enumerate(q for q in self._ctx.pages if not q.is_closed())]

    def switch_tab(self, index: int) -> PageText:
        if self._ctx is None:
            raise AutomationError("No NOVA browser window is open.")
        pages = [p for p in self._ctx.pages if not p.is_closed()]
        if not 0 <= index < len(pages):
            raise AutomationError(f"There is no tab {index}. Use list_tabs.")
        self._page = pages[index]
        self._page.bring_to_front()
        return PageText(url=self._page.url, title=self._page.title(), text="")

    def close(self) -> None:
        try:
            if self._ctx is not None:
                self._ctx.close()
            if self._pw is not None:
                self._pw.stop()
        finally:
            self._ctx = self._pw = self._page = None


class FakePage(BaseModel):
    url: str
    title: str
    text: str = ""
    parts: dict[str, WebElement] = {}
    signals: PageSignals = PageSignals()
    results: list[SearchResult] = []
    # ref of a part around a control (e.g. a labelled line) -> ref of that control
    wrappers: dict[str, str] = {}
    # ref -> host to go to when clicked
    links: dict[str, str] = {}
    # ref -> (left, top, right, bottom) in page pixels, for vision tests (1280x800 page)
    spots: dict[str, tuple[int, int, int, int]] = {}


class FakeBrowser:
    """Serves canned pages for tests. Pages are keyed by host."""

    def __init__(self, pages: dict[str, PageText | FakePage] | None = None):
        self.pages: dict[str, FakePage] = {
            k: (v if isinstance(v, FakePage) else FakePage(**v.model_dump()))
            for k, v in (pages or {}).items()}
        self.current: FakePage | None = None
        self.history: list[FakePage] = []
        self.values: dict[str, str] = {}
        self.clicked: list[str] = []
        self.pressed: list[str] = []
        self.download_dir: Path | None = None
        self.looked: str | None = None  # ref marked by element_at

    def _go(self, host_or_url: str) -> PageText:
        u = normalise_url(host_or_url)
        host = urlparse(u).netloc
        if self.current is not None:
            self.history.append(self.current)
        self.current = self.pages.get(host) or FakePage(url=u, title=host, text=f"Welcome to {host}")
        return PageText(url=self.current.url, title=self.current.title, text="")

    def _cur(self) -> FakePage:
        if self.current is None:
            raise AutomationError("No NOVA browser window is open. Open a web page first.")
        return self.current

    def open(self, url: str) -> PageText:
        return self._go(url)

    def read(self, char_budget: int) -> PageText:
        c = self._cur()
        return PageText(url=c.url, title=c.title, text=c.text[:char_budget])

    def snapshot(self, char_budget: int) -> PageText:
        c = self._cur()
        # Like Playwright's snapshot: a part without a name has no quoted name.
        lines = [f"- {p.role or p.tag}" + (f" \"{n}\"" if (n := p.label or p.name or p.text)
                                            else "") + f" [ref={r}]"
                 for r, p in c.parts.items()]
        return PageText(url=c.url, title=c.title, text="\n".join(lines)[:char_budget])

    def _resolve(self, ref: str) -> str:
        return self._cur().wrappers.get(ref, ref)

    def element(self, ref: str) -> WebElement:
        c = self._cur()
        ref = self._resolve(check_ref(ref))
        if ref not in c.parts:
            raise AutomationError(f"There is no part {ref} on the page now. Call list_page_parts again.")
        return c.parts[ref]

    def focused(self) -> WebElement | None:
        return None

    def signals(self) -> PageSignals:
        return self._cur().signals

    def search_results(self, limit: int) -> list[SearchResult]:
        return self._cur().results[:limit]

    def submit_button(self, ref: str) -> tuple[str, str] | None:
        for r, p in self._cur().parts.items():
            if p.is_submit and p.in_form:
                return p.text or p.label or r, r
        return None

    def form_fields(self, ref: str | None) -> list[FormField]:
        out = []
        for r, p in self._cur().parts.items():
            if not p.in_form or not (p.editable or p.tag == "select"):
                continue
            value = self.values.get(r, p.options[0] if p.tag == "select" and p.options else "")
            kind = p.tag if p.tag in ("select", "textarea") else (p.type or "text")
            out.append(FormField(label=p.label or p.name or r, value=value, kind=kind,
                                 secret=p.type == "password" or "cc-" in p.autocomplete,
                                 options=list(p.options)))
        return out

    def click(self, ref: str) -> PageText:
        self.element(ref)
        ref = self._resolve(ref)
        self.clicked.append(ref)
        c = self._cur()
        if ref in c.links:
            return self._go(c.links[ref])
        return PageText(url=c.url, title=c.title, text="")

    def fill(self, ref: str, text: str) -> str:
        el = self.element(ref)
        ref = self._resolve(ref)
        if not el.editable:
            raise AutomationError(f"{ref} is not a field that can be filled.")
        self.values[ref] = text
        return text

    def choose(self, ref: str, option: str) -> str:
        el = self.element(ref)
        ref = self._resolve(ref)
        if option not in el.options:
            raise AutomationError(f"Could not choose '{option}' in {ref}.")
        self.values[ref] = option
        return option

    def press(self, key: str) -> PageText:
        if key not in PAGE_KEYS:
            raise AutomationError(f"Key '{key}' is not allowed.")
        self.pressed.append(key)
        c = self._cur()
        return PageText(url=c.url, title=c.title, text="")

    def scroll(self, direction: str) -> None:
        self._cur()

    def back(self) -> PageText:
        if not self.history:
            raise AutomationError("There is no previous page.")
        self.current = self.history.pop()
        return PageText(url=self.current.url, title=self.current.title, text="")

    def tabs(self) -> list[TabInfo]:
        if self.current is None:
            return []
        return [TabInfo(index=0, title=self.current.title, url=self.current.url, current=True)]

    def switch_tab(self, index: int) -> PageText:
        if index != 0 or self.current is None:
            raise AutomationError(f"There is no tab {index}. Use list_tabs.")
        return PageText(url=self.current.url, title=self.current.title, text="")

    def set_download_dir(self, folder: Path | None) -> None:
        self.download_dir = folder

    def screenshot(self, max_width: int, jpeg_quality: int) -> Screenshot:
        import io

        from PIL import Image

        self._cur()
        img = Image.new("RGB", (min(1280, max_width), min(800, int(800 * max_width / 1280))),
                        (250, 250, 250))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=jpeg_quality)
        return Screenshot(jpeg=buf.getvalue(), width=img.width, height=img.height,
                          original_width=1280, original_height=800)

    def element_at(self, x: int, y: int) -> WebElement | None:
        self.looked = None
        for ref, (left, top, right, bottom) in self._cur().spots.items():
            if left <= x < right and top <= y < bottom:
                self.looked = ref
                return self._cur().parts[ref].model_copy(update={"ref": "(found by look)"})
        return None

    def click_found(self) -> PageText:
        if self.looked is None or self.looked not in self._cur().parts:
            raise AutomationError("The part NOVA found is not on the page any more (the page "
                                  "changed). Use find_by_look again.")
        ref, self.looked = self.looked, None
        return self.click(ref)

    def close(self) -> None:
        self.current = None
