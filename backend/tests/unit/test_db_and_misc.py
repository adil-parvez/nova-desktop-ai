import asyncio

import pytest

from nova.computer.base import AutomationError
from nova.computer.runner import ThreadRunner
from nova.computer.windows import control_synonyms, keys_to_send_keys
from nova.config import AppSettings
from nova.security.approvals import ApprovalBroker
from nova.services.db import Database, SettingRow
from nova.services.events import EventBus
from nova.services.hardware import collect


def test_settings_roundtrip():
    db = Database(":memory:")
    s = AppSettings()
    s.model.reasoning_model = "qwen3:1.7b"
    s.agent.max_actions = 7
    db.save_settings(s)
    loaded = db.load_settings()
    assert loaded.model.reasoning_model == "qwen3:1.7b" and loaded.agent.max_actions == 7


def test_corrupt_settings_fall_back_to_defaults():
    db = Database(":memory:")
    with db.session() as ses, ses.begin():
        ses.add(SettingRow(key="app", value="{not json"))
    assert db.load_settings() == AppSettings()


def test_old_settings_get_the_new_reply_limit_but_keep_user_choices():
    import json
    db = Database(":memory:")
    old = AppSettings().model_dump()
    old.pop("version")
    old["model"]["max_reply_tokens"] = 400
    old["model"]["reasoning_model"] = "qwen3:1.7b"
    with db.session() as ses, ses.begin():
        ses.add(SettingRow(key="app", value=json.dumps(old)))
    loaded = db.load_settings()
    assert loaded.model.max_reply_tokens == 1000 and loaded.model.reasoning_model == "qwen3:1.7b"
    assert loaded.version == 2


def test_folders_and_tasks(tmp_path):
    db = Database(tmp_path / "t.db")
    db.add_folder("/a")
    db.add_folder("/a")
    assert db.list_folders() == ["/a"]
    assert db.remove_folder("/a") and not db.remove_folder("/a")
    db.create_task("t1", "open notepad")
    sid = db.add_step("t1", 1, "launch_app", {"app": "notepad"}, "because")
    db.finish_step(sid, "done", "ok")
    db.update_task("t1", status="running")
    t = db.get_task("t1")
    assert t.status == "running" and t.steps[0].result == "ok"
    assert db.mark_interrupted_tasks() == 1
    assert db.get_task("t1").status == "interrupted"
    db.audit("x", {"a": 1}, "t1")
    assert db.audit_entries()[0].kind == "x"
    assert db.delete_all_tasks() == 1 and db.list_tasks() == []


def test_hardware_collect(tmp_path):
    info = collect(tmp_path)
    assert info.ram_total_gb > 0 and info.cpu_cores_logical


@pytest.mark.parametrize("keys,expected", [
    (["enter"], "{ENTER}"), (["ctrl", "a"], "^a"), (["ctrl", "shift", "tab"], "^+{TAB}"),
    (["alt", "f4"], "%{F4}"), (["+"], "{+}"),
])
def test_send_keys_mapping(keys, expected):
    assert keys_to_send_keys(keys) == expected


def test_send_keys_rejects_unknown():
    with pytest.raises(AutomationError):
        keys_to_send_keys(["ctrl", "banana"])
    with pytest.raises(AutomationError):
        keys_to_send_keys(["ctrl"])


async def test_approval_broker_flow():
    bus = EventBus()
    broker = ApprovalBroker(bus.publish)
    task = asyncio.create_task(broker.request("t", "click_at", {}, "Click", None))
    await asyncio.sleep(0.01)
    [req] = broker.pending()
    assert broker.resolve(req.id, True)
    assert await task == "approved"
    assert not broker.resolve(req.id, True)
    task = asyncio.create_task(broker.request("t", "click_at", {}, "Click", None))
    await asyncio.sleep(0.01)
    broker.cancel_task("t")
    assert await task == "cancelled"
    assert await broker.request("t", "x", {}, "d", None, timeout_s=0.05) == "timeout"
    assert [e["type"] for e in bus.history].count("approval.requested") == 3


async def test_thread_runner_timeout():
    import time
    r = ThreadRunner("x")
    with pytest.raises(AutomationError, match="did not finish"):
        await r.run(time.sleep, 0.5, timeout_s=0.05)
    assert await r.run(lambda: 5, timeout_s=1) == 5


def test_control_synonyms():
    assert {"two", "2"} <= control_synonyms("Two")
    assert "add" in control_synonyms("Plus") and "plus" in control_synonyms("add")
    assert control_synonyms("Save") == {"save"}
