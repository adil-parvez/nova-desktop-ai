"""Tool framework. The model can only act through registered tools with validated inputs."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from nova.browser.controller import BrowserController
from nova.computer.base import ComputerBackend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.paths import FolderGuard


class Risk(str, Enum):
    SAFE = "safe"          # runs without asking
    CONFIRM = "confirm"    # needs the user's approval first
    DENY = "deny"          # never runs


class Assessment(BaseModel):
    risk: Risk
    description: str       # plain-language description shown on approval cards and logs
    deny_reason: str | None = None


class ToolResult(BaseModel):
    ok: bool
    message: str
    verified: bool | None = None  # True: effect confirmed; False: could not confirm; None: n/a
    data: dict[str, Any] = {}


@dataclass
class ToolContext:
    task_id: str
    computer: ComputerBackend
    automation: ThreadRunner
    browser: BrowserController
    browser_runner: ThreadRunner
    settings: AppSettings
    folders: FolderGuard
    data_dir: Path
    cancel: threading.Event = field(default_factory=threading.Event)
    # Windows NOVA opened during this task. Typing into any other window needs approval.
    opened_windows: set[int] = field(default_factory=set)
    instruction: str = ""
    web_page_opened: bool = False  # set by open_web_page in this task
    launched_apps: set[str] = field(default_factory=set)  # app keys launch_app succeeded for
    typed: set[tuple[int, str]] = field(default_factory=set)  # (window, text) typed and verified
    saved: bool = False  # save_file succeeded in this task
    # Window where NOVA last pressed ctrl+a: typing or deleting there would replace everything.
    all_selected: int | None = None
    # Forms NOVA already warned about (empty fields); a second click sends anyway.
    warned_forms: set[str] = field(default_factory=set)
    form_checks: dict[str, int] = field(default_factory=dict)  # form -> wrong-value refusals
    form_sent: bool = False  # a form's submit button was clicked in this task
    vision: Any = None  # VisionService when the optional vision model is set up
    found: Any = None   # FoundTarget from the last find_by_look, for click_found

    async def auto(self, fn, *args, timeout_s: float | None = None, **kw):
        return await self.automation.run(
            fn, *args, timeout_s=timeout_s or self.settings.agent.action_timeout_s, **kw)

    async def web(self, fn, *args, timeout_s: float | None = None, **kw):
        return await self.browser_runner.run(
            fn, *args, timeout_s=timeout_s or max(45.0, self.settings.agent.action_timeout_s), **kw)


class Tool:
    name: ClassVar[str]
    summary: ClassVar[str]           # one line for the model's tool list
    Args: ClassVar[type[BaseModel]]

    async def assess(self, args: BaseModel, ctx: ToolContext) -> Assessment:
        return Assessment(risk=Risk.SAFE, description=self.describe(args))

    def describe(self, args: BaseModel) -> str:
        return f"{self.name} {args.model_dump()}"

    async def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:  # pragma: no cover
        raise NotImplementedError


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools: dict[str, Tool] = {}
        for t in tools:
            if t.name in self._tools:
                raise ValueError(f"Duplicate tool {t.name}")
            self._tools[t.name] = t

    def names(self) -> list[str]:
        return list(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def parse(self, name: str, raw_args: Any) -> tuple[Tool, BaseModel]:
        """Validate a model-proposed call. Raises ValueError with a message for the model."""
        tool = self._tools.get(name)
        if tool is None:
            raise ValueError(f"Unknown tool '{name}'. Use one of: {', '.join(self._tools)}.")
        if raw_args is None:
            raw_args = {}
        if not isinstance(raw_args, dict):
            raise ValueError(f"Arguments for {name} must be a JSON object.")
        try:
            return tool, tool.Args.model_validate(raw_args)
        except ValidationError as e:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'args'}: {err['msg']}" for err in e.errors())
            raise ValueError(f"Invalid arguments for {name}: {problems}") from e

    def _subset(self, names: list[str] | None) -> list[Tool]:
        if names is None:
            return list(self._tools.values())
        return [t for n, t in self._tools.items() if n in names]

    def prompt_listing(self, names: list[str] | None = None) -> str:
        lines = []
        for t in self._subset(names):
            props = t.Args.model_json_schema().get("properties", {})
            sig = ", ".join(f"{k}: {v.get('type', 'any')}" for k, v in props.items())
            lines.append(f"- {t.name}({sig}): {t.summary}")
        return "\n".join(lines)

    def action_schema(self, names: list[str] | None = None) -> dict:
        """JSON Schema for one agent action, used to constrain the model's output.

        With names, only those tools can be chosen (a shorter menu for the small model)."""
        variants = []
        for t in self._subset(names):
            s = t.Args.model_json_schema()
            s.pop("title", None)
            for p in s.get("properties", {}).values():
                p.pop("title", None)
            s.setdefault("properties", {})
            s["type"] = "object"
            variants.append({
                "type": "object",
                "properties": {"tool": {"type": "string", "const": t.name}, "args": s},
                "required": ["tool", "args"],
            })
        return {
            "type": "object",
            "properties": {
                # Length caps: on a real PC long "thought" text made replies hit the token
                # limit and get retried (20-70 s each).
                "thought": {"type": "string", "maxLength": 240,
                            "description": "One short sentence of reasoning."},
                "action": {"anyOf": variants},
                "expect": {"type": "string", "maxLength": 200,
                           "description": "What should be true after the action."},
            },
            "required": ["thought", "action", "expect"],
        }
