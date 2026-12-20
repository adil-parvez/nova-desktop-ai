"""End-to-end agent runs: scripted model + simulated computer.

These cover the MVP acceptance tasks and the failure cases from the spec. The real
model and real Windows versions of the same tasks are in docs/TESTING.md.
"""

import asyncio

import pytest

from nova.ai.base import AIError
from tests.conftest import ScriptedProvider, act, finish, plan


async def run_to_end(svc, instruction, approve=None, timeout=10):
    rt = svc.engine.start(instruction)
    if approve is not None:
        async def approver():
            while rt.status not in ("completed", "failed", "needs_user", "cancelled", "timeout", "error"):
                for req in svc.approvals.pending():
                    svc.approvals.resolve(req.id, approve)
                await asyncio.sleep(0.01)
        helper = asyncio.create_task(approver())
    await asyncio.wait_for(rt.task, timeout)
    if approve is not None:
        helper.cancel()
    return svc.db.get_task(rt.id)


async def test_open_notepad_type_and_save(make_services, approved):
    target = approved / "hello.txt"
    svc, fc, prov = make_services([
        plan("Open Notepad", "Type the sentence", "Save the file"),
        act("launch_app", app="notepad"),
        act("type_text", text="Hello from NOVA."),
        act("save_file", path=str(target)),
        finish("Saved hello.txt."),
    ])
    t = await run_to_end(svc, f"Open Notepad, type 'Hello from NOVA.' and save it as {target}")
    assert t.status == "completed", t.error
    assert target.read_text() == "Hello from NOVA."
    assert [s.tool for s in t.steps] == ["launch_app", "type_text", "save_file"]
    assert all(s.status == "done" for s in t.steps)
    assert all(s.screenshot for s in t.steps)  # observed after every action
    # The model was shown the previous result before choosing each next action.
    last_prompt = prov.calls[-1]["messages"][-1].content
    assert "save_file" in last_prompt and "OK (verified)" in last_prompt


async def test_open_calculator_and_compute(make_services):
    svc, fc, _ = make_services([
        plan("Open Calculator", "Compute 2+3"),
        act("launch_app", app="calculator"),
        act("click_control", name="Two"), act("click_control", name="Plus"),
        act("click_control", name="Three"), act("click_control", name="Equals"),
        act("read_window"),
        finish("2 + 3 = 5"),
    ])
    t = await run_to_end(svc, "Open calculator and add 2 and 3")
    assert t.status == "completed" and t.summary == "2 + 3 = 5"
    assert "Display is 5" in t.steps[-1].result


async def test_launch_chrome(make_services):
    svc, fc, _ = make_services([plan("Open Chrome"), act("launch_app", app="chrome"),
                                finish("Chrome is open.")])
    t = await run_to_end(svc, "Launch Chrome")
    assert t.status == "completed" and any("Chrome" in w.title for w in fc.windows)


async def test_navigate_and_read_page(make_services):
    svc, _, _ = make_services([
        plan("Open example.com", "Read it"),
        act("open_web_page", url="example.com"),
        act("read_web_page"),
        finish("The page says: This domain is for use in examples."),
    ])
    t = await run_to_end(svc, "Go to example.com and tell me what it says")
    assert t.status == "completed"
    assert "for use in examples" in t.steps[1].result


async def test_multi_step_workflow(make_services, approved):
    target = approved / "notes.txt"
    svc, fc, _ = make_services([
        plan("Read example.com", "Open Notepad", "Write what it says", "Save"),
        act("open_web_page", url="https://example.com"),
        act("read_web_page"),
        act("launch_app", app="notepad"),
        act("type_text", text="Example Domain: for use in examples."),
        act("save_file", path=str(target)),
        finish("Saved a note about example.com."),
    ])
    t = await run_to_end(svc, f"Summarise example.com and save it into {target}")
    assert t.status == "completed" and "examples" in target.read_text()


async def test_clarification_returns_needs_user(make_services):
    svc, _, _ = make_services([plan(clarification="Which file do you mean?")])
    t = await run_to_end(svc, "Fix it")
    assert t.status == "needs_user" and "Which file" in t.summary


# ----------------------------------------------------------------- approvals
async def test_confirm_action_runs_after_approval(make_services):
    svc, fc, _ = make_services([plan("Click"), act("click_at", x=5, y=6), finish()])
    t = await run_to_end(svc, "click", approve=True)
    assert t.status == "completed" and "click 5,6 left" in fc.log


async def test_denied_action_does_not_run(make_services):
    svc, fc, prov = make_services([plan("Click"), act("click_at", x=5, y=6),
                                   finish("User said no.", status="failed")])
    t = await run_to_end(svc, "click", approve=False)
    assert t.status == "failed" and not any(e.startswith("click ") for e in fc.log)
    assert t.steps[0].status == "denied"
    assert "DENIED BY USER" in prov.calls[-1]["messages"][-1].content


# ----------------------------------------------------------------- failures
async def test_ollama_unavailable(make_services):
    svc, _, _ = make_services(provider=ScriptedProvider([], running=False))
    t = await run_to_end(svc, "Open Notepad")
    assert t.status == "error" and "not running" in t.error


async def test_model_missing(make_services):
    svc, _, _ = make_services(provider=ScriptedProvider([], models=()))
    t = await run_to_end(svc, "Open Notepad")
    assert t.status == "error" and "not downloaded" in t.error and "Settings" in t.error


async def test_invalid_tool_call_is_recovered(make_services):
    svc, fc, prov = make_services([
        plan("Open Notepad"),
        "this is not json",
        act("run_shell", cmd="del C:\\"),
        act("launch_app", app="notepad"),
        finish(),
    ])
    t = await run_to_end(svc, "Open Notepad")
    assert t.status == "completed" and fc.log == ["launch notepad"]
    feedback = prov.calls[2]["messages"][-1].content
    assert "invalid" in feedback.lower()


async def test_repeated_invalid_replies_fail_cleanly(make_services):
    svc, _, _ = make_services([plan("x"), "nope", "nope", "nope"])
    t = await run_to_end(svc, "x")
    assert t.status == "error" and "invalid" in t.error


async def test_permission_denied_path_is_blocked(make_services, tmp_path):
    outside = tmp_path / "outside.txt"
    svc, fc, _ = make_services([
        plan("Open Notepad", "Save"),
        act("launch_app", app="notepad"), act("type_text", text="x"),
        act("save_file", path=str(outside)),
        finish("I am not allowed to save there.", status="need_user"),
    ])
    t = await run_to_end(svc, "save outside")
    assert t.status == "needs_user" and not outside.exists()
    assert t.steps[-1].status == "blocked" and "outside" in t.steps[-1].result


async def test_disallowed_app_blocked(make_services):
    svc, fc, _ = make_services([plan("Open cmd"), act("launch_app", app="cmd"),
                                act("launch_app", app="powershell"), act("launch_app", app="regedit")])
    t = await run_to_end(svc, "open a terminal")
    assert t.status == "failed" and fc.log == []
    assert "3 failed or blocked" in t.error


async def test_app_not_responding(make_services):
    svc, fc, _ = make_services([
        plan("type"), act("launch_app", app="notepad"),
        act("type_text", text="a"), act("type_text", text="b"), act("type_text", text="c"),
    ], fake_kw={"unresponsive_apps": {"notepad"}})
    t = await run_to_end(svc, "type")
    assert t.status == "failed" and "not responding" in t.error


async def test_app_fails_to_launch(make_services):
    svc, _, _ = make_services([plan("open"), act("launch_app", app="chrome"),
                               finish("Chrome would not open.", status="failed")],
                              fake_kw={"launch_fails": {"chrome"}})
    t = await run_to_end(svc, "open chrome")
    assert t.status == "failed" and "did not open" in t.steps[0].result


async def test_max_actions_limit(make_services):
    svc, _, _ = make_services([plan("loop")] + [act("list_windows"), act("read_window")] * 3)
    svc.settings.agent.max_actions = 4
    t = await run_to_end(svc, "loop")
    assert t.status == "failed" and "limit of 4 actions" in t.error and len(t.steps) == 4


async def test_task_timeout(make_services):
    prov = ScriptedProvider([plan("x")] + [act("list_windows"), act("read_window")] * 25, delay=0.05)
    svc, _, _ = make_services(provider=prov)
    svc.settings.agent.task_timeout_s = 0.3
    t = await run_to_end(svc, "x")
    assert t.status == "timeout"


async def test_model_error_midway(make_services):
    svc, _, _ = make_services([plan("x"), AIError("The AI model took too long to answer."),
                               AIError("The AI model took too long to answer.")])
    t = await run_to_end(svc, "x")
    assert t.status == "error" and "too long" in t.error


# ----------------------------------------------------------------- stop
async def test_stop_while_model_thinking(make_services):
    prov = ScriptedProvider([plan("x")] + [act("list_windows")] * 50, delay=0.2)
    svc, _, _ = make_services(provider=prov)
    rt = svc.engine.start("x")
    await asyncio.sleep(0.3)
    t0 = asyncio.get_running_loop().time()
    assert await svc.engine.stop()
    assert asyncio.get_running_loop().time() - t0 < 1.0
    assert svc.db.get_task(rt.id).status == "cancelled"


async def test_stop_while_waiting_for_approval(make_services):
    svc, fc, _ = make_services([plan("x"), act("click_at", x=1, y=1), finish()])
    rt = svc.engine.start("x")
    for _ in range(100):
        if svc.approvals.pending():
            break
        await asyncio.sleep(0.01)
    assert svc.approvals.pending()
    await svc.engine.stop()
    assert svc.db.get_task(rt.id).status == "cancelled" and not svc.approvals.pending()
    assert not any(e.startswith("click ") for e in fc.log)
    assert [s.status for s in svc.db.get_task(rt.id).steps] == ["cancelled"]


async def test_stop_during_typing(make_services):
    svc, fc, _ = make_services([plan("x"), act("launch_app", app="notepad"),
                                act("type_text", text="y" * 4000), finish()])

    slow = fc.type_text

    def slow_type(text, cancel):
        import time
        for _i in range(0, len(text), 100):
            if cancel.is_set():
                from nova.computer.base import Cancelled
                raise Cancelled()
            time.sleep(0.02)
        return slow(text, cancel)
    fc.type_text = slow_type
    rt = svc.engine.start("x")
    for _ in range(200):
        if any(s.tool == "type_text" for s in (svc.db.get_task(rt.id).steps or [])):
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    await svc.engine.stop()
    await asyncio.sleep(0.2)
    assert svc.db.get_task(rt.id).status == "cancelled"
    typing = [s for s in svc.db.get_task(rt.id).steps if s.tool == "type_text"]
    assert typing and typing[0].status == "cancelled"  # no step is left showing "Running"
    notepad = next(w for w in fc.windows if w.app == "notepad")
    assert len(notepad.text) < 4000


async def test_only_one_task_at_a_time(make_services):
    prov = ScriptedProvider([plan("x")] + [act("list_windows")] * 50, delay=0.1)
    svc, _, _ = make_services(provider=prov)
    svc.engine.start("x")
    with pytest.raises(RuntimeError, match="Another task"):
        svc.engine.start("y")
    await svc.engine.stop()


async def test_other_models_unloaded_before_task(make_services):
    prov = ScriptedProvider([plan("x"), finish()])
    prov.loaded = ["gemma3:4b"]
    svc, _, _ = make_services(provider=prov)
    await run_to_end(svc, "x")
    assert prov.unloaded == ["gemma3:4b"]



# ----------------------------------------------------------------- user's own windows
async def test_users_open_chrome_is_never_adopted(make_services):
    """Regression: on the user's PC, 'launch Chrome' returned their own Chrome window and
    NOVA typed a web address into it without asking."""
    svc, fc, prov = make_services([
        plan("Open Chrome", "Go to example.com"),
        act("launch_app", app="chrome"),
        act("type_text", text="example.com"),
        act("type_text", text="hello"),
        finish("Could not continue.", status="failed"),
    ], fake_kw={"already_open": {"chrome": "Claude - Google Chrome"}})
    t = await run_to_end(svc, "Launch Chrome and go to example.com", approve=False)
    user_chrome = next(w for w in fc.windows if w.title == "Claude - Google Chrome")
    assert user_chrome.text == ""                     # nothing was typed into it
    assert "already open" in t.steps[0].result
    assert t.steps[1].status == "blocked"             # web address typing is refused
    assert t.steps[2].status == "denied"              # other typing needed approval


async def test_repeated_identical_action_is_blocked(make_services):
    svc, _, _ = make_services([plan("x")] + [act("scroll", clicks=-3)] * 3 + [finish()])
    t = await run_to_end(svc, "x")
    assert [s.status for s in t.steps] == ["done", "done", "blocked"]
    assert "already done twice" in t.steps[2].result


async def test_reading_the_same_thing_again_is_blocked_at_once(make_services):
    """Regression: on the PC the model re-read a results page instead of answering."""
    svc, _, prov = make_services([plan("x"), act("list_windows"), act("list_windows"),
                                  finish()])
    t = await run_to_end(svc, "x")
    assert [s.status for s in t.steps] == ["done", "blocked"]
    assert "just done" in t.steps[1].result
    # After being stuck, the model may only finish (the plan has no tools left).
    last = prov.calls[-1]["schema"]["properties"]["action"]["anyOf"]
    assert [v["properties"]["tool"]["const"] for v in last] == ["finish"]


async def test_unrequested_save_is_refused_without_asking(make_services, approved):
    """Regression: on the PC the model asked to save in task b every run."""
    target = approved / "x.txt"
    svc, _, _ = make_services([plan("type"), act("launch_app", app="notepad"),
                               act("type_text", text="hi"), act("save_file", path=str(target)),
                               finish()])
    # approve=True: if NOVA asked, the save would go through. It must not ask.
    t = await run_to_end(svc, "Open Notepad and type hi", approve=True)
    assert t.steps[2].status == "blocked" and "did not ask" in t.steps[2].result
    assert not target.exists() and t.status == "completed"



async def test_cannot_finish_done_without_doing_anything(make_services):
    """Regression: 'Launch Chrome' finished as done with zero actions on a real PC."""
    svc, _, prov = make_services([plan("Open Chrome"), finish("Chrome launched."),
                                  act("launch_app", app="chrome"), finish("Chrome is open.")])
    t = await run_to_end(svc, "Launch Chrome")
    assert t.status == "completed" and [s.tool for s in t.steps] == ["launch_app"]
    assert "REJECTED" in prov.calls[2]["messages"][-1].content


async def test_repeated_empty_finish_becomes_needs_user(make_services):
    svc, _, _ = make_services([plan("x"), finish("done"), finish("done"), finish("done")])
    t = await run_to_end(svc, "Launch Chrome")
    assert t.status == "needs_user" and "could not confirm" in t.summary


async def test_looking_around_does_not_count_as_launching(make_services):
    """Regression: final PC run, 'Launch Chrome' -> list_windows -> done."""
    svc, fc, prov = make_services([
        plan("Launch Chrome"), finish("Chrome is already open."), act("list_windows"),
        finish("Chrome is already open. No action needed."), act("launch_app", app="chrome"),
        finish("Chrome is open."),
    ], fake_kw={"already_open": {"chrome": "Claude - Google Chrome"}})
    t = await run_to_end(svc, "Launch Chrome")
    assert t.status == "completed"
    assert [s.tool for s in t.steps] == ["list_windows", "launch_app"]
    assert "launch_app with app 'chrome'" in prov.calls[4]["messages"][-1].content


async def test_read_page_opens_the_requested_address_itself(make_services):
    """Regression: final PC run, the model kept calling read_web_page without opening."""
    svc, _, _ = make_services([plan("read"), act("read_web_page"),
                               finish("It says: for use in examples.")])
    t = await run_to_end(svc, "Go to example.com and tell me what the page says")
    assert t.status == "completed" and t.steps[0].status == "done"
    assert "for use in examples" in t.steps[0].result


async def test_read_page_without_address_is_blocked(make_services):
    svc, _, _ = make_services([plan("read"), act("read_web_page"),
                               finish("No page.", status="need_user")])
    t = await run_to_end(svc, "Read the page")
    assert t.steps[0].status == "blocked"



async def test_stalled_model_reply_is_retried_once(make_services):
    """Regression: on the PC, one stalled model call failed a task that had already worked."""
    svc, _, prov = make_services([plan("x"), act("launch_app", app="notepad"),
                                  AIError("The AI model took too long to answer."), finish()])
    t = await run_to_end(svc, "Open Notepad")
    assert t.status == "completed"
    assert all(c.get("num_predict") == 1000 for c in prov.calls)


async def test_same_text_is_not_typed_twice(make_services, approved):
    """Regression: on the PC the model typed its summary four times before saving."""
    target = approved / "s.txt"
    svc, fc, _ = make_services([plan("x"), act("launch_app", app="notepad"),
                                act("type_text", text="Summary."), act("type_text", text="Summary."),
                                act("save_file", path=str(target)), finish()])
    t = await run_to_end(svc, f"Open Notepad, write a summary and save it as {target}")
    assert [s.status for s in t.steps] == ["done", "done", "blocked", "done"]
    assert target.read_text() == "Summary."


async def test_garbled_typing_is_reported_as_failure(make_services):
    svc, fc, _ = make_services([plan("x"), act("launch_app", app="notepad"),
                                act("type_text", text="domain"), finish("x", status="failed")])
    real = fc.type_text
    fc.type_text = lambda text, cancel: real(text.replace("dom", "aaa"), cancel)
    t = await run_to_end(svc, "Open Notepad and type domain")
    assert t.steps[1].status == "failed" and "does not match" in t.steps[1].result


async def test_never_closes_users_window_unless_asked(make_services):
    svc, fc, _ = make_services([plan("x"), act("close_window", title_contains="Parvej"),
                                act("launch_app", app="notepad"), finish()],
                               fake_kw={"already_open": {"chrome": "Parvej - Claude Code - Google Chrome"}})
    t = await run_to_end(svc, "Open Notepad")
    assert t.steps[0].status == "blocked" and any("Parvej" in w.title for w in fc.windows)


async def test_stuck_menu_drops_the_blocked_tool_and_adds_the_one_named(make_services):
    """Regression: the real model repeated a blocked type_text in the browser instead of
    opening Notepad; the block now names launch_app and type_text is not offered next."""
    svc, fc, prov = make_services([
        {"goal": "x", "clarification": "", "steps": [
            {"do": "Open the page", "tool": "open_web_page"},
            {"do": "Type it", "tool": "type_text"}]},
        act("open_web_page", url="example.com"),
        act("type_text", text="Example Domain"),
        act("launch_app", app="notepad"), act("type_text", text="Example Domain"), finish()])
    from nova.computer.fake import FakeWindow

    fc.windows.append(FakeWindow(handle=999, app="chrome", title="Example Domain - Google Chrome"))
    fc.focused = 999  # NOVA's browser window in front
    t = await run_to_end(svc, "Open example.com and copy its heading into Notepad")
    assert [s.status for s in t.steps] == ["done", "blocked", "done", "done"]
    assert "launch_app with app 'notepad'" in t.steps[1].result
    menu = [v["properties"]["tool"]["const"]
            for v in prov.calls[3]["schema"]["properties"]["action"]["anyOf"]]
    assert "type_text" not in menu and "launch_app" in menu and "finish" in menu
    # The repaired plan opens Notepad before typing.
    assert svc.db.get_task(t.id).plan["tools"] == ["open_web_page", "launch_app", "type_text",
                                                    "finish"]
