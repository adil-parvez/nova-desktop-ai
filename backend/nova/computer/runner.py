"""Runs blocking automation calls on one dedicated thread, with timeouts.

UI Automation (COM) and Playwright's sync API are both thread-bound, so each gets
its own single worker thread. The asyncio event loop (API, WebSocket, Stop button)
is never blocked by automation.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from nova.computer.base import AutomationError

T = TypeVar("T")


def _init_com() -> None:
    if sys.platform == "win32":
        try:
            import pythoncom

            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        except Exception:  # noqa: BLE001
            pass


class ThreadRunner:
    def __init__(self, name: str, init_com: bool = False):
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name,
                                        initializer=_init_com if init_com else None)

    async def run(self, fn: Callable[..., T], *args, timeout_s: float, **kw) -> T:
        loop = asyncio.get_running_loop()
        fut = loop.run_in_executor(self._pool, lambda: fn(*args, **kw))
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError as e:
            raise AutomationError(
                f"The action did not finish within {timeout_s:.0f} seconds. "
                "The app may not be responding.") from e

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
