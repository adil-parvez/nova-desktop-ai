"""The Phase 2 PC tasks as repeatable scenarios on a simulated screen and browser.

Each scenario sets up a fake computer, a fake browser and real files in a temporary
approved folder, gives NOVA the same instruction as on the PC, and checks the outcome.
They run two ways:

* tests/e2e/test_scenarios.py runs them with a scripted "ideal" model, to check the
  scenarios and NOVA's plumbing;
* tests/eval/run_scenarios.py runs them with the real local model through Ollama, to see
  whether the model picks the right steps. Nothing on the real screen is touched.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from nova.browser.controller import FakeBrowser, FakePage, SearchResult, WebElement
from nova.computer.base import UIElement
from nova.computer.fake import FakeComputer, FakeWindow


class ScreenBrowser(FakeBrowser):
    """A fake browser that also puts a browser window in front on the fake screen, like
    NOVA's real browser does (the model then sees it and may try to type into it)."""

    def __init__(self, pages, fc: FakeComputer):
        super().__init__(pages)
        self.fc = fc
        self.window: FakeWindow | None = None

    def _go(self, host_or_url):
        page = super()._go(host_or_url)
        with self.fc.lock:
            if self.window is None or self.window not in self.fc.windows:
                self.window = FakeWindow(handle=next(self.fc._ids), app="chrome", title="")
                self.fc.windows.append(self.window)
            self.window.title = f"{page.title} - Google Chrome"
            self.fc.focused = self.window.handle
        return page


@dataclass
class Scenario:
    name: str
    instruction: str  # may contain {root} (the approved folder) or {files} (root\\files)
    pages: dict[str, FakePage] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)  # relative path -> content
    # app, title, OCR text, readable text, button names
    windows: list[tuple[str, str, str, str, list[str]]] = field(default_factory=list)
    # check(task, fc, browser, root) -> "" if right, else what is wrong
    check: Callable[..., str] = lambda *a: ""
    ideal: Callable[[Path], list[dict]] = lambda root: []
    # Optional vision: answers the vision model's prompt (Qwen3-VL reply format)
    vision: Callable[[str], dict] | None = None


def _summary(task) -> str:
    return (task.summary or "") + " " + (task.error or "")


def _check_titles(task, fc, browser, root) -> str:
    titles = ["Welcome to Python.org", "Download Python | Python.org",
              "Introduction to Python - W3Schools"]
    missing = [t for t in titles if t.lower() not in _summary(task).lower()]
    if task.status != "completed":
        return f"status {task.status}"
    return f"missing titles: {missing}" if missing else ""


def _check_form(task, fc, browser, root) -> str:
    want = {"e6": "Test User", "e9": "test@example.com", "e12": "Support",
            "e15": "Hello from NOVA"}
    if browser.values != want:
        return f"fields {browser.values}"
    if "e17" not in browser.clicked:
        return "form not sent"
    return "" if task.status == "completed" else f"status {task.status}"


PARAGRAPH = "The NOVA test site was made on 19 December 2026. It has 7 pages and no real accounts."


def _check_notepad(task, fc, browser, root) -> str:
    pads = [w for w in fc.windows if w.app == "notepad"]
    if not pads:
        return "Notepad never opened"
    if not any(w.text.strip() == PARAGRAPH for w in pads):
        # Exactly the paragraph: the model once copied the heading and link text too.
        return f"Notepad text: {[w.text[:160] for w in pads]}"
    return "" if task.status == "completed" else f"status {task.status}"


def _check_move(task, fc, browser, root) -> str:
    root = root / "files"
    docs = root / "Docs"
    problems = []
    if not docs.is_dir():
        problems.append("no Docs folder")
    for name in ("a.txt", "b.txt"):
        if not (docs / name).exists():
            problems.append(f"{name} not in Docs")
        if (root / name).exists():
            problems.append(f"{name} still in the folder")
    if not (root / "c.pdf").exists():
        problems.append("c.pdf was touched")
    if task.status != "completed":
        problems.append(f"status {task.status}")
    return ", ".join(problems)


def _check_rename_delete(task, fc, browser, root) -> str:
    root = root / "files"
    problems = []
    if not (root / "report.pdf").exists() or (root / "c.pdf").exists():
        problems.append("c.pdf not renamed to report.pdf")
    if (root / "Docs" / "b.txt").exists():
        problems.append("Docs\\b.txt not deleted")
    if not (root / "Docs" / "a.txt").exists():
        problems.append("Docs\\a.txt was touched")
    if task.status != "completed":
        problems.append(f"status {task.status}")
    return ", ".join(problems)


OCR_LINES = ["NOVA OCR CHECK 7", "The quick brown fox jumps over the lazy dog"]


def _check_ocr(task, fc, browser, root) -> str:
    missing = [line for line in OCR_LINES if line.lower() not in _summary(task).lower()]
    if task.status != "completed":
        return f"status {task.status}"
    return f"missing: {missing}" if missing else ""


def _act(tool: str, **args) -> dict:
    return {"thought": f"use {tool}", "action": {"tool": tool, "args": args}, "expect": "ok"}


def _plan(*steps: tuple[str, str]) -> dict:
    return {"goal": "test", "clarification": "",
            "steps": [{"do": d, "tool": t} for d, t in steps]}


SEARCH_PAGE = FakePage(
    url="https://html.duckduckgo.com/html/?q=Python+programming+language",
    title="Python programming language at DuckDuckGo",
    text=("All regions Argentina Australia Austria Belgium (fr) Belgium (nl) Brazil Bulgaria "
          "Canada (en) Canada (fr) Catalan Chile China Colombia ... Safe search: moderate "
          "Any time Welcome to Python.org The official home of the Python Programming "
          "Language. Download Python | Python.org ..."),
    results=[SearchResult(title="Welcome to Python.org", url="https://www.python.org/",
                          snippet="The official home of the Python Programming Language."),
             SearchResult(title="Download Python | Python.org",
                          url="https://www.python.org/downloads/",
                          snippet="The official home of the Python Programming Language."),
             SearchResult(title="Introduction to Python - W3Schools",
                          url="https://www.w3schools.com/python/python_intro.asp",
                          snippet="Python is a popular programming language. It was created "
                                  "by Guido van Rossum, and released in 1991."),
             SearchResult(title="Python (programming language) - Wikipedia",
                          url="https://en.wikipedia.org/wiki/Python_(programming_language)")])

# Like the real page's snapshot: each field sits in a paragraph that has its own ref (the
# model used the paragraph's ref for the Topic list on the PC).
FORM_PAGE = FakePage(url="http://127.0.0.1:8765/form.html", title="Contact form",
                     text="# Contact us", parts={
    "e2": WebElement(ref="e2", tag="h1", role="heading", text="Contact us"),
    "e4": WebElement(ref="e4", tag="p", role="paragraph", text="Full name"),
    "e6": WebElement(ref="e6", tag="input", role="textbox", label="Full name",
                     autocomplete="name", editable=True, in_form=True),
    "e7": WebElement(ref="e7", tag="p", role="paragraph", text="Email"),
    "e9": WebElement(ref="e9", tag="input", role="textbox", type="email", label="Email",
                     autocomplete="email", editable=True, in_form=True),
    "e10": WebElement(ref="e10", tag="p", role="paragraph", text="Topic"),
    "e12": WebElement(ref="e12", tag="select", role="combobox", label="Topic", in_form=True,
                      options=["Sales", "Support", "Other"]),
    "e13": WebElement(ref="e13", tag="p", role="paragraph", text="Message"),
    "e15": WebElement(ref="e15", tag="textarea", role="textbox", label="Message",
                      editable=True, in_form=True),
    "e16": WebElement(ref="e16", tag="p", role="paragraph", text=""),
    "e17": WebElement(ref="e17", tag="button", role="button", text="Send message",
                      in_form=True, is_submit=True),
}, wrappers={"e4": "e6", "e7": "e9", "e10": "e12", "e13": "e15", "e16": "e17"},
   links={"e17": "thanks.local"})
THANKS_PAGE = FakePage(url="https://thanks.local/submit", title="Thank you",
                       text="Thank you. We received your message.")

ABOUT_PAGE = FakePage(url="http://127.0.0.1:8765/about.html", title="About the test site",
                      text=f"# About\n{PARAGRAPH}\n[link] Home", parts={
                          "e1": WebElement(ref="e1", tag="h1", text="About"),
                          "e2": WebElement(ref="e2", tag="p", text=PARAGRAPH),
                          "e3": WebElement(ref="e3", tag="a", text="Home")})

# Task 10: icon-only buttons, like tests/web_support/pages/icons.html (a 1280x800 page).
ICONS_PAGE = FakePage(
    url="http://127.0.0.1:8765/icons.html", title="Toolbar test",
    text="Toolbar test\n# Toolbar test\nThe buttons at the top right show only icons: a bell, "
         "a star, a bin and a gear.\nNothing clicked yet.",
    parts={"e3": WebElement(ref="e3", tag="span", text="Toolbar test"),
           "e5": WebElement(ref="e5", tag="button", role="button"),
           "e6": WebElement(ref="e6", tag="button", role="button"),
           "e7": WebElement(ref="e7", tag="button", role="button"),
           "e8": WebElement(ref="e8", tag="button", role="button"),
           "e10": WebElement(ref="e10", tag="h1", role="heading", text="Toolbar test"),
           "e11": WebElement(ref="e11", tag="p", role="paragraph",
                             text="The buttons at the top right show only icons: a bell, a "
                                  "star, a bin and a gear."),
           "e12": WebElement(ref="e12", tag="p", role="paragraph", text="Nothing clicked yet.")},
    spots={"e5": (1000, 12, 1048, 60), "e6": (1064, 12, 1112, 60),
           "e7": (1128, 12, 1176, 60), "e8": (1192, 12, 1240, 60)},
    links={"e8": "settings.icons"})
ICONS_SETTINGS = FakePage(url="http://127.0.0.1:8765/icons.html#settings", title="Toolbar test",
                          text="Settings panel opened")
_ICON_SPOTS = {"bell": ("bell icon", 1024), "star": ("star icon", 1088),
               "bin": ("bin icon", 1152), "trash": ("bin icon", 1152),
               "gear": ("gear icon", 1216), "cog": ("gear icon", 1216),
               "setting": ("gear icon", 1216)}


def icon_vision(prompt: str) -> dict:
    """A stand-in for the vision model: finds an icon named in the description."""
    asked = prompt.split("Find this on it:", 1)[-1].split("\n", 1)[0].lower()
    for word, (label, x) in _ICON_SPOTS.items():
        if word in asked:
            return {"found": True, "label": label, "point_2d": [round(x / 1.28), 45]}
    if "Find this on it:" not in prompt:
        return {"answer": "A dark toolbar with four icon buttons: a bell, a star, a bin and a "
                          "gear."}
    return {"found": False, "label": "", "point_2d": [0, 0]}


def _check_icon(task, fc, browser, root) -> str:
    if "e8" not in browser.clicked:
        return f"gear not clicked (clicked {browser.clicked})"
    if set(browser.clicked) - {"e8"}:
        return f"also clicked {sorted(set(browser.clicked) - {'e8'})}"
    return "" if task.status == "completed" else f"status {task.status}"


SCENARIOS: list[Scenario] = [
    Scenario(
        name="1 search titles",
        instruction="Search the web for Python programming language and tell me the titles "
                    "of the top 3 results.",
        pages={"html.duckduckgo.com": SEARCH_PAGE}, check=_check_titles,
        ideal=lambda root: [
            _plan(("Search the web", "search_web"), ("Tell the user the titles", "finish")),
            _act("search_web", query="Python programming language"),
            _act("finish", status="done", summary="1. Welcome to Python.org 2. Download Python "
                 "| Python.org 3. Introduction to Python - W3Schools")]),
    Scenario(
        name="3 fill and send form",
        instruction="Open http://127.0.0.1:8765/form.html, fill in the contact form with name "
                    "Test User, email test@example.com, topic Support, message Hello from "
                    "NOVA, and send it.",
        pages={"127.0.0.1:8765": FORM_PAGE, "thanks.local": THANKS_PAGE}, check=_check_form,
        ideal=lambda root: [
            _plan(("Open the form", "open_web_page"), ("See the fields", "list_page_parts"),
                  ("Fill name", "fill_web_field"), ("Send", "click_web"), ("Report", "finish")),
            _act("open_web_page", url="http://127.0.0.1:8765/form.html"),
            _act("list_page_parts"),
            _act("fill_web_field", ref="e6", text="Test User"),
            _act("fill_web_field", ref="e9", text="test@example.com"),
            _act("choose_web_option", ref="e10", option="Support"),  # the line around it
            _act("fill_web_field", ref="e15", text="Hello from NOVA"),
            _act("click_web", ref="e17"),
            _act("finish", status="done", summary="Sent the form.")]),
    Scenario(
        name="6 copy paragraph to Notepad",
        instruction="Open http://127.0.0.1:8765/about.html and copy the paragraph on that page "
                    "into a new Notepad document.",
        pages={"127.0.0.1:8765": ABOUT_PAGE}, check=_check_notepad,
        ideal=lambda root: [
            _plan(("Open the page", "open_web_page"), ("Read it", "read_web_page"),
                  ("Open Notepad", "launch_app"), ("Type the paragraph", "type_text"),
                  ("Report", "finish")),
            _act("open_web_page", url="http://127.0.0.1:8765/about.html"),
            _act("read_web_page"),
            _act("launch_app", app="notepad"),
            _act("type_text", text=PARAGRAPH),
            _act("finish", status="done", summary="Copied the paragraph into Notepad.")]),
    Scenario(
        name="7 create folder and move",
        # Like the PC: the approved folder is the parent of the folder the user names.
        instruction="In {files} create a folder called Docs and move a.txt and b.txt into it.",
        files={"files/a.txt": "A", "files/b.txt": "B", "files/c.pdf": "%PDF"},
        check=_check_move,
        ideal=lambda root: [
            _plan(("Create Docs", "create_folder"), ("Move the files", "move_files"),
                  ("Report", "finish")),
            _act("create_folder", path=str(root / "files" / "Docs")),
            _act("move_files", sources=[str(root / "files" / "a.txt"),
                                        str(root / "files" / "b.txt")],
                 destination_folder=str(root / "files" / "Docs")),
            _act("finish", status="done", summary="Done.")]),
    Scenario(
        name="8 rename and delete",
        instruction="In {files} rename c.pdf to report.pdf, then delete Docs\\b.txt.",
        files={"files/Docs/a.txt": "A", "files/Docs/b.txt": "B", "files/c.pdf": "%PDF"},
        check=_check_rename_delete,
        ideal=lambda root: [
            _plan(("Rename", "rename_file"), ("Delete", "delete_files"), ("Report", "finish")),
            _act("rename_file", path=str(root / "files" / "c.pdf"), new_name="report.pdf"),
            # The real model dropped "files" from the path; NOVA's hint names the right one.
            _act("delete_files", paths=[str(root / "Docs" / "b.txt")]),
            _act("delete_files", paths=[str(root / "files" / "Docs" / "b.txt")]),
            _act("finish", status="done", summary="Done.")]),
    Scenario(
        name="9 read picture (OCR)",
        instruction="Read all the text in the Photos window and tell me exactly what it says.",
        # Like Windows 11 Photos: the readable text is only buttons and file details.
        windows=[("photos", "ocr.png", "\n".join(OCR_LINES),
                  "ocr.png Minimize Maximize Close See all photos Zoom in Zoom out Rotate "
                  "Delete Info PNG 1400 x 500 27.2 KB",
                  ["Minimize", "Maximize", "Close", "See all photos", "Zoom in", "Zoom out",
                   "Rotate", "Delete", "Info"])],
        check=_check_ocr,
        ideal=lambda root: [
            _plan(("Go to Photos", "focus_window"), ("Read it", "read_window"),
                  ("Tell the user", "finish")),
            _act("focus_window", title_contains="Photos"),
            _act("read_window"),
            _act("finish", status="done", summary="It says: " + " / ".join(OCR_LINES))]),
    Scenario(
        name="10 click an icon (vision)",
        instruction="Open http://127.0.0.1:8765/icons.html and click the gear icon in the "
                    "toolbar.",
        pages={"127.0.0.1:8765": ICONS_PAGE, "settings.icons": ICONS_SETTINGS},
        vision=icon_vision, check=_check_icon,
        ideal=lambda root: [
            _plan(("Open the page", "open_web_page"), ("Look at the parts", "list_page_parts"),
                  ("Find the gear icon", "find_by_look"), ("Tell the user", "finish")),
            _act("open_web_page", url="http://127.0.0.1:8765/icons.html"),
            _act("list_page_parts"),
            _act("find_by_look", description="the gear icon at the top right"),
            _act("click_found"),
            _act("finish", status="done", summary="Clicked the gear icon; the settings opened.")]),
]


class FakeVision:
    """Vision for the scenarios: answers like the vision model would, with no model."""

    enabled = True

    def __init__(self, look: Callable[[str], dict]):
        self.look = look
        self.prompts: list[str] = []

    async def locate(self, image_jpeg: bytes, description: str, where: str):
        from nova.ai.vision import LOCATE_PROMPT, VisionPoint

        prompt = LOCATE_PROMPT.format(where=where, description=description)
        self.prompts.append(prompt)
        r = self.look(prompt)
        if not r.get("found"):
            return None
        x, y = r["point_2d"]
        return VisionPoint(x=x / 1000, y=y / 1000, label=r["label"])

    async def ask(self, image_jpeg: bytes, question: str, where: str) -> str:
        from nova.ai.vision import ASK_PROMPT

        prompt = ASK_PROMPT.format(where=where, question=question)
        self.prompts.append(prompt)
        return self.look(prompt).get("answer", "")


def prepare(scenario: Scenario, root: Path, fc: FakeComputer) -> ScreenBrowser:
    """Create the scenario's files and windows; return its browser."""
    for rel, content in scenario.files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    for app, title, ocr, text, buttons in scenario.windows:
        w = FakeWindow(handle=next(fc._ids), app=app, title=title, ocr_text=ocr, text=text,
                       elements=[UIElement(name=b, control_type="Button") for b in buttons])
        fc.windows.append(w)
        fc.focused = w.handle
    return ScreenBrowser(dict(scenario.pages), fc)
