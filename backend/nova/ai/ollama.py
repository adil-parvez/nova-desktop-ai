"""Ollama provider over its local HTTP API (http://127.0.0.1:11434).

We call the REST API directly with httpx so timeouts, cancellation and streaming
are fully under our control. Endpoints used: /api/version, /api/tags, /api/ps,
/api/pull, /api/delete, /api/chat.
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from nova.ai.base import (
    AIError,
    ChatMessage,
    ChatResult,
    ModelInfo,
    ModelMissing,
    ProviderStatus,
    ProviderUnavailable,
    PullProgress,
)

_NS = 1e9


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout_s: float = 180.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._transport = transport

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        t = httpx.Timeout(timeout or self.timeout_s, connect=5.0)
        # trust_env=False: never route local model traffic through a system proxy.
        return httpx.AsyncClient(base_url=self.base_url, timeout=t, transport=self._transport,
                                 trust_env=False)

    async def _request(self, method: str, path: str, *, timeout: float | None = None,
                       **kw) -> httpx.Response:
        try:
            async with self._client(timeout) as c:
                return await c.request(method, path, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ProviderUnavailable(
                "Ollama is not running. Start Ollama, or reinstall it from Settings > AI model."
            ) from e
        except httpx.ReadTimeout as e:
            raise AIError("The AI model took too long to answer.") from e

    async def status(self) -> ProviderStatus:
        try:
            r = await self._request("GET", "/api/version", timeout=5.0)
            r.raise_for_status()
            return ProviderStatus(running=True, version=r.json().get("version"))
        except ProviderUnavailable as e:
            return ProviderStatus(running=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            return ProviderStatus(running=False, error=f"Ollama check failed: {e}")

    async def list_models(self) -> list[ModelInfo]:
        r = await self._request("GET", "/api/tags", timeout=10.0)
        r.raise_for_status()
        out = []
        for m in r.json().get("models", []):
            d = m.get("details") or {}
            out.append(ModelInfo(name=m.get("name") or m.get("model"), size_bytes=m.get("size"),
                                 family=d.get("family"), parameter_size=d.get("parameter_size"),
                                 quantization=d.get("quantization_level")))
        return out

    async def loaded_models(self) -> list[str]:
        r = await self._request("GET", "/api/ps", timeout=10.0)
        r.raise_for_status()
        return [m.get("name") or m.get("model") for m in r.json().get("models", [])]

    async def pull_model(self, model: str) -> AsyncIterator[PullProgress]:
        try:
            async with self._client(timeout=3600.0) as c:
                async with c.stream("POST", "/api/pull", json={"model": model, "stream": True}) as r:
                    if r.status_code >= 400:
                        body = (await r.aread()).decode(errors="ignore")
                        raise AIError(f"Download failed: {body or r.status_code}")
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        if "error" in data:
                            raise AIError(f"Download failed: {data['error']}")
                        yield PullProgress(status=data.get("status", ""),
                                           completed=data.get("completed"), total=data.get("total"))
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ProviderUnavailable("Ollama is not running.") from e

    async def delete_model(self, model: str) -> None:
        r = await self._request("DELETE", "/api/delete", json={"model": model}, timeout=30.0)
        if r.status_code == 404:
            raise ModelMissing(model)
        r.raise_for_status()

    async def unload(self, model: str) -> None:
        """Free the model's RAM now (keep_alive=0 with an empty prompt)."""
        r = await self._request("POST", "/api/generate",
                                json={"model": model, "keep_alive": 0}, timeout=30.0)
        if r.status_code not in (200, 404):
            r.raise_for_status()

    async def vision_json(self, model: str, image_jpeg: bytes, prompt: str, schema: dict[str, Any],
                          *, num_ctx: int, keep_alive: str | None = None,
                          num_thread: int | None = None,
                          num_predict: int | None = None) -> ChatResult:
        """One image and one question to a vision model. The image goes only to the local
        Ollama server, base64 encoded in the request body, as its API expects."""
        options: dict[str, Any] = {"temperature": 0.0, "num_ctx": num_ctx}
        if num_predict:
            options["num_predict"] = num_predict
        if num_thread:
            options["num_thread"] = num_thread
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(image_jpeg).decode("ascii")]}],
            "stream": False,
            "format": schema,
            "think": False,
            "options": options,
        }
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        # Loading the vision model and reading a picture on a CPU can take minutes.
        return await self._post_chat(model, payload, timeout=max(self.timeout_s, 300.0))

    async def chat_json(self, model: str, messages: list[ChatMessage], schema: dict[str, Any], *,
                        temperature: float, num_ctx: int, think: bool = False,
                        keep_alive: str | None = None, num_thread: int | None = None,
                        num_predict: int | None = None) -> ChatResult:
        options: dict[str, Any] = {"temperature": temperature, "num_ctx": num_ctx}
        if num_predict:
            options["num_predict"] = num_predict
        if num_thread:
            options["num_thread"] = num_thread
        payload: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump() for m in messages],
            "stream": False,
            "format": schema,
            "think": think,
            "options": options,
        }
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        return await self._post_chat(model, payload)

    async def _post_chat(self, model: str, payload: dict[str, Any],
                         timeout: float | None = None) -> ChatResult:
        r = await self._request("POST", "/api/chat", json=payload, timeout=timeout)
        if r.status_code == 404:
            raise ModelMissing(model)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", r.text)
            except Exception:  # noqa: BLE001
                err = r.text
            if "not found" in str(err).lower():
                raise ModelMissing(model)
            raise AIError(f"The AI model returned an error: {err}")
        data = r.json()
        msg = data.get("message") or {}
        return ChatResult(
            content=msg.get("content", ""),
            model=data.get("model", model),
            prompt_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
            total_seconds=(data["total_duration"] / _NS) if data.get("total_duration") else None,
            load_seconds=(data["load_duration"] / _NS) if data.get("load_duration") else None,
        )
