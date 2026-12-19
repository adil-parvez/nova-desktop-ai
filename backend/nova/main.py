"""Backend entry point. Started by Electron:

    nova-backend --port 0 --token <secret> [--data-dir PATH]

Prints one line ``NOVA_READY port=<port>`` to stdout once it is listening, so
Electron knows the port. Reads the token from NOVA_TOKEN if --token is omitted.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import socket
import sys
from pathlib import Path

import uvicorn

from nova.api.app import create_app
from nova.config import default_data_dir
from nova.services.container import build_services


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nova-backend")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--token", default=os.environ.get("NOVA_TOKEN"))
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--fake-computer", action="store_true",
                    help="Use the simulated computer (development and tests).")
    args = ap.parse_args(argv)

    token = args.token or secrets.token_urlsafe(32)
    data_dir = args.data_dir or default_data_dir()
    computer = None
    browser = None
    if args.fake_computer:
        from nova.browser.controller import FakeBrowser
        from nova.computer.fake import fake_backend

        computer, _ = fake_backend()
        browser = FakeBrowser()
    services = build_services(data_dir, computer=computer, browser=browser)
    app = create_app(services, token)
    port = args.port or _free_port()

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                            access_log=False, lifespan="on", timeout_graceful_shutdown=5)
    server = uvicorn.Server(config)
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)

    async def serve():
        task = asyncio.create_task(server.serve())
        while not server.started and not task.done():
            await asyncio.sleep(0.05)
        if server.started:
            print(f"NOVA_READY port={port}", flush=True)
        await task

    asyncio.run(serve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
