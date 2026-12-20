"""Optional local vision model (Phase 2, package 3).

Used only when UI Automation and OCR cannot answer, for example to find a button that is
just an icon. The rule of one large model at a time holds: the reasoning model is unloaded
before the vision model loads, and the vision model is unloaded right after it answers.
Screenshots go only to the local Ollama server.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

import psutil
from pydantic import BaseModel

from nova.ai.base import AIError, VisionProvider
from nova.ai.manager import ModelManager, _same_model
from nova.config import ModelSettings


class VisionUnavailable(AIError):
    """Vision cannot run now (off, not downloaded, or too little free memory)."""


class VisionPoint(BaseModel):
    x: float      # 0..1 of the picture's width
    y: float      # 0..1 of the picture's height
    label: str    # what the vision model says it found


# Qwen3-VL gives points on a 0-1000 scale of the picture (its own grounding format).
LOCATE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "label": {"type": "string", "maxLength": 80},
        "point_2d": {"type": "array", "minItems": 2, "maxItems": 2,
                     "items": {"type": "integer", "minimum": 0, "maximum": 1000}},
    },
    "required": ["found", "label", "point_2d"],
}

ASK_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "maxLength": 600}},
    "required": ["answer"],
}

LOCATE_PROMPT = (
    "This is a screenshot of {where}. Find this on it: {description}.\n"
    "If you can see it, set found to true, set label to a few words saying what it is, and "
    "set point_2d to the [x, y] point at its centre, on a 0 to 1000 scale where [0, 0] is the "
    "top left corner of the picture and [1000, 1000] the bottom right corner.\n"
    "If you cannot see it, set found to false, label to \"\" and point_2d to [0, 0]."
)

ASK_PROMPT = (
    "This is a screenshot of {where}. Using only what you can see in the picture, answer in at "
    "most three sentences: {question}\nIf the picture does not show it, say so."
)


def free_ram_gb() -> float:
    return psutil.virtual_memory().available / 1e9


class VisionService:
    def __init__(self, provider: VisionProvider, models: ModelManager, settings: ModelSettings, *,
                 free_ram: Callable[[], float] = free_ram_gb):
        self.provider = provider
        self.models = models
        self.settings = settings
        self.free_ram = free_ram
        self.calls: list[dict] = []  # timings, for the performance report

    @property
    def enabled(self) -> bool:
        return self.settings.vision_enabled

    async def installed(self) -> bool:
        names = [m.name for m in await self.models.provider.list_models()]
        return any(_same_model(self.settings.vision_model, n) for n in names)

    async def _prepare(self) -> None:
        model = self.settings.vision_model
        if not self.enabled:
            raise VisionUnavailable("Vision is turned off. The user can turn it on in "
                                    "Settings > AI model.")
        if not await self.installed():
            raise VisionUnavailable(f"The vision model '{model}' is not downloaded. The user can "
                                    "download it in Settings > AI model.")
        # Unload the reasoning model first, and give Ollama a moment to free its memory.
        await self.models.prepare_exclusive(model)
        for _ in range(20):
            loaded = await self.models.provider.loaded_models()
            if all(_same_model(n, model) for n in loaded):
                break
            await asyncio.sleep(0.5)
        free = self.free_ram()
        need = self.settings.vision_min_free_gb
        if free < need:
            raise VisionUnavailable(
                f"Only {free:.1f} GB of memory is free, and the vision model needs about "
                f"{need:.0f} GB. Close some programs and try again.")

    async def _ask(self, image_jpeg: bytes, prompt: str, schema: dict, kind: str) -> dict:
        await self._prepare()
        ms = self.settings
        t0 = time.monotonic()
        res = await self.provider.vision_json(
            ms.vision_model, image_jpeg, prompt, schema, num_ctx=ms.vision_num_ctx,
            keep_alive="0s",  # free the memory right away; the reasoning model comes back next
            num_thread=ms.num_thread, num_predict=300)
        self.calls.append({"kind": kind, "wall_s": time.monotonic() - t0,
                           "prompt_tokens": res.prompt_tokens, "load_s": res.load_seconds})
        try:
            data = json.loads(res.content)
        except json.JSONDecodeError as e:
            raise AIError(f"The vision model gave an unreadable answer: {e}") from e
        if not isinstance(data, dict):
            raise AIError("The vision model gave an unreadable answer.")
        return data

    async def locate(self, image_jpeg: bytes, description: str, where: str) -> VisionPoint | None:
        data = await self._ask(image_jpeg, LOCATE_PROMPT.format(where=where,
                                                                description=description),
                               LOCATE_SCHEMA, "locate")
        point = data.get("point_2d")
        if not data.get("found") or not isinstance(point, list) or len(point) != 2:
            return None
        try:
            x, y = (float(v) for v in point)
        except (TypeError, ValueError):
            return None
        if not (0 <= x <= 1000 and 0 <= y <= 1000) or (x == 0 and y == 0):
            return None
        return VisionPoint(x=x / 1000, y=y / 1000, label=str(data.get("label") or description)[:80])

    async def ask(self, image_jpeg: bytes, question: str, where: str) -> str:
        data = await self._ask(image_jpeg, ASK_PROMPT.format(where=where, question=question),
                               ASK_SCHEMA, "ask")
        return str(data.get("answer") or "").strip()
