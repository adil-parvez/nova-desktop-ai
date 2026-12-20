"""Phase 2 package 3: the optional local vision model and the tools that use it."""

import json

import httpx
import pytest

from nova.ai.manager import ModelManager
from nova.ai.ollama import OllamaProvider
from nova.ai.vision import VisionService, VisionUnavailable
from nova.browser.controller import FakeBrowser, FakePage, WebElement
from nova.computer.base import Rect, UIElement
from nova.computer.fake import FakeWindow, fake_backend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings, ModelSettings
from nova.security.paths import FolderGuard
from nova.tools.base import Risk, ToolContext
from nova.tools.builtin import default_registry
from tests.conftest import ScriptedVisionProvider

reg = default_registry()


def _service(look=None, *, enabled=True, free=8.0, models=("qwen3:4b", "qwen3-vl:4b")):
    prov = ScriptedVisionProvider(look=look, models=models)
    settings = ModelSettings(vision_enabled=enabled)
    return VisionService(prov, ModelManager(prov, settings), settings, free_ram=lambda: free), prov


def test_settings_default_off_and_old_null_model_name():
    s = ModelSettings()
    assert s.vision_enabled is False and s.vision_model == "qwen3-vl:4b"
    assert ModelSettings.model_validate({"vision_model": None}).vision_model == "qwen3-vl:4b"
    assert AppSettings.model_validate({"model": {"vision_model": None}}).model.vision_model


async def test_locate_unloads_the_reasoning_model_first():
    svc, prov = _service(lambda p: {"found": True, "label": "gear icon", "point_2d": [900, 50]})
    prov.loaded = ["qwen3:4b"]
    point = await svc.locate(b"jpeg", "the gear icon", "the window 'Viewer'")
    assert point is not None and (point.x, point.y) == (0.9, 0.05) and point.label == "gear icon"
    assert prov.unloaded == ["qwen3:4b"]
    call = prov.vision_calls[0]
    assert call["loaded"] == [] and call["keep_alive"] == "0s"  # nothing else in memory
    assert "the gear icon" in call["prompt"] and "0 to 1000" in call["prompt"]
    assert svc.calls and svc.calls[0]["kind"] == "locate"


@pytest.mark.parametrize("reply", [
    {"found": False, "label": "", "point_2d": [0, 0]},
    {"found": True, "label": "x", "point_2d": [0, 0]},       # no real point
    {"found": True, "label": "x", "point_2d": [1200, 10]},   # off the picture
    {"found": True, "label": "x", "point_2d": [5]},
])
async def test_locate_not_found(reply):
    svc, _ = _service(lambda p: reply)
    assert await svc.locate(b"jpeg", "a star", "a page") is None


async def test_vision_refuses_when_off_missing_or_short_of_memory():
    svc, prov = _service(enabled=False)
    with pytest.raises(VisionUnavailable, match="turned off"):
        await svc.locate(b"j", "x", "y")
    svc, prov = _service(models=("qwen3:4b",))
    with pytest.raises(VisionUnavailable, match="not downloaded"):
        await svc.ask(b"j", "what is shown?", "y")
    svc, prov = _service(free=2.5)
    with pytest.raises(VisionUnavailable, match="2.5 GB of memory is free"):
        await svc.locate(b"j", "x", "y")
    assert prov.vision_calls == []


async def test_ollama_sends_the_picture_only_to_the_local_server():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"model": "qwen3-vl:4b", "message": {
            "role": "assistant", "content": '{"answer": "A gear"}'}})

    p = OllamaProvider(transport=httpx.MockTransport(handler))
    r = await p.vision_json("qwen3-vl:4b", b"\xff\xd8pic", "What?", {"type": "object"},
                            num_ctx=4096, keep_alive="0s")
    assert r.content == '{"answer": "A gear"}'
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    msg = seen["body"]["messages"][0]
    assert msg["images"] == ["/9hwaWM="] and msg["content"] == "What?"
    assert seen["body"]["think"] is False and seen["body"]["keep_alive"] == "0s"
    assert seen["body"]["format"] == {"type": "object"}


# ------------------------------------------------------------------ tools
def _ctx(tmp_path, look=None, *, browser=None, enabled=True):
    computer, fc = fake_backend()
    settings = AppSettings()
    settings.model.vision_enabled = enabled
    prov = ScriptedVisionProvider(look=look)
    vision = VisionService(prov, ModelManager(prov, settings.model), settings.model,
                           free_ram=lambda: 8.0)
    c = ToolContext(task_id="t", computer=computer, automation=ThreadRunner("t"),
                    browser=browser or FakeBrowser(), browser_runner=ThreadRunner("b"),
                    settings=settings, folders=FolderGuard([]), data_dir=tmp_path,
                    instruction="click the gear icon", vision=vision)
    c.fc = fc  # type: ignore[attr-defined]
    return c


def _toolbar(ctx, opened=True) -> FakeWindow:
    """A window (at 100,100 - 900,700 on the fake screen) with icon buttons that have no names."""
    w = FakeWindow(handle=700, app="viewer", title="Viewer", elements=[
        UIElement(name="", control_type="Button", rect=Rect(left=800, top=110, right=840, bottom=150)),
        UIElement(name="", control_type="Button", rect=Rect(left=850, top=110, right=890, bottom=150)),
    ])
    ctx.fc.windows.append(w)
    ctx.fc.focused = w.handle
    if opened:
        ctx.opened_windows.add(w.handle)
    return w


def _gear(prompt):  # the gear is the second button: centre (870, 130) on the screen
    if "gear" in prompt:  # (870-100)/800 = 0.9625, (130-100)/600 = 0.05 of the window
        return {"found": True, "label": "gear icon", "point_2d": [962, 50]}
    if "bin" in prompt:
        return {"found": True, "label": "bin icon", "point_2d": [887, 50]}
    return {"found": False, "label": "", "point_2d": [0, 0]}


async def call(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    assessment = await t.assess(a, ctx)
    result = await t.run(a, ctx) if assessment.risk != Risk.DENY else None
    return assessment, result


async def test_find_then_click_an_icon_on_the_desktop(tmp_path):
    ctx = _ctx(tmp_path, _gear)
    _toolbar(ctx)
    a, r = await call(ctx, "find_by_look", description="the gear icon at the top right")
    assert a.risk == Risk.SAFE and r.ok, r.message
    assert "'gear icon' at (870, 130)" in r.message and "Button with no name" in r.message
    assert r.data["screenshot"].endswith(".jpg")  # the picture, with a ring where it pointed
    t, args = reg.parse("click_found", {})
    a = await t.assess(args, ctx)
    assert a.risk == Risk.SAFE, a.description
    r = await t.run(args, ctx)
    assert r.ok and "click 870,130 left" in ctx.fc.log
    assert ctx.found is None  # one click per look
    a, _ = await call(ctx, "click_found")
    assert a.risk == Risk.DENY and "find_by_look first" in a.deny_reason


async def test_click_found_asks_for_risky_icons_and_other_windows(tmp_path):
    ctx = _ctx(tmp_path, _gear)
    _toolbar(ctx)
    await call(ctx, "find_by_look", description="the bin icon")
    t, args = reg.parse("click_found", {})
    a = await t.assess(args, ctx)
    assert a.risk == Risk.CONFIRM and "delete" in a.description
    # A window NOVA did not open: the user decides.
    ctx2 = _ctx(tmp_path, _gear)
    _toolbar(ctx2, opened=False)
    await call(ctx2, "find_by_look", description="the gear icon")
    assert (await t.assess(args, ctx2)).risk == Risk.CONFIRM
    # The window in front changed since the look: look again.
    ctx2.fc.windows.append(FakeWindow(handle=701, app="notepad", title="Untitled - Notepad"))
    ctx2.fc.focused = 701
    a = await t.assess(args, ctx2)
    assert a.risk == Risk.DENY and "find_by_look again" in a.deny_reason


async def test_nothing_identifiable_at_the_point_needs_approval(tmp_path):
    ctx = _ctx(tmp_path, lambda p: {"found": True, "label": "blue dot", "point_2d": [500, 500]})
    _toolbar(ctx)
    _, r = await call(ctx, "find_by_look", description="the blue dot")
    assert r.ok and "nothing NOVA can identify" in r.message
    t, args = reg.parse("click_found", {})
    assert (await t.assess(args, ctx)).risk == Risk.CONFIRM


async def test_not_found_and_vision_off(tmp_path):
    ctx = _ctx(tmp_path, _gear)
    _toolbar(ctx)
    _, r = await call(ctx, "find_by_look", description="a red star")
    assert not r.ok and "did not find a red star" in r.message
    off = _ctx(tmp_path, _gear, enabled=False)
    a, _ = await call(off, "find_by_look", description="the gear icon")
    assert a.risk == Risk.DENY and "Vision is turned off" in a.deny_reason
    a, _ = await call(off, "look_at_screen", question="Which icon is highlighted?")
    assert a.risk == Risk.DENY


ICON_PAGE = FakePage(url="http://127.0.0.1:8765/icons.html", title="Toolbar test", parts={
    "e5": WebElement(ref="e5", tag="button", role="button"),
    "e6": WebElement(ref="e6", tag="button", role="button"),
    "e7": WebElement(ref="e7", tag="button", role="button", in_form=True, is_submit=True,
                     text="Go"),
}, spots={"e5": (1100, 10, 1150, 60), "e6": (1170, 10, 1220, 60), "e7": (10, 300, 90, 340)},
    links={"e6": "settings.local"})


async def test_find_and_click_on_a_web_page(tmp_path):
    def look(prompt):  # e6: centre (1195, 35) of a 1280x800 page
        if "gear" in prompt:
            return {"found": True, "label": "gear", "point_2d": [934, 44]}
        return {"found": True, "label": "go button", "point_2d": [39, 400]}

    browser = FakeBrowser({"127.0.0.1:8765": ICON_PAGE,
                           "settings.local": FakePage(url="https://settings.local/",
                                                      title="Settings")})
    ctx = _ctx(tmp_path, look, browser=browser)
    browser.open("http://127.0.0.1:8765/icons.html")
    ctx.web_page_opened = True
    _, r = await call(ctx, "find_by_look", description="the gear icon")
    assert r.ok and "on the page" in r.message and "a button with no name" in r.message
    t, args = reg.parse("click_found", {})
    assert (await t.assess(args, ctx)).risk == Risk.SAFE
    r = await t.run(args, ctx)
    assert r.ok and browser.clicked == ["e6"] and "Now on 'Settings'" in r.message
    # A form's send button found by look goes through click_web and its checks instead.
    browser.open("http://127.0.0.1:8765/icons.html")
    await call(ctx, "find_by_look", description="the go button")
    a = await t.assess(args, ctx)
    assert a.risk == Risk.DENY and "click_web" in a.deny_reason


async def test_look_at_screen_answers_from_the_picture(tmp_path):
    ctx = _ctx(tmp_path, lambda p: {"answer": "The star icon is highlighted."})
    _toolbar(ctx)
    a, r = await call(ctx, "look_at_screen", question="Which icon is highlighted?")
    assert a.risk == Risk.SAFE and r.ok and "star icon is highlighted" in r.message
    assert r.data["text"] == "The star icon is highlighted."
