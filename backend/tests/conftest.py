# ruff: noqa: E402  (the trash folder must be set before send2trash is imported)
from __future__ import annotations

import json
import os
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

# On Linux, send2trash reads XDG_DATA_HOME once, when first imported, so every test that
# deletes files shares one trash folder, outside the user's real home.
TRASH_HOME = Path(tempfile.mkdtemp(prefix="nova-test-xdg-"))
os.environ["XDG_DATA_HOME"] = str(TRASH_HOME)

from nova.ai.base import (
    AIError,
    ChatMessage,
    ChatResult,
    ModelInfo,
    ModelMissing,
    ProviderStatus,
    PullProgress,
)
from nova.browser.controller import FakeBrowser, PageText
from nova.computer.fake import fake_backend
from nova.services.container import build_services


class ScriptedProvider:
    """A fake reasoning model that returns pre-written replies in order."""

    name = "scripted"

    def __init__(self, replies: list | None = None, *, running: bool = True,
                 models: tuple[str, ...] = ("qwen3:4b",), delay: float = 0.0):
        self.replies = list(replies or [])
        self.running = running
        self.models = list(models)
        self.loaded: list[str] = []
        self.calls: list[dict] = []
        self.unloaded: list[str] = []
        self.delay = delay

    async def status(self):
        return ProviderStatus(running=self.running, version="test" if self.running else None,
                              error=None if self.running else "Ollama is not running.")

    async def list_models(self):
        return [ModelInfo(name=m) for m in self.models]

    async def loaded_models(self):
        return list(self.loaded)

    async def pull_model(self, model: str) -> AsyncIterator[PullProgress]:
        yield PullProgress(status="pulling", completed=1, total=2)
        self.models.append(model)
        yield PullProgress(status="success")

    async def delete_model(self, model):
        if model not in self.models:
            raise ModelMissing(model)
        self.models.remove(model)

    async def unload(self, model):
        self.unloaded.append(model)
        self.loaded = [m for m in self.loaded if m != model]

    async def chat_json(self, model, messages: list[ChatMessage], schema, **kw):
        import asyncio

        self.calls.append({"model": model, "messages": messages, "schema": schema, **kw})
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.replies:
            raise AIError("Scripted provider ran out of replies")
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        if model not in self.loaded:
            self.loaded.append(model)
        content = r if isinstance(r, str) else json.dumps(r)
        return ChatResult(content=content, model=model, prompt_tokens=100, output_tokens=20)


class ScriptedVisionProvider(ScriptedProvider):
    """Also serves a vision model. ``look`` answers each picture question: a function of
    the prompt that returns the reply dict (point_2d on Qwen3-VL's 0-1000 scale)."""

    def __init__(self, replies=None, *, look=None, **kw):
        kw.setdefault("models", ("qwen3:4b", "qwen3-vl:4b"))
        super().__init__(replies, **kw)
        self.look = look or (lambda prompt: {"found": False, "label": "", "point_2d": [0, 0]})
        self.vision_calls: list[dict] = []

    async def vision_json(self, model, image_jpeg, prompt, schema, **kw):
        # The rule of one large model at a time: nothing else may be loaded now.
        self.vision_calls.append({"model": model, "prompt": prompt, "schema": schema,
                                  "image_bytes": len(image_jpeg), "loaded": list(self.loaded),
                                  **kw})
        reply = self.look(prompt)
        return ChatResult(content=json.dumps(reply), model=model, prompt_tokens=900,
                          output_tokens=20)


def plan(*steps: str, clarification: str = "") -> dict:
    return {"goal": "test", "steps": list(steps), "clarification": clarification}


def act(tool: str, **args) -> dict:
    return {"thought": f"use {tool}", "action": {"tool": tool, "args": args}, "expect": "ok"}


def finish(summary: str = "All done.", status: str = "done") -> dict:
    return act("finish", status=status, summary=summary)


@pytest.fixture(autouse=True)
def _no_real_recycle_bin(monkeypatch):
    """On Windows and macOS send2trash uses the real Recycle Bin / Trash; tests must not
    fill the user's (seen on the PC: 12 test files). Move "deleted" items to a temp folder."""
    import sys

    if sys.platform.startswith("linux"):
        return  # Linux already uses TRASH_HOME
    import shutil
    import uuid

    import send2trash

    def fake(path):
        dest = TRASH_HOME / f"{uuid.uuid4().hex[:8]}-{Path(path).name}"
        shutil.move(str(path), dest)

    monkeypatch.setattr(send2trash, "send2trash", fake)


@pytest.fixture
def approved(tmp_path: Path) -> Path:
    d = tmp_path / "Approved"
    d.mkdir()
    return d


@pytest.fixture
def make_services(tmp_path: Path, approved: Path):
    def _make(replies=None, *, provider=None, fake_kw=None, pages=None):
        computer, fc = fake_backend(**(fake_kw or {}))
        browser = FakeBrowser(pages or {
            "example.com": PageText(url="https://example.com/", title="Example Domain",
                                    text="Example Domain\nThis domain is for use in examples."),
        })
        prov = provider or ScriptedProvider(replies)
        svc = build_services(tmp_path / "data", computer=computer, browser=browser, provider=prov,
                             db_path=":memory:")
        svc.db.add_folder(str(approved.resolve()))
        svc.settings.agent.action_timeout_s = 5
        svc.settings.agent.approval_timeout_s = 3
        return svc, fc, prov
    return _make
