"""Real Ollama tests. Run with Ollama running and the model pulled:

    NOVA_TEST_OLLAMA=1 uv run pytest -m ollama -s tests/integration/test_real_ollama.py

Prints timings, used for the performance section of docs/TESTING.md.
"""

import asyncio
import os
import time

import pytest

from nova.ai.ollama import OllamaProvider
from nova.computer.fake import fake_backend
from nova.services.container import build_services

pytestmark = [pytest.mark.ollama,
              pytest.mark.skipif(os.environ.get("NOVA_TEST_OLLAMA") != "1",
                                 reason="set NOVA_TEST_OLLAMA=1 with Ollama running")]

MODEL = os.environ.get("NOVA_TEST_MODEL", "qwen3:4b")


async def test_model_answers_with_valid_action(tmp_path, approved):
    computer, fc = fake_backend()
    svc = build_services(tmp_path / "d", computer=computer, provider=OllamaProvider(),
                         db_path=":memory:")
    svc.settings.model.reasoning_model = MODEL
    svc.db.add_folder(str(approved))
    target = approved / "hello.txt"
    t0 = time.monotonic()
    rt = svc.engine.start(f"Open Notepad, type 'Hello from NOVA.' and save it as {target}")
    await asyncio.wait_for(rt.task, 600)
    row = svc.db.get_task(rt.id)
    print(f"\nstatus={row.status} wall={time.monotonic() - t0:.1f}s steps={len(row.steps)}")
    for s in svc.engine.stats:
        print(s)
    for st in row.steps:
        print(st.index, st.tool, st.args, st.status, (st.result or "")[:100])
    assert row.status == "completed", row.error or row.summary
    assert target.exists() and "Hello from NOVA" in target.read_text()
