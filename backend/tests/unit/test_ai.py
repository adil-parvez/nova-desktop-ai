import json

import httpx
import pytest
import respx

from nova.ai.base import AIError, ChatMessage, ModelMissing, ProviderUnavailable
from nova.ai.manager import ModelManager, _same_model
from nova.ai.ollama import OllamaProvider
from nova.config import ModelSettings
from tests.conftest import ScriptedProvider

BASE = "http://127.0.0.1:11434"


@respx.mock
async def test_status_running_and_down():
    respx.get(f"{BASE}/api/version").mock(return_value=httpx.Response(200, json={"version": "0.13"}))
    st = await OllamaProvider(BASE).status()
    assert st.running and st.version == "0.13"
    respx.get(f"{BASE}/api/version").mock(side_effect=httpx.ConnectError("refused"))
    st = await OllamaProvider(BASE).status()
    assert not st.running and "not running" in st.error


@respx.mock
async def test_list_and_loaded():
    respx.get(f"{BASE}/api/tags").mock(return_value=httpx.Response(200, json={"models": [
        {"name": "qwen3:4b", "size": 2_500_000_000,
         "details": {"family": "qwen3", "parameter_size": "4.0B", "quantization_level": "Q4_K_M"}}]}))
    respx.get(f"{BASE}/api/ps").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "qwen3:4b"}]}))
    p = OllamaProvider(BASE)
    [m] = await p.list_models()
    assert m.name == "qwen3:4b" and m.quantization == "Q4_K_M"
    assert await p.loaded_models() == ["qwen3:4b"]


@respx.mock
async def test_chat_json_payload_and_result():
    route = respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(200, json={
        "model": "qwen3:4b", "message": {"role": "assistant", "content": '{"a": 1}'},
        "prompt_eval_count": 50, "eval_count": 5, "total_duration": 2_000_000_000,
        "load_duration": 500_000_000}))
    res = await OllamaProvider(BASE).chat_json(
        "qwen3:4b", [ChatMessage(role="user", content="hi")], {"type": "object"},
        temperature=0.2, num_ctx=8192, think=False, keep_alive="10m", num_thread=4)
    body = json.loads(route.calls[0].request.content)
    assert body["format"] == {"type": "object"} and body["think"] is False
    assert body["options"] == {"temperature": 0.2, "num_ctx": 8192, "num_thread": 4}
    assert body["keep_alive"] == "10m" and body["stream"] is False
    assert res.content == '{"a": 1}' and res.total_seconds == 2.0 and res.load_seconds == 0.5


@respx.mock
async def test_chat_model_missing_and_errors():
    p = OllamaProvider(BASE)
    msgs = [ChatMessage(role="user", content="hi")]
    respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(
        404, json={"error": "model 'qwen3:4b' not found"}))
    with pytest.raises(ModelMissing):
        await p.chat_json("qwen3:4b", msgs, {}, temperature=0, num_ctx=2048)
    respx.post(f"{BASE}/api/chat").mock(return_value=httpx.Response(500, json={"error": "boom"}))
    with pytest.raises(AIError, match="boom"):
        await p.chat_json("qwen3:4b", msgs, {}, temperature=0, num_ctx=2048)
    respx.post(f"{BASE}/api/chat").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ProviderUnavailable):
        await p.chat_json("qwen3:4b", msgs, {}, temperature=0, num_ctx=2048)
    respx.post(f"{BASE}/api/chat").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(AIError, match="too long"):
        await p.chat_json("qwen3:4b", msgs, {}, temperature=0, num_ctx=2048)


@respx.mock
async def test_pull_streams_progress_and_errors():
    lines = "\n".join(json.dumps(x) for x in [
        {"status": "pulling manifest"}, {"status": "downloading", "completed": 5, "total": 10},
        {"status": "success"}])
    respx.post(f"{BASE}/api/pull").mock(return_value=httpx.Response(200, text=lines))
    got = [p async for p in OllamaProvider(BASE).pull_model("qwen3:4b")]
    assert [g.status for g in got] == ["pulling manifest", "downloading", "success"]
    respx.post(f"{BASE}/api/pull").mock(return_value=httpx.Response(200, text='{"error":"no space"}'))
    with pytest.raises(AIError, match="no space"):
        _ = [p async for p in OllamaProvider(BASE).pull_model("qwen3:4b")]


@respx.mock
async def test_delete_missing():
    respx.delete(f"{BASE}/api/delete").mock(return_value=httpx.Response(404))
    with pytest.raises(ModelMissing):
        await OllamaProvider(BASE).delete_model("nope")


def test_same_model():
    assert _same_model("qwen3", "qwen3:latest")
    assert not _same_model("qwen3:4b", "qwen3:8b")


async def test_manager_readiness_and_exclusive():
    prov = ScriptedProvider(models=("gemma3:4b",))
    m = ModelManager(prov, ModelSettings())
    r = await m.readiness()
    assert r.provider_running and not r.model_installed
    with pytest.raises(ModelMissing):
        await m.ensure_ready()
    prov.models.append("qwen3:4b")
    prov.loaded = ["gemma3:4b", "qwen3:4b"]
    await m.ensure_ready()
    await m.prepare_exclusive("qwen3:4b")
    assert prov.unloaded == ["gemma3:4b"]
    prov.running = False
    with pytest.raises(ProviderUnavailable):
        await m.ensure_ready()


async def test_manager_single_download():
    prov = ScriptedProvider(models=())
    m = ModelManager(prov, ModelSettings())
    got = [p.status async for p in m.pull("qwen3:4b")]
    assert got[-1] == "success" and "qwen3:4b" in prov.models and m.active_pull is None
