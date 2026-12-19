"""Approval broker: pauses an action until the user approves or denies it in the UI."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

Decision = Literal["approved", "denied", "cancelled", "timeout"]


class ApprovalRequest(BaseModel):
    id: str
    task_id: str
    tool: str
    args: dict
    description: str
    reason: str | None = None


@dataclass
class _Pending:
    request: ApprovalRequest
    future: asyncio.Future = field(repr=False)


class ApprovalBroker:
    def __init__(self, publish):
        self._publish = publish  # async callable(event_type, payload)
        self._pending: dict[str, _Pending] = {}

    def pending(self) -> list[ApprovalRequest]:
        return [p.request for p in self._pending.values()]

    async def request(self, task_id: str, tool: str, args: dict, description: str,
                      reason: str | None, timeout_s: float = 600.0) -> Decision:
        req = ApprovalRequest(id=str(uuid.uuid4()), task_id=task_id, tool=tool, args=args,
                              description=description, reason=reason)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[req.id] = _Pending(req, fut)
        await self._publish("approval.requested", req.model_dump())
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError:
            return "timeout"
        finally:
            self._pending.pop(req.id, None)
            await self._publish("approval.closed", {"id": req.id, "task_id": task_id})

    def resolve(self, approval_id: str, approved: bool) -> bool:
        p = self._pending.get(approval_id)
        if p is None or p.future.done():
            return False
        p.future.set_result("approved" if approved else "denied")
        return True

    def cancel_task(self, task_id: str) -> None:
        for p in list(self._pending.values()):
            if p.request.task_id == task_id and not p.future.done():
                p.future.set_result("cancelled")
