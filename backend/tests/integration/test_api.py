"""HTTP/WebSocket API used by Electron, tested in-process."""

import time

import pytest
from fastapi.testclient import TestClient

from nova.api.app import create_app
from tests.conftest import act, finish, plan

TOKEN = "test-token"
H = {"X-Nova-Token": TOKEN}


@pytest.fixture
def client_for(make_services):
    def _make(replies=None, **kw):
        svc, fc, prov = make_services(replies, **kw)
        return TestClient(create_app(svc, TOKEN)), svc, fc
    return _make


def wait_status(c, task_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        t = c.get(f"/api/tasks/{task_id}", headers=H).json()
        if t["status"] in ("completed", "failed", "needs_user", "cancelled", "error", "timeout"):
            return t
        time.sleep(0.02)
    raise AssertionError("task did not finish")


def test_token_required(client_for):
    c, _, _ = client_for()
    assert c.get("/api/health").status_code == 401
    assert c.get("/api/health", headers={"X-Nova-Token": "wrong"}).status_code == 401
    assert c.get("/api/health", headers=H).json()["ok"] is True


def test_foreign_host_rejected(client_for):
    c, _, _ = client_for()
    r = c.get("/api/health", headers={**H, "Host": "evil.example.com"})
    assert r.status_code == 403


def test_status_and_hardware(client_for):
    c, _, _ = client_for()
    st = c.get("/api/status", headers=H).json()
    assert st["model"]["model_installed"] and st["computer"] == "fake"
    assert c.get("/api/hardware", headers=H).json()["ram_total_gb"] > 0


def test_settings_update_validated(client_for):
    c, svc, _ = client_for()
    s = c.get("/api/settings", headers=H).json()
    s["model"]["num_ctx"] = 4096
    s["model"]["vision_enabled"] = True  # the vision switch in Settings
    assert c.put("/api/settings", headers=H, json=s).json()["model"]["num_ctx"] == 4096
    assert svc.settings.model.num_ctx == 4096 and svc.models.settings.num_ctx == 4096
    s["model"]["num_ctx"] = 999_999
    assert c.put("/api/settings", headers=H, json=s).status_code == 422
    s["model"]["num_ctx"] = 4096
    s["model"]["vision_enabled"] = True  # the vision switch in Settings
    s["browser"]["search_url"] = "https://www.bing.com/search?q={query}"  # the Web settings
    assert c.put("/api/settings", headers=H, json=s).status_code == 200
    assert svc.settings.browser.search_url == "https://www.bing.com/search?q={query}"
    assert svc.settings.model.vision_enabled is True


def test_folders(client_for, tmp_path):
    c, _, _ = client_for()
    new = tmp_path / "Docs"
    new.mkdir()
    r = c.post("/api/folders", headers=H, json={"path": str(new)})
    assert str(new.resolve()) in r.json()["folders"]
    assert c.post("/api/folders", headers=H, json={"path": str(tmp_path / "nope")}).status_code == 400
    assert c.post("/api/folders", headers=H, json={"path": "relative/x"}).status_code == 400
    assert c.post("/api/folders", headers=H, json={"path": "/"}).status_code == 400
    assert c.request("DELETE", "/api/folders", headers=H,
                     params={"path": str(new.resolve())}).status_code == 200


def test_models_endpoints(client_for):
    c, _, _ = client_for()
    m = c.get("/api/models", headers=H).json()
    assert m["selected"] == "qwen3:4b" and m["recommended"][0]["name"] == "qwen3:4b"
    # Vision is optional and off by default; the scripted provider has no vision model.
    assert m["vision"]["model"] == "qwen3-vl:4b" and m["vision"]["enabled"] is False
    assert m["vision"]["installed"] is False and m["vision"]["available"] is False
    assert c.post("/api/models/pull", headers=H, json={"name": "bad name!"}).status_code == 422
    assert c.post("/api/models/select", headers=H, json={"name": "qwen3:1.7b"}).json()["selected"] == \
        "qwen3:1.7b"


def test_task_lifecycle_with_events(client_for, approved):
    target = approved / "a.txt"
    c, _, _ = client_for([plan("open", "type", "save"), act("launch_app", app="notepad"),
                          act("type_text", text="hi"), act("save_file", path=str(target)), finish()])
    with c:
        with c.websocket_connect(f"/api/events?token={TOKEN}") as ws:
            assert ws.receive_json()["type"] == "hello"
            tid = c.post("/api/tasks", headers=H, json={"instruction": "write hi and save it"}).json()["id"]
            types = []
            while "task.finished" not in types:
                types.append(ws.receive_json()["type"])
            # Close from the client first, so the server handler ends on the disconnect and
            # not by being cancelled (an occasional CancelledError on Windows).
            ws.close()
        t = wait_status(c, tid)
    assert t["status"] == "completed" and len(t["steps"]) == 3
    for needed in ("task.plan", "step.started", "step.finished", "agent.control"):
        assert needed in types
    shot = t["steps"][0]["screenshot"]
    assert c.get(f"/api/screenshots/{shot}", headers=H).headers["content-type"] == "image/jpeg"
    assert c.get("/api/screenshots/..%2Fnova.db", headers=H).status_code in (400, 404)
    assert c.get("/api/tasks", headers=H).json()["tasks"][0]["id"] == tid
    assert any(e["kind"] == "tool.result" for e in c.get("/api/audit", headers=H).json()["entries"])
    assert c.delete("/api/tasks", headers=H).json()["deleted"] == 1


def test_approval_via_api(client_for):
    c, _, fc = client_for([plan("click"), act("click_at", x=3, y=4), finish()])
    with c:
        tid = c.post("/api/tasks", headers=H, json={"instruction": "click"}).json()["id"]
        for _ in range(200):
            pending = c.get("/api/approvals", headers=H).json()["pending"]
            if pending:
                break
            time.sleep(0.02)
        assert pending[0]["description"].startswith("Click at screen position")
        assert c.post(f"/api/approvals/{pending[0]['id']}", headers=H,
                      json={"approved": True}).json()["ok"]
        assert wait_status(c, tid)["status"] == "completed"
    assert "click 3,4 left" in fc.log


def test_stop_via_api(client_for):
    c, svc, _ = client_for([plan("click"), act("click_at", x=3, y=4), finish()])
    with c:
        tid = c.post("/api/tasks", headers=H, json={"instruction": "click"}).json()["id"]
        for _ in range(200):
            if c.get("/api/approvals", headers=H).json()["pending"]:
                break
            time.sleep(0.02)
        assert c.post("/api/tasks", headers=H, json={"instruction": "other"}).status_code == 409
        assert c.post("/api/tasks/stop", headers=H).json()["stopped"]
        assert wait_status(c, tid)["status"] == "cancelled"


def test_websocket_requires_token(client_for):
    c, _, _ = client_for()
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect), c.websocket_connect("/api/events?token=bad") as ws:
        ws.receive_json()
