"""Builds and owns every backend service. One instance per backend process."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from nova.agent.engine import AgentEngine
from nova.ai.base import ReasoningProvider
from nova.ai.manager import ModelManager
from nova.ai.ollama import OllamaProvider
from nova.ai.vision import VisionService
from nova.browser.controller import BrowserController, FakeBrowser, PlaywrightBrowser
from nova.computer.base import ComputerBackend
from nova.config import AppSettings
from nova.security.approvals import ApprovalBroker
from nova.services.db import Database
from nova.services.events import EventBus
from nova.tools.builtin import default_registry


@dataclass
class Services:
    data_dir: Path
    db: Database
    bus: EventBus
    settings: AppSettings
    provider: ReasoningProvider
    models: ModelManager
    approvals: ApprovalBroker
    computer: ComputerBackend
    browser: BrowserController
    engine: AgentEngine
    vision: VisionService | None = None

    def apply_settings(self, s: AppSettings) -> None:
        """Settings objects are shared by reference, so update them in place."""
        for section in ("model", "agent", "screen", "browser"):
            target = getattr(self.settings, section)
            for k, v in getattr(s, section).model_dump().items():
                setattr(target, k, v)
        for k in ("theme", "start_with_windows", "allowed_apps"):
            setattr(self.settings, k, getattr(s, k))
        if isinstance(self.provider, OllamaProvider):
            self.provider.base_url = self.settings.model.ollama_url.rstrip("/")
            self.provider.timeout_s = self.settings.model.request_timeout_s
        self.db.save_settings(self.settings)


def build_services(data_dir: Path, *, computer: ComputerBackend | None = None,
                   browser: BrowserController | None = None,
                   provider: ReasoningProvider | None = None,
                   db_path: Path | str | None = None) -> Services:
    data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_path or data_dir / "nova.db")
    db.mark_interrupted_tasks()
    settings = db.load_settings()
    bus = EventBus()
    if provider is None:
        provider = OllamaProvider(settings.model.ollama_url, settings.model.request_timeout_s)
    models = ModelManager(provider, settings.model)
    approvals = ApprovalBroker(bus.publish)
    if computer is None:
        if sys.platform == "win32":
            from nova.computer.windows import windows_backend

            computer = windows_backend()
        else:
            from nova.computer.fake import fake_backend

            computer, _ = fake_backend()
    if browser is None:
        browser = PlaywrightBrowser(data_dir / "browser-profile") if sys.platform == "win32" \
            else FakeBrowser()
    # The vision model is served by the same local provider when it can take pictures.
    vision = VisionService(provider, models, settings.model) \
        if hasattr(provider, "vision_json") else None
    engine = AgentEngine(db=db, bus=bus, approvals=approvals, models=models,
                         registry=default_registry(), computer=computer, browser=browser,
                         settings=settings, data_dir=data_dir, vision=vision)
    return Services(data_dir=data_dir, db=db, bus=bus, settings=settings, provider=provider,
                    models=models, approvals=approvals, computer=computer, browser=browser,
                    engine=engine, vision=vision)
