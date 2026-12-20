"""Tool registry validation and the risk policy of every MVP tool."""

import pytest

from nova.browser.controller import FakeBrowser
from nova.computer.fake import fake_backend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.paths import FolderGuard
from nova.tools.base import Risk, ToolContext
from nova.tools.builtin import default_registry, normalise_combo


@pytest.fixture
def ctx(approved, tmp_path):
    computer, fc = fake_backend()
    c = ToolContext(task_id="t", computer=computer, automation=ThreadRunner("t"),
                    browser=FakeBrowser(), browser_runner=ThreadRunner("b"),
                    settings=AppSettings(), folders=FolderGuard([str(approved)]), data_dir=tmp_path,
                    instruction="type a note and save it")
    c.fc = fc  # type: ignore[attr-defined]
    return c


reg = default_registry()


async def risk(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.assess(a, ctx)


def test_parse_unknown_tool():
    with pytest.raises(ValueError, match="Unknown tool"):
        reg.parse("run_shell", {"cmd": "format c:"})


def test_parse_bad_args():
    with pytest.raises(ValueError, match="Invalid arguments for type_text"):
        reg.parse("type_text", {"text": ""})
    with pytest.raises(ValueError, match="must be a JSON object"):
        reg.parse("type_text", "hello")
    with pytest.raises(ValueError):
        reg.parse("click_at", {"x": -5, "y": 3})


def test_action_schema_lists_every_tool():
    schema = reg.action_schema()
    names = [v["properties"]["tool"]["const"] for v in schema["properties"]["action"]["anyOf"]]
    assert names == reg.names()
    assert "run_shell" not in names


def test_prompt_listing_mentions_tools():
    listing = reg.prompt_listing()
    assert "launch_app(app: string)" in listing and "finish(" in listing


async def test_launch_policy(ctx):
    assert (await risk(ctx, "launch_app", app="Notepad")).risk == Risk.SAFE
    assert (await risk(ctx, "launch_app", app="calc")).risk == Risk.SAFE
    r = await risk(ctx, "launch_app", app="cmd")
    assert r.risk == Risk.DENY and "not in the list" in r.deny_reason
    ctx.settings.allowed_apps = ["notepad"]
    assert (await risk(ctx, "launch_app", app="chrome")).risk == Risk.DENY


async def test_press_keys_policy(ctx):
    assert (await risk(ctx, "press_keys", keys=["enter"])).risk == Risk.SAFE
    assert (await risk(ctx, "press_keys", keys=["Control", "A"])).risk == Risk.SAFE
    assert (await risk(ctx, "press_keys", keys=["alt", "f4"])).risk == Risk.CONFIRM
    assert (await risk(ctx, "press_keys", keys=["ctrl", "shift", "k"])).risk == Risk.CONFIRM
    assert (await risk(ctx, "press_keys", keys=["win", "r"])).risk == Risk.DENY
    assert (await risk(ctx, "press_keys", keys=["ctrl", "alt", "delete"])).risk == Risk.DENY
    assert (await risk(ctx, "press_keys", keys=["ctrl", "s"])).risk == Risk.DENY


def test_normalise_combo():
    assert normalise_combo(["shift", "Control", "tab"]) == "ctrl+shift+tab"


async def test_typing_blocked_in_file_dialog(ctx):
    w = await ctx.auto(ctx.fc.launch, "notepad", 5)
    ctx.opened_windows.add(w.handle)
    assert (await risk(ctx, "type_text", text="hi")).risk == Risk.SAFE
    ctx.fc.press_keys(["ctrl", "s"])  # opens the fake Save As dialog
    assert (await risk(ctx, "type_text", text="C:\\Windows\\x.txt")).risk == Risk.DENY
    assert (await risk(ctx, "press_keys", keys=["enter"])).risk == Risk.DENY
    assert (await risk(ctx, "press_keys", keys=["esc"])).risk == Risk.SAFE


async def test_save_file_policy(ctx, approved, tmp_path):
    assert (await risk(ctx, "save_file", path=str(approved / "a.txt"))).risk == Risk.SAFE
    (approved / "exists.txt").write_text("x")
    assert (await risk(ctx, "save_file", path=str(approved / "exists.txt"))).risk == Risk.CONFIRM
    r = await risk(ctx, "save_file", path=str(tmp_path / "outside.txt"))
    assert r.risk == Risk.DENY and "outside" in r.deny_reason


async def test_click_policies(ctx):
    assert (await risk(ctx, "click_control", name="Seven")).risk == Risk.SAFE
    assert (await risk(ctx, "click_control", name="Send")).risk == Risk.CONFIRM
    assert (await risk(ctx, "click_control", name="Delete file")).risk == Risk.CONFIRM
    assert (await risk(ctx, "click_at", x=10, y=10)).risk == Risk.CONFIRM
    assert (await risk(ctx, "close_window", title_contains="Notepad")).risk == Risk.DENY  # none open
    w = await ctx.auto(ctx.fc.launch, "notepad", 5)
    assert (await risk(ctx, "close_window", title_contains="Notepad")).risk == Risk.DENY  # not NOVA's
    ctx.opened_windows.add(w.handle)
    assert (await risk(ctx, "close_window", title_contains="Notepad")).risk == Risk.CONFIRM


async def test_url_policy(ctx):
    assert (await risk(ctx, "open_web_page", url="example.com")).risk == Risk.SAFE
    for bad in ["file:///C:/Windows/win.ini", "javascript:alert(1)", "chrome://settings"]:
        assert (await risk(ctx, "open_web_page", url=bad)).risk == Risk.DENY


async def test_tools_verify_results(ctx, approved):
    t, a = reg.parse("launch_app", {"app": "notepad"})
    r = await t.run(a, ctx)
    assert r.ok and r.verified
    t, a = reg.parse("type_text", {"text": "Hello NOVA"})
    r = await t.run(a, ctx)
    assert r.ok and r.verified
    # The user asked for a file, so the model is told that saving comes next.
    assert "Next step: save it with save_file" in r.message
    t, a = reg.parse("save_file", {"path": str(approved / "hello.txt")})
    r = await t.run(a, ctx)
    assert r.ok and r.verified and ctx.saved
    t, a = reg.parse("type_text", {"text": " more"})
    r = await t.run(a, ctx)
    assert r.ok and "Next step" not in r.message
    assert (approved / "hello.txt").read_text() == "Hello NOVA"


async def test_screenshot_tool(ctx):
    t, a = reg.parse("take_screenshot", {})
    r = await t.run(a, ctx)
    assert r.ok and r.data["screenshot"].endswith(".jpg")


def test_normalise_url_ports():
    from nova.browser.controller import normalise_url
    assert normalise_url("example.com:8080/x") == "https://example.com:8080/x"
    assert normalise_url("http://localhost:3000") == "http://localhost:3000"


async def test_typing_into_window_nova_did_not_open_needs_approval(ctx):
    user_doc = await ctx.auto(ctx.fc.launch, "notepad", 5)  # e.g. the user's own document
    r = await risk(ctx, "type_text", text="oops")
    assert r.risk == Risk.CONFIRM and "did not open" in r.description
    assert (await risk(ctx, "press_keys", keys=["ctrl", "a"])).risk == Risk.CONFIRM
    assert (await risk(ctx, "press_keys", keys=["down"])).risk == Risk.SAFE
    ctx.opened_windows.add(user_doc.handle)
    assert (await risk(ctx, "type_text", text="ok")).risk == Risk.SAFE


async def test_switching_tabs_needs_approval(ctx):
    w = await ctx.auto(ctx.fc.launch, "notepad", 5)
    ctx.opened_windows.add(w.handle)
    assert (await risk(ctx, "press_keys", keys=["ctrl", "tab"])).risk == Risk.CONFIRM


def test_blank_document_titles():
    from nova.computer.apps import is_blank_document
    assert is_blank_document("Untitled - Notepad")
    assert is_blank_document("*Untitled - Notepad")
    assert not is_blank_document("nova-test.txt - Notepad")
    assert not is_blank_document("*shopping.txt - Notepad")


async def test_unrequested_save_is_refused(ctx, approved):
    ctx.instruction = "Open Notepad and type hello"
    r = await risk(ctx, "save_file", path=str(approved / "a.txt"))
    assert r.risk == Risk.DENY and "did not ask" in r.deny_reason


async def test_web_address_cannot_be_typed_into_browser(ctx):
    w = await ctx.auto(ctx.fc.launch, "edge", 5)
    ctx.opened_windows.add(w.handle)
    r = await risk(ctx, "type_text", text="example.com")
    assert r.risk == Risk.DENY and "open_web_page" in r.deny_reason
    assert (await risk(ctx, "type_text", text="hello world")).risk == Risk.SAFE


async def test_click_in_foreign_window_needs_approval(ctx):
    await ctx.auto(ctx.fc.launch, "calculator", 5)
    assert (await risk(ctx, "click_control", name="Two")).risk == Risk.CONFIRM



def test_url_and_launch_detection():
    from nova.tools.builtin import required_launches, url_in_text
    allowed = ["notepad", "calculator", "chrome", "edge", "explorer"]
    assert url_in_text("Go to example.com and tell me") == "example.com"
    assert url_in_text("open https://news.ycombinator.com/item?id=1.") == \
        "https://news.ycombinator.com/item?id=1"
    assert url_in_text(r"save it as D:\Nova AI\out\summary.txt") is None
    assert url_in_text("type hello and save as note.txt") is None
    assert required_launches("Launch Chrome", allowed) == {"chrome"}
    assert required_launches("Open Notepad and type hi", allowed) == {"notepad"}
    assert required_launches("Go to example.com", allowed) == set()
    assert required_launches("Open example.com, then open Notepad", allowed) == {"notepad"}


async def test_no_save_hint_when_not_asked(ctx):
    ctx.instruction = "open notepad and type hello"
    t, a = reg.parse("launch_app", {"app": "notepad"})
    await t.run(a, ctx)
    t, a = reg.parse("type_text", {"text": "hello"})
    r = await t.run(a, ctx)
    assert r.ok and r.verified and "save" not in r.message.lower()


async def test_no_browser_launch_for_a_website(ctx):
    """Found in NOVA's window: 'Open example.com' launched the user's normal Chrome first."""
    ctx.instruction = "Open example.com and tell me what the page says"
    r = await risk(ctx, "launch_app", app="chrome")
    assert r.risk == Risk.DENY and "open_web_page" in r.deny_reason
    assert (await risk(ctx, "launch_app", app="notepad")).risk == Risk.SAFE
    ctx.instruction = "Launch Chrome and go to example.com"
    assert (await risk(ctx, "launch_app", app="chrome")).risk == Risk.SAFE
    ctx.instruction = "Launch Chrome"
    assert (await risk(ctx, "launch_app", app="chrome")).risk == Risk.SAFE


async def test_closing_foreign_window_explains_it_is_not_needed(ctx):
    """Found in NOVA's window: 'Open Calculator' tried three times to close Chrome first."""
    from nova.computer.fake import FakeWindow

    ctx.instruction = "Open Calculator"
    ctx.fc.windows.append(FakeWindow(handle=999, app="chrome",
                                     title="Example Domain - Google Chrome"))
    r = await risk(ctx, "close_window", title_contains="Chrome")
    assert r.risk == Risk.DENY and "launch_app brings an app to the front" in r.deny_reason


def test_api_times_carry_the_time_zone():
    from datetime import datetime

    from nova.api.app import _iso

    assert _iso(datetime(2026, 12, 19, 11, 23)) == "2026-12-19T11:23:00+00:00"
    assert _iso(None) is None


async def test_select_all_then_type_or_delete_asks_first(ctx):
    w = await ctx.auto(ctx.fc.launch, "notepad", 5)
    ctx.opened_windows.add(w.handle)
    t, a = reg.parse("press_keys", {"keys": ["ctrl", "a"]})
    await t.run(a, ctx)
    # Empty window: nothing to lose.
    assert (await risk(ctx, "type_text", text="hi")).risk == Risk.SAFE
    ctx.fc.windows[-1].text = "Start. The harbour is calm."
    r = await risk(ctx, "type_text", text="hi")
    assert r.risk == Risk.CONFIRM and "Replace all the text" in r.description
    assert (await risk(ctx, "press_keys", keys=["backspace"])).risk == Risk.CONFIRM
    t, a = reg.parse("press_keys", {"keys": ["end"]})
    await t.run(a, ctx)  # moving the caret clears the selection
    assert (await risk(ctx, "type_text", text="hi")).risk == Risk.SAFE


async def test_typing_mismatch_never_suggests_select_all(ctx):
    w = await ctx.auto(ctx.fc.launch, "notepad", 5)
    ctx.opened_windows.add(w.handle)
    win = ctx.fc.windows[-1]
    original = ctx.fc.type_text

    def autocorrect(text, cancel):
        original(text.replace("harbour", "harbor"), cancel)
    ctx.fc.type_text = autocorrect  # like Notepad's autocorrect on a real PC
    t, a = reg.parse("type_text", {"text": "The harbour is calm."})
    res = await t.run(a, ctx)
    assert not res.ok and "ctrl+a" not in res.message and "need_user" in res.message
    assert "harbor" in win.text


async def test_file_explorer_only_when_asked(ctx):
    ctx.instruction = "Create a folder Reports and move the PDFs into it"
    r = await risk(ctx, "launch_app", app="explorer")
    assert r.risk == Risk.DENY and "move_files" in r.deny_reason
    ctx.instruction = "Open File Explorer"
    assert (await risk(ctx, "launch_app", app="explorer")).risk == Risk.SAFE


async def test_no_keys_or_typing_in_novas_browser(ctx):
    w = await ctx.auto(ctx.fc.launch, "chrome", 5)
    ctx.opened_windows.add(w.handle)
    ctx.web_page_opened = True
    for tool, args in [("press_keys", {"keys": ["ctrl", "a"]}), ("type_text", {"text": "x"}),
                       ("click_at", {"x": 5, "y": 5})]:
        r = await risk(ctx, tool, **args)
        assert r.risk == Risk.DENY and "read_web_page" in r.deny_reason, tool
    await ctx.auto(ctx.fc.launch, "notepad", 5)  # another window in front: allowed again
    ctx.opened_windows.add(ctx.fc.windows[-1].handle)
    assert (await risk(ctx, "type_text", text="x")).risk == Risk.SAFE
