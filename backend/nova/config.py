"""Application paths and user-editable settings.

Settings are stored in the local SQLite database (see services/db.py) as one JSON
document, validated by the ``AppSettings`` Pydantic model. Nothing is sent anywhere.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


def default_data_dir() -> Path:
    """Per-user data folder: %LOCALAPPDATA%\\NOVA on Windows, XDG data dir elsewhere."""
    override = os.environ.get("NOVA_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "NOVA"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "nova"


DEFAULT_VISION_MODEL = "qwen3-vl:4b"


class ModelSettings(BaseModel):
    reasoning_model: str = "qwen3:4b"
    # Optional vision model (Phase 2). Off by default; used only when UI Automation and OCR
    # cannot answer, and only after the reasoning model is unloaded (one large model at a time).
    vision_enabled: bool = False
    vision_model: str = DEFAULT_VISION_MODEL
    vision_min_free_gb: float = Field(4.0, ge=0.0, le=64.0)
    vision_max_width: int = Field(1024, ge=320, le=2048)
    vision_num_ctx: int = Field(4096, ge=2048, le=16384)
    ollama_url: str = "http://127.0.0.1:11434"
    num_ctx: int = Field(8192, ge=2048, le=32768)
    temperature_step: float = Field(0.2, ge=0.0, le=1.0)
    temperature_plan: float = Field(0.4, ge=0.0, le=1.0)
    think_for_planning: bool = False
    keep_alive_minutes: int = Field(10, ge=0, le=120)
    num_thread: int | None = Field(None, ge=1, le=64)
    request_timeout_s: float = Field(120.0, ge=10, le=1800)
    # Caps rambling replies. 400 cut off at least 12 replies on a real PC (type_text with a
    # paragraph needs more); short replies are not slowed down by a higher cap.
    max_reply_tokens: int = Field(1000, ge=64, le=4096)

    @field_validator("vision_model", mode="before")
    @classmethod
    def _vision_default(cls, v):
        return v or DEFAULT_VISION_MODEL  # saved by NOVA 0.1 as null


class AgentSettings(BaseModel):
    max_actions: int = Field(25, ge=1, le=200)
    task_timeout_s: float = Field(600.0, ge=10, le=3600)
    action_timeout_s: float = Field(30.0, ge=1, le=600)
    approval_timeout_s: float = Field(600.0, ge=1, le=3600)
    max_consecutive_failures: int = Field(3, ge=1, le=20)
    max_invalid_model_replies: int = Field(3, ge=1, le=10)
    history_steps_in_prompt: int = Field(6, ge=1, le=30)
    observation_char_budget: int = Field(2500, ge=200, le=20000)


class ScreenSettings(BaseModel):
    screenshot_max_width: int = Field(1280, ge=320, le=7680)
    screenshot_jpeg_quality: int = Field(70, ge=20, le=95)
    keep_screenshots: int = Field(200, ge=0, le=10000)


class BrowserSettings(BaseModel):
    # {query} is replaced by the search words. DuckDuckGo needs no account and its
    # HTML results page is short and simple for a small model to read.
    search_url: str = Field("https://html.duckduckgo.com/html/?q={query}", min_length=10,
                            max_length=500, pattern=r"^https?://.*\{query\}")
    snapshot_char_budget: int = Field(3000, ge=500, le=20000)


SETTINGS_VERSION = 2


class AppSettings(BaseModel):
    # Bumped when a default changes in a way saved settings should pick up (see upgrade_settings).
    version: int = SETTINGS_VERSION
    model: ModelSettings = ModelSettings()
    agent: AgentSettings = AgentSettings()
    screen: ScreenSettings = ScreenSettings()
    browser: BrowserSettings = BrowserSettings()
    theme: str = Field("system", pattern="^(system|dark|light)$")
    start_with_windows: bool = False
    # Apps the agent may launch. Keys are friendly names the model uses.
    allowed_apps: list[str] = Field(
        default_factory=lambda: ["notepad", "calculator", "chrome", "edge", "explorer"]
    )


def upgrade_settings(data: dict) -> dict:
    """Bring settings saved by an older NOVA up to date, keeping the user's own choices."""
    version = int(data.get("version", 1) or 1)
    if version < 2:
        model = data.setdefault("model", {})
        if model.get("max_reply_tokens") == 400:  # old default cut off real replies
            model["max_reply_tokens"] = 1000
    data["version"] = SETTINGS_VERSION
    return data

