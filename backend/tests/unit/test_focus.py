"""Tool groups per task and plan step tracking (Phase 2 round 1 re-test findings)."""

from nova.agent.focus import PlanTracker, repair_plan, task_kinds, tools_for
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
    assert t.finished and "call finish" in t.next_step_text()
    assert "[done] 3. Open Notepad" in t.render() and "[NOW] 5. Tell the user" in t.render()


def test_windows_match_by_app_name():
    assert app_name("Photos.exe") == "Photos" and app_name("Microsoft.Photos.exe") == "Photos"
    assert window_matches("ocr.png", "Photos.exe", "Photos")
    assert window_matches("Untitled - Notepad", "notepad.exe", "notepad")
    assert not window_matches("ocr.png", "Photos.exe", "Notepad")


def test_repair_plan_fixes_the_real_models_mistakes():
    from nova.agent.focus import repair_plan

    # Task 8: two folder listings in a row became one step.
    steps, tools = repair_plan(["List files", "Check c.pdf", "Rename", "Delete"],
                               ["list_folder", "list_folder", "rename_file", "delete_files"],
                               launches={}, asked_to_save=False)
    assert tools == ["list_folder", "rename_file", "delete_files", "finish"]
    # Task 6, round 1: no Notepad, and an unrequested save.
    steps, tools = repair_plan(["Open page", "Read it", "Save to Notepad"],
                               ["open_web_page", "read_web_page", "save_file"],
                               launches={"notepad": "Notepad"}, asked_to_save=False)
    assert tools == ["open_web_page", "read_web_page", "launch_app", "finish"]
    assert steps[2] == "Open Notepad"
    # Task 6, round 2: typing before Notepad is open.
    steps, tools = repair_plan(
        ["Open", "Read", "Copy", "Open Notepad", "Paste", "Save"],
        ["open_web_page", "read_web_page", "type_text", "launch_app", "type_text", "save_file"],
        launches={"notepad": "Notepad"}, asked_to_save=False)
    assert tools == ["open_web_page", "read_web_page", "launch_app", "type_text", "finish"]
    # Typing first, opening later, typing nowhere else: open first.
    _, tools = repair_plan(["Type", "Open Notepad"], ["type_text", "launch_app"],
                           launches={"notepad": "Notepad"}, asked_to_save=True)
    assert tools == ["launch_app", "type_text", "finish"]


def test_exact_text_is_added_when_the_answer_leaves_some_out():
    from nova.agent.engine import _with_exact_text

    text = "NOVA OCR CHECK 7\nThe quick brown fox jumps over the lazy dog"
    ask = "Read all the text in the Photos window and tell me exactly what it says."
    short = _with_exact_text(ask, "It says: The quick brown fox jumps over the lazy dog", text)
    assert short.endswith(text) and "exactly as NOVA read it" in short
    full = "It says NOVA OCR CHECK 7 and The quick brown fox jumps over the lazy dog"
    assert _with_exact_text(ask, full, text) == full
    assert _with_exact_text("Open Notepad", "Done.", text) == "Done."


def test_repair_plan_completes_a_form_plan():
    from nova.agent.focus import repair_plan

    ask = ("Open http://127.0.0.1:8765/form.html, fill in the contact form with name Test User, "
           "and send it.")
    _, tools = repair_plan(["Open", "Read", "List"],
                           ["open_web_page", "read_web_page", "list_page_parts"],
                           launches={}, asked_to_save=False, instruction=ask)
    assert tools == ["open_web_page", "read_web_page", "list_page_parts", "fill_web_field",
                     "click_web", "finish"]


def test_a_single_fill_step_stays_until_something_else_succeeds():
    t = PlanTracker(["Open", "Fill in every field", "Send", "Report"],
                    ["open_web_page", "fill_web_field", "click_web", "finish"])
    t.record_success("open_web_page")
    t.record_success("fill_web_field")
    t.record_success("fill_web_field")
    assert t.now() == ("Fill in every field", "fill_web_field")
    assert "for every field" in t.next_step_text()
    t.record_success("click_web")
    assert t.finished
    # Separate fill steps are walked one by one.
    t = PlanTracker(["Name", "Email", "Send"], ["fill_web_field", "fill_web_field", "click_web"])
    t.record_success("fill_web_field")
    assert t.now() == ("Email", "fill_web_field")


def test_vision_tools_only_when_vision_is_on():

    names = default_registry().names()
    assert "find_by_look" not in tools_for({"desktop"}, names)
    assert {"find_by_look", "click_found", "look_at_screen"} <= set(
        tools_for({"web"}, names, vision=True))
    assert "find_by_look" not in tools_for({"files"}, names, vision=True)


def test_plan_clicks_what_was_found():
    steps, tools = repair_plan(["Open the page", "Find the gear", "Click it at its position"],
                               ["open_web_page", "find_by_look", "click_at"], launches={},
                               asked_to_save=False, instruction="Open the page and click the gear icon")
    assert tools == ["open_web_page", "find_by_look", "click_found", "finish"]
