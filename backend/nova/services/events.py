"""In-process event bus. The WebSocket endpoint forwards these events to the UI."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any


class EventBus:
    def __init__(self, max_queue: int = 1000):
        self._subs: set[asyncio.Queue] = set()
        self._max = max_queue
        self.history: list[dict] = []  # last events, for tests and late subscribers

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._max)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    async def publish(self, type_: str, payload: dict[str, Any]) -> None:
        evt = {"type": type_, "at": datetime.now(UTC).isoformat(), "data": payload}
        self.history.append(evt)
        if len(self.history) > 500:
            del self.history[:100]
        for q in list(self._subs):
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                # A stuck UI connection must never block the agent.
                pass
