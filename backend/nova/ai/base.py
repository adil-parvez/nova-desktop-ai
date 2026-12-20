"""Provider-independent interfaces for local AI.

Reasoning and vision are separate interfaces on purpose: a text-only model is
never handed an image, and the agent engine does not care which runtime serves it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatResult(BaseModel):
    content: str
    model: str
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    total_seconds: float | None = None
    load_seconds: float | None = None


class ModelInfo(BaseModel):
    name: str
    size_bytes: int | None = None
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None


class PullProgress(BaseModel):
    status: str
    completed: int | None = None
    total: int | None = None


class ProviderStatus(BaseModel):
    running: bool
    version: str | None = None
    error: str | None = None


class AIError(Exception):
    """Base class for AI provider errors shown to the user in plain language."""


class ProviderUnavailable(AIError):
    pass


class ModelMissing(AIError):
    def __init__(self, model: str):
        super().__init__(f"The AI model '{model}' is not downloaded yet.")
        self.model = model


@runtime_checkable
class ReasoningProvider(Protocol):
    name: str

    async def status(self) -> ProviderStatus: ...

    async def list_models(self) -> list[ModelInfo]: ...

    async def loaded_models(self) -> list[str]: ...

    def pull_model(self, model: str) -> AsyncIterator[PullProgress]: ...

    async def delete_model(self, model: str) -> None: ...

    async def unload(self, model: str) -> None: ...

    async def chat_json(
        self,
        model: str,
        messages: list[ChatMessage],
        schema: dict[str, Any],
        *,
        temperature: float,
        num_ctx: int,
        think: bool = False,
        keep_alive: str | None = None,
        num_thread: int | None = None,
        num_predict: int | None = None,
    ) -> ChatResult:
        """Chat and force the reply to match ``schema`` (JSON Schema)."""
        ...


@runtime_checkable
class VisionProvider(Protocol):
    """Kept separate so reasoning models never receive images."""

    async def vision_json(
        self,
        model: str,
        image_jpeg: bytes,
        prompt: str,
        schema: dict[str, Any],
        *,
        num_ctx: int,
        keep_alive: str | None = None,
        num_thread: int | None = None,
        num_predict: int | None = None,
    ) -> ChatResult:
        """Ask a vision model about one image and force the reply to match ``schema``."""
        ...
