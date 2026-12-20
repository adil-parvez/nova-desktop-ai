"""Which tools a task needs, and following the plan one step at a time.

A 4B model on CPU chooses better from a short menu. On a real PC (Phase 2 round 1 re-test)
it had the right plan but picked the wrong next action: File Explorer for a file task, more
page reading instead of opening Notepad, reading the page again instead of answering. So:

* each task gets only the tool groups it needs (files, web, desktop);
* the plan names a tool for each step, and the model is told which step is next;
* after a blocked or repeated action the next reply may only use the current or next
  planned step's tool, or finish.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FILE_TOOLS = ["list_folder", "create_folder", "copy_files", "move_files", "rename_file",
              "delete_files"]
WEB_TOOLS = ["open_web_page", "read_web_page", "search_web", "list_page_parts", "click_web",
             "fill_web_field", "choose_web_option", "press_web_key", "scroll_web", "go_back",
             "list_tabs", "switch_tab"]
DESKTOP_TOOLS = ["launch_app", "list_windows", "focus_window", "close_window", "type_text",
                 "press_keys", "list_controls", "click_control", "set_control", "click_at",
                 "scroll", "read_window", "take_screenshot", "save_file"]
# Optional vision tools: offered only when vision is on, for screen and web tasks.
VISION_TOOLS = ["find_by_look", "click_found", "look_at_screen"]
# Steps that take one action per form field.
_REPEATABLE = {"fill_web_field", "choose_web_option"}
# Results worth keeping in full for the answer or a later step.
INFO_TOOLS = {"search_web", "read_web_page", "read_window", "list_folder", "look_at_screen"}

_URL = re.compile(r"(https?://|www\.)\S+|\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|org|net|io|dev|app|"
                  r"edu|gov|co|uk|bd|info|test)\b", re.I)
_WEB_WORDS = re.compile(r"\b(web|website|site|web ?page|page|search|google|bing|duckduckgo|"
                        r"online|internet|browser|link|url|download)\b", re.I)
_FILE_VERBS = re.compile(r"\b(rename|move|copy|delete|remove|create (a |the )?(new )?folder|"
                         r"make (a |the )?(new )?folder|list (the )?(files|folder)|"
                         r"organi[sz]e|trash|recycle)\b", re.I)
_FILE_NOUNS = re.compile(r"\b(files?|folders?|director(y|ies))\b|[a-z]:\\|\.(txt|pdf|docx?|"
                         r"xlsx?|csv|png|jpe?g|zip)\b", re.I)
_DESKTOP_WORDS = re.compile(r"\b(window|notepad|calculator|calc|app|application|type|write|"
                            r"screen|screenshot|click|photos?|picture|image|paint|word|excel|"
                            r"explorer|document|save|program|menu|button)\b", re.I)


def task_kinds(instruction: str) -> set[str]:
    """The tool groups a request needs: any of 'files', 'web', 'desktop'."""
    text = instruction or ""
    kinds: set[str] = set()
    if _URL.search(text) or _WEB_WORDS.search(text):
        kinds.add("web")
    if _FILE_VERBS.search(text) and _FILE_NOUNS.search(text):
        kinds.add("files")
    if _DESKTOP_WORDS.search(text) or not kinds:
        kinds.add("desktop")
    return kinds


def tools_for(kinds: set[str], available: list[str], *, vision: bool = False) -> list[str]:
    wanted = set()
    if "files" in kinds:
        wanted.update(FILE_TOOLS)
    if "web" in kinds:
        wanted.update(WEB_TOOLS)
    if "desktop" in kinds:
        wanted.update(DESKTOP_TOOLS)
    if vision and kinds & {"desktop", "web"}:
        wanted.update(VISION_TOOLS)
    wanted.add("finish")
    return [n for n in available if n in wanted]


@dataclass
class PlanTracker:
    """Which planned step is next. A step is done when its tool succeeds."""

    steps: list[str]
    tools: list[str]
    current: int = 0
    done: list[bool] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.tools = (self.tools + [""] * len(self.steps))[:len(self.steps)]
        self.done = [False] * len(self.steps)
        self._skip_finished()

    def _skip_finished(self) -> None:
        while self.current < len(self.steps) and self.done[self.current]:
            self.current += 1

    def record_success(self, tool: str) -> None:
        if (tool in _REPEATABLE and self.current < len(self.steps)
                and self.tools[self.current] in _REPEATABLE):
            # Filling a form takes one action per field. Move through consecutive fill steps
            # one at a time, but stay on the last one until something else succeeds (a plan
            # with a single "fill in every field" step had NOVA say "send" after one field).
            nxt = self.current + 1
            if nxt < len(self.steps) and self.tools[nxt] in _REPEATABLE:
                self.done[self.current] = True
                self.current = nxt
            return
        for i in range(self.current, len(self.steps)):
            if self.tools[i] == tool:
                for j in range(self.current, i + 1):
                    self.done[j] = True
                self.current = i + 1
                break
        else:
            # A step without a named tool is done by any successful action.
            if self.current < len(self.steps) and not self.tools[self.current]:
                self.done[self.current] = True
                self.current += 1
        self._skip_finished()

    def skip_repeatable(self) -> None:
        """The form is filled in: move past the fill steps to what comes next."""
        while self.current < len(self.steps) and self.tools[self.current] in _REPEATABLE:
            self.done[self.current] = True
            self.current += 1

    @property
    def finished(self) -> bool:
        return self.current >= len(self.steps) or self.tools[self.current] == "finish"

    def now(self) -> tuple[str, str] | None:
        if self.current >= len(self.steps):
            return None
        return self.steps[self.current], self.tools[self.current]

    def upcoming_tools(self, count: int = 2) -> list[str]:
        return [t for t in self.tools[self.current:self.current + count] if t]

    def render(self) -> str:
        if not self.steps:
            return "(no plan)"
        lines = []
        for i, step in enumerate(self.steps):
            mark = "[done]" if self.done[i] else ("[NOW]" if i == self.current else "      ")
            tool = f" (tool: {self.tools[i]})" if self.tools[i] else ""
            lines.append(f"{mark} {i + 1}. {step}{tool}")
        return "\n".join(lines)

    def next_step_text(self) -> str:
        now = self.now()
        if now is None or self.finished:
            return ("All planned steps are done. If everything the user asked for is done, "
                    "call finish and put the answer or result in the summary; if something is "
                    "still missing, do that first.")
        step, tool = now
        text = f"Do step {self.current + 1} now: {step}" + (f" (use {tool})." if tool else ".")
        if tool in _REPEATABLE:
            text += (" Do this for every field the user gave a value for, one action each, "
                     "then go on to the next step.")
        return text


_TYPING_TOOLS = {"type_text", "press_keys", "save_file", "click_control", "set_control"}


_FORM_TASK = re.compile(r"\b(fill(ing)? (in|out)|complete|submit)\b|\bform\b.*\b(send|submit)\b",
                        re.I)


def is_form_task(instruction: str) -> bool:
    return bool(_FORM_TASK.search(instruction or "")) and "form" in (instruction or "").lower()


def repair_plan(steps: list[str], tools: list[str], *, launches: dict[str, str],
                asked_to_save: bool, instruction: str = "") -> tuple[list[str], list[str]]:
    """Fix plan mistakes the real model made, before it acts on them.

    launches maps app keys the user asked to open to display names ({"notepad": "Notepad"}).
    Seen with qwen3:4b: two "list the folder" steps in a row (the second is blocked as a
    repeat, so the plan never moved on); a save step nobody asked for; typing into Notepad
    before opening it, or never opening it at all.
    """
    pairs = list(zip(steps, tools, strict=True))
    # 1. The same read-only tool twice in a row is one step.
    out: list[tuple[str, str]] = []
    for step, tool in pairs:
        if out and tool and tool == out[-1][1] and tool in INFO_TOOLS | {"list_page_parts",
                                                                          "list_windows"}:
            continue
        out.append((step, tool))
    # 2. No save step unless the user asked for a file.
    if not asked_to_save:
        out = [(s, t) for s, t in out if t != "save_file"]
    # 3. Apps the user asked to open are opened before anything is typed into them.
    if launches:
        first_launch = next((i for i, (_, t) in enumerate(out) if t == "launch_app"), None)
        first_typing = next((i for i, (_, t) in enumerate(out) if t in _TYPING_TOOLS), None)
        if first_launch is not None and first_typing is not None and first_typing < first_launch:
            # Typing before the app is open: drop that early typing if it happens again
            # later, otherwise open the app first.
            later = any(t in _TYPING_TOOLS for _, t in out[first_launch + 1:])
            if later:
                out = [p for i, p in enumerate(out)
                       if not (i < first_launch and p[1] in _TYPING_TOOLS)]
            else:
                out.insert(first_typing, out.pop(first_launch))
        elif first_launch is None:
            at = first_typing if first_typing is not None else next(
                (i for i, (_, t) in enumerate(out) if t == "finish"), len(out))
            for key in sorted(launches):
                out.insert(at, (f"Open {launches[key]}", "launch_app"))
    # 4. A form to fill in and send needs its fields listed, filled and sent (a plan once
    # stopped after listing the fields, and the model then rushed and sent an empty field).
    if is_form_task(instruction):
        have = {t for _, t in out}
        end = next((i for i, (_, t) in enumerate(out) if t == "finish"), len(out))
        add = []
        if "list_page_parts" not in have:
            add.append(("List the form's fields", "list_page_parts"))
        if not have & {"fill_web_field", "choose_web_option"}:
            add.append(("Fill in every field the user gave", "fill_web_field"))
        if "click_web" not in have and re.search(r"\b(send|submit)\b", instruction, re.I):
            add.append(("Send the form", "click_web"))
        out[end:end] = add
    # 5. Something found by its look is clicked with click_found right after, when the
    # user asked for a click.
    if re.search(r"\b(click|press|tap|open)\b", instruction, re.I):
        fixed: list[tuple[str, str]] = []
        for i, (step, tool) in enumerate(out):
            fixed.append((step, tool))
            nxt = out[i + 1][1] if i + 1 < len(out) else ""
            if tool == "find_by_look" and nxt != "click_found":
                fixed.append(("Click what was found", "click_found"))
        out = [p for i, p in enumerate(fixed)
               if not (p[1] in ("click_at", "click_control") and i > 0
                       and fixed[i - 1][1] == "click_found")]
    if not out or out[-1][1] != "finish":
        out.append(("Tell the user the result", "finish"))
    return [s for s, _ in out], [t for _, t in out]
