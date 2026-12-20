"""Tool groups per task and plan step tracking (Phase 2 round 1 re-test findings)."""

from nova.agent.focus import PlanTracker, task_kinds, tools_for
from nova.computer.apps import app_name, window_matches
from nova.tools.builtin import default_registry

ALL = default_registry().names()


def test_task_kinds_for_the_round_one_tasks():
    assert task_kinds("Search the web for Python programming language and tell me the titles "
                      "of the top 3 results.") == {"web"}
    assert task_kinds("Open http://127.0.0.1:8765/form.html, fill in the contact form and "
                      "send it.") == {"web"}
    assert task_kinds("Open http://127.0.0.1:8765/about.html and copy the paragraph on that "
                      "page into a new Notepad document.") == {"web", "desktop"}
    assert task_kinds(r"In D:\Nova AI\nova-test\files create a folder called Docs and move "
                      "a.txt and b.txt into it.") == {"files"}
    assert task_kinds(r"In D:\Nova AI\nova-test\files rename c.pdf to report.pdf, then delete "
                      r"Docs\b.txt.") == {"files"}
    assert task_kinds("Read all the text in the Photos window and tell me exactly what it "
                      "says.") == {"desktop"}
    assert task_kinds(r"Open Notepad, type hello and save it as D:\x\hello.txt") == {"desktop"}
    assert task_kinds("Open Calculator") == {"desktop"}


def test_file_tasks_get_only_file_tools():
    tools = tools_for({"files"}, ALL)
    assert tools == ["list_folder", "create_folder", "copy_files", "move_files", "rename_file",
                     "delete_files", "finish"]
    assert "launch_app" not in tools and "open_web_page" in tools_for({"web"}, ALL)


def test_plan_tracker_follows_steps():
    t = PlanTracker(["Open the page", "Read it", "Open Notepad", "Type it", "Tell the user"],
                    ["open_web_page", "read_web_page", "launch_app", "type_text", "finish"])
    assert t.next_step_text() == "Do step 1 now: Open the page (use open_web_page)."
    t.record_success("open_web_page")
    t.record_success("read_web_page")
    assert t.now() == ("Open Notepad", "launch_app")
    assert t.upcoming_tools() == ["launch_app", "type_text"]
    t.record_success("list_windows")  # not in the plan: no change
    assert t.current == 2
    t.record_success("type_text")     # skipping ahead marks earlier steps done
    assert t.finished and "call finish now" in t.next_step_text()
    assert "[done] 3. Open Notepad" in t.render() and "[NOW] 5. Tell the user" in t.render()


def test_windows_match_by_app_name():
    assert app_name("Photos.exe") == "Photos" and app_name("Microsoft.Photos.exe") == "Photos"
    assert window_matches("ocr.png", "Photos.exe", "Photos")
    assert window_matches("Untitled - Notepad", "notepad.exe", "notepad")
    assert not window_matches("ocr.png", "Photos.exe", "Notepad")
