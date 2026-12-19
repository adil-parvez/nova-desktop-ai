"""Backend with a scripted model and the simulated computer, for UI end-to-end tests.

Used only by desktop/tests/e2e/smoke.mjs. Never shipped. Accepts the same
arguments as nova-backend (--port, --data-dir; token from NOVA_TOKEN).
"""

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import uvicorn  # noqa: E402

from nova.api.app import create_app  # noqa: E402
from nova.browser.controller import FakeBrowser  # noqa: E402
from nova.computer.fake import fake_backend  # noqa: E402
from nova.services.container import build_services  # noqa: E402
from tests.conftest import ScriptedProvider, act, finish, plan  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--data-dir", type=Path, default=Path(tempfile.mkdtemp(prefix="nova-e2e-")))
    ap.add_argument("--fake-computer", action="store_true")
    args = ap.parse_args()
    approved = args.data_dir / "Approved"
    approved.mkdir(parents=True, exist_ok=True)
    provider = ScriptedProvider([
        plan("Open Notepad", "Type the sentence", "Save the file"),
        act("launch_app", app="notepad"),
        act("type_text", text="Hello from NOVA."),
        act("click_at", x=200, y=300),
        act("save_file", path=str(approved / "hello.txt")),
        finish("I opened Notepad, typed your sentence and saved it as hello.txt."),
    ], delay=0.3)
    computer, _ = fake_backend()
    svc = build_services(args.data_dir, computer=computer, browser=FakeBrowser(), provider=provider)
    svc.db.add_folder(str(approved.resolve()))
    app = create_app(svc, os.environ["NOVA_TOKEN"])
    import socket
    port = args.port
    if not port:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))

    async def serve():
        t = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        print(f"NOVA_READY port={port}", flush=True)
        await t

    asyncio.run(serve())


if __name__ == "__main__":
    main()
