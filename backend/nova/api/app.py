"""Local HTTP + WebSocket API used by the Electron UI.

Security: binds to 127.0.0.1 only (see main.py), every request must carry the
per-launch token that only Electron knows, and the Host header must be local
(prevents DNS-rebinding attacks from web pages).
"""

from __future__ import annotations

import asyncio
import hmac
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from nova import __version__
from nova.ai.base import AIError, ProviderUnavailable
from nova.ai.manager import _same_model
from nova.config import AppSettings
from nova.security.paths import PathRejected, resolve
from nova.services import hardware
from nova.services.container import Services

LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}
SHOT_NAME = re.compile(r"^[0-9a-f-]{36}-[0-9a-f]{8}\.jpg$")


class TaskIn(BaseModel):
    instruction: str = Field(..., min_length=1, max_length=4000)


class ApprovalIn(BaseModel):
    approved: bool


class FolderIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)


class ModelIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:/-]+$")


def _task_dict(row, with_steps: bool = False) -> dict:
    d = {"id": row.id, "instruction": row.instruction, "status": row.status, "plan": row.plan,
         "summary": row.summary, "error": row.error,
         "created_at": _iso(row.created_at),
         "finished_at": _iso(row.finished_at)}
    if with_steps:
        d["steps"] = [{"id": s.id, "index": s.index, "tool": s.tool, "args": s.args,
                       "reason": s.reason, "status": s.status, "result": s.result,
                       "screenshot": Path(s.screenshot).name if s.screenshot else None,
                       "started_at": _iso(s.started_at)}
                      for s in row.steps]
    return d


def _iso(dt: datetime | None) -> str | None:
    """Timestamps are stored as naive UTC; send them with the zone so the UI shows local
    time (History was 6 hours behind on a PC in UTC+6)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.isoformat()


def create_app(services: Services, token: str) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        yield
        await services.engine.shutdown()

    app = FastAPI(title="NOVA backend", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(null|file://.*|http://(localhost|127\.0\.0\.1)(:\d+)?)$",
        allow_methods=["*"], allow_headers=["*"],
    )

    @app.middleware("http")
    async def local_host_only(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Forbidden host"}, status_code=403)
        return await call_next(request)

    def auth(x_nova_token: str | None = Header(None)) -> None:
        if not x_nova_token or not hmac.compare_digest(x_nova_token, token):
            raise HTTPException(401, "Missing or wrong token")

    s = services
    api = Depends(auth)

    # ------------------------------------------------------------ status
    @app.get("/api/health", dependencies=[api])
    async def health():
        return {"ok": True, "version": __version__, "computer": s.computer.name}

    @app.get("/api/status", dependencies=[api])
    async def status():
        readiness = await s.models.readiness()
        cur = s.engine.current
        return {"model": readiness.model_dump(),
                "current_task": {"id": cur.id, "status": cur.status, "instruction": cur.instruction}
                if cur else None,
                "pending_approvals": [a.model_dump() for a in s.approvals.pending()],
                "usage": hardware.process_usage(),
                "computer": s.computer.name,
                "downloading": s.models.active_pull}

    @app.get("/api/hardware", dependencies=[api])
    async def hw():
        return hardware.collect(s.data_dir).model_dump()

    @app.get("/api/stats", dependencies=[api])
    async def stats():
        return {"model_calls": s.engine.stats[-100:]}

    # ------------------------------------------------------------ settings
    @app.get("/api/settings", dependencies=[api])
    async def get_settings():
        return s.settings.model_dump()

    @app.put("/api/settings", dependencies=[api])
    async def put_settings(new: AppSettings):
        s.apply_settings(new)
        return s.settings.model_dump()

    # ------------------------------------------------------------ approved folders
    @app.get("/api/folders", dependencies=[api])
    async def folders():
        return {"folders": s.db.list_folders()}

    @app.post("/api/folders", dependencies=[api])
    async def add_folder(body: FolderIn):
        try:
            p = resolve(body.path)
        except PathRejected as e:
            raise HTTPException(400, str(e)) from e
        if not p.is_dir():
            raise HTTPException(400, f"'{p}' is not an existing folder.")
        if p == Path(p.anchor):
            raise HTTPException(400, "A whole drive cannot be approved. Choose a folder.")
        s.db.add_folder(str(p))
        s.db.audit("folder.approved", {"path": str(p)})
        return {"folders": s.db.list_folders()}

    @app.delete("/api/folders", dependencies=[api])
    async def remove_folder(path: str = Query(...)):
        if not s.db.remove_folder(path):
            raise HTTPException(404, "Folder not in the approved list.")
        s.db.audit("folder.removed", {"path": path})
        return {"folders": s.db.list_folders()}

    # ------------------------------------------------------------ models
    @app.get("/api/models", dependencies=[api])
    async def models():
        try:
            installed = [m.model_dump() for m in await s.provider.list_models()]
        except ProviderUnavailable as e:
            raise HTTPException(503, str(e)) from e
        ms = s.settings.model
        names = [m["name"] for m in installed]
        vision = {"model": ms.vision_model, "enabled": ms.vision_enabled,
                  "installed": any(_same_model(ms.vision_model, n) for n in names),
                  "available": s.vision is not None,
                  "note": "Optional. Finds buttons that are only icons. About 3.3 GB; each "
                          "vision step takes a minute or more on a CPU. Needs Ollama 0.12.7+.",
                  "min_free_gb": ms.vision_min_free_gb}
        return {"installed": installed, "selected": s.settings.model.reasoning_model,
                "vision": vision,
                "recommended": [
                    {"name": "qwen3:4b", "note": "Default. Best balance for 16 GB RAM, no GPU."},
                    {"name": "qwen3:1.7b", "note": "Faster, less capable. For 8 GB RAM."},
                    {"name": "qwen3:8b", "note": "Smarter but slow on CPU. Needs 16 GB+ free."},
                ]}

    @app.post("/api/models/pull", dependencies=[api])
    async def pull(body: ModelIn):
        if s.models.active_pull:
            raise HTTPException(409, f"Already downloading {s.models.active_pull}.")

        async def run():
            try:
                async for p in s.models.pull(body.name):
                    await s.bus.publish("model.pull", {"model": body.name, **p.model_dump()})
                await s.bus.publish("model.pull.done", {"model": body.name, "ok": True})
            except (AIError, RuntimeError) as e:
                await s.bus.publish("model.pull.done", {"model": body.name, "ok": False,
                                                        "error": str(e)})

        asyncio.create_task(run())
        return {"started": True}

    @app.delete("/api/models/{name:path}", dependencies=[api])
    async def delete_model(name: str):
        if name in (s.settings.model.reasoning_model, s.settings.model.vision_model) and \
                s.engine.current and \
                s.engine.current.status not in ("completed", "failed", "cancelled", "error",
                                                "timeout", "needs_user"):
            raise HTTPException(409, "Stop the running task before removing its model.")
        try:
            await s.provider.delete_model(name)
        except AIError as e:
            raise HTTPException(400, str(e)) from e
        s.db.audit("model.deleted", {"model": name})
        return {"deleted": name}

    @app.post("/api/models/select", dependencies=[api])
    async def select_model(body: ModelIn):
        new = s.settings.model_copy(deep=True)
        new.model.reasoning_model = body.name
        s.apply_settings(new)
        return {"selected": body.name}

    # ------------------------------------------------------------ tasks
    @app.post("/api/tasks", dependencies=[api])
    async def start_task(body: TaskIn):
        try:
            rt = s.engine.start(body.instruction)
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e
        s.db.audit("task.started", {"instruction": rt.instruction[:500]}, rt.id)
        return {"id": rt.id}

    @app.post("/api/shutdown", dependencies=[api])
    async def shutdown():
        """Ask the backend to exit cleanly (stops the task, closes the database)."""
        hook = getattr(app.state, "request_shutdown", None)
        if hook is None:
            raise HTTPException(503, "Shutdown is not available in this mode.")
        await s.engine.stop()
        hook()
        return {"ok": True}

    @app.post("/api/tasks/stop", dependencies=[api])
    async def stop_task():
        stopped = await s.engine.stop()
        if stopped:
            s.db.audit("task.stopped", {}, s.engine.current.id if s.engine.current else None)
        return {"stopped": stopped}

    @app.get("/api/tasks", dependencies=[api])
    async def list_tasks(limit: int = Query(50, ge=1, le=500)):
        return {"tasks": [_task_dict(r) for r in s.db.list_tasks(limit)]}

    @app.get("/api/tasks/{task_id}", dependencies=[api])
    async def get_task(task_id: str):
        row = s.db.get_task(task_id)
        if row is None:
            raise HTTPException(404, "Task not found")
        return _task_dict(row, with_steps=True)

    @app.delete("/api/tasks", dependencies=[api])
    async def clear_history():
        if s.engine.current and s.engine.current.status in ("planning", "running", "awaiting_approval"):
            raise HTTPException(409, "Stop the running task first.")
        n = s.db.delete_all_tasks()
        shots = s.data_dir / "screenshots"
        for p in shots.glob("*.jpg") if shots.exists() else []:
            p.unlink(missing_ok=True)
        s.db.audit("history.cleared", {"tasks": n})
        return {"deleted": n}

    # ------------------------------------------------------------ approvals
    @app.get("/api/approvals", dependencies=[api])
    async def approvals():
        return {"pending": [a.model_dump() for a in s.approvals.pending()]}

    @app.post("/api/approvals/{approval_id}", dependencies=[api])
    async def decide(approval_id: str, body: ApprovalIn):
        if not s.approvals.resolve(approval_id, body.approved):
            raise HTTPException(404, "This approval is no longer waiting.")
        return {"ok": True}

    # ------------------------------------------------------------ screenshots / audit
    @app.get("/api/screenshots/{name}", dependencies=[api])
    async def screenshot(name: str):
        if not SHOT_NAME.match(name):
            raise HTTPException(400, "Bad screenshot name")
        p = s.data_dir / "screenshots" / name
        if not p.exists():
            raise HTTPException(404, "Not found")
        return FileResponse(p, media_type="image/jpeg")

    @app.get("/api/audit", dependencies=[api])
    async def audit(limit: int = Query(200, ge=1, le=2000)):
        return {"entries": [{"at": _iso(r.at), "task_id": r.task_id, "kind": r.kind,
                             "detail": r.detail} for r in s.db.audit_entries(limit)]}

    # ------------------------------------------------------------ events
    @app.websocket("/api/events")
    async def events(ws: WebSocket, token_q: str = Query("", alias="token")):
        host = (ws.headers.get("host") or "").split(":")[0]
        if host not in LOCAL_HOSTS or not hmac.compare_digest(token_q, token):
            await ws.close(code=4401)
            return
        await ws.accept()
        q = s.bus.subscribe()

        async def pump() -> None:
            await ws.send_json({"type": "hello", "data": {"version": __version__}})
            while True:
                await ws.send_json(await q.get())

        async def watch() -> None:
            # Notice a closed client (or server shutdown) right away, not only when the
            # next event arrives; otherwise shutdown waited for this handler forever.
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass

        tasks = [asyncio.create_task(pump()), asyncio.create_task(watch())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            s.bus.unsubscribe(q)

    return app
