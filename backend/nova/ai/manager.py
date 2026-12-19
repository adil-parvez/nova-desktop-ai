"""Model manager: readiness checks, the one-large-model-at-a-time rule, downloads."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from pydantic import BaseModel

from nova.ai.base import ModelMissing, ProviderUnavailable, PullProgress, ReasoningProvider
from nova.config import ModelSettings


class ModelReadiness(BaseModel):
    provider_running: bool
    provider_version: str | None = None
    model: str
    model_installed: bool
    loaded_models: list[str] = []
    message: str


def _same_model(a: str, b: str) -> bool:
    """'qwen3:4b' == 'qwen3:4b'; 'qwen3' == 'qwen3:latest'."""
    def norm(x: str) -> str:
        return x if ":" in x else f"{x}:latest"
    return norm(a) == norm(b)


class ModelManager:
    def __init__(self, provider: ReasoningProvider, settings: ModelSettings):
        self.provider = provider
        self.settings = settings
        self._lock = asyncio.Lock()
        self.active_pull: str | None = None

    async def readiness(self) -> ModelReadiness:
        model = self.settings.reasoning_model
        st = await self.provider.status()
        if not st.running:
            return ModelReadiness(provider_running=False, model=model, model_installed=False,
                                  message=st.error or "Ollama is not running.")
        installed = [m.name for m in await self.provider.list_models()]
        ok = any(_same_model(model, n) for n in installed)
        loaded = await self.provider.loaded_models()
        msg = "Ready." if ok else f"The model '{model}' needs to be downloaded."
        return ModelReadiness(provider_running=True, provider_version=st.version, model=model,
                              model_installed=ok, loaded_models=loaded, message=msg)

    async def ensure_ready(self) -> None:
        r = await self.readiness()
        if not r.provider_running:
            raise ProviderUnavailable(r.message)
        if not r.model_installed:
            raise ModelMissing(r.model)

    async def prepare_exclusive(self, model: str) -> None:
        """Unload every other loaded model so only ``model`` occupies RAM."""
        async with self._lock:
            for name in await self.provider.loaded_models():
                if not _same_model(name, model):
                    await self.provider.unload(name)

    async def pull(self, model: str) -> AsyncIterator[PullProgress]:
        if self.active_pull:
            raise RuntimeError(f"Already downloading {self.active_pull}.")
        self.active_pull = model
        try:
            async for p in self.provider.pull_model(model):
                yield p
        finally:
            self.active_pull = None

    @property
    def keep_alive(self) -> str:
        return f"{self.settings.keep_alive_minutes}m"
