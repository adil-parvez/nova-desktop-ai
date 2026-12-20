"""Phase 2 package 2: OCR fallback, control states, set_control, before/after check."""

import pytest

from nova.browser.controller import FakeBrowser
from nova.computer.base import AutomationError, UIElement
from nova.computer.fake import FakeWindow, fake_backend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.paths import FolderGuard
from nova.tools.base import Risk, ToolContext
from nova.tools.builtin import default_registry

reg = default_registry()


@pytest.fixture
def ctx(approved, tmp_path):
    computer, fc = fake_backend()
    c = ToolContext(task_id="t", computer=computer, automation=ThreadRunner("t"),
                    browser=FakeBrowser(), browser_runner=ThreadRunner("b"),
                    settings=AppSettings(), folders=FolderGuard([str(approved)]), data_dir=tmp_path,
                    instruction="change the settings")
    c.fc = fc  # type: ignore[attr-defined]
    return c


def _window(ctx, **kw) -> FakeWindow:
    w = FakeWindow(handle=500 + len(ctx.fc.windows), app="viewer", title="Viewer", **kw)
    ctx.fc.windows.append(w)
    ctx.fc.focused = w.handle
    ctx.opened_windows.add(w.handle)
    return w


async def run(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.run(a, ctx)


async def risk(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.assess(a, ctx)


def test_element_description_shows_states():
    e = UIElement(name="Word wrap", control_type="CheckBox", toggled=True)
    assert e.describe() == "CheckBox 'Word wrap', on"
    e = UIElement(name="Font", control_type="ComboBox", value="Consolas", expanded=False,
                  enabled=False)
    assert e.describe() == "ComboBox 'Font', value 'Consolas', closed, disabled"
    assert UIElement(name="Tab", control_type="TabItem", selected=False).describe() == "TabItem 'Tab'"


async def test_read_window_falls_back_to_ocr(ctx):
    _window(ctx, text="", ocr_text="Invoice 42\nTotal 9.99")
    r = await run(ctx, "read_window")
    assert r.ok and "read with OCR" in r.message and "Invoice 42" in r.message


async def test_read_window_uses_accessible_text_when_there_is_enough(ctx):
    _window(ctx, text="A long enough accessible text line.", ocr_text="should not be used")
    r = await run(ctx, "read_window")
    assert "OCR" not in r.message and "accessible text line" in r.message
    r = await run(ctx, "read_window", ocr=True)
    assert "should not be used" in r.message


async def test_ocr_failure_is_reported(ctx):
    _window(ctx, text="")

    def broken(handle, budget):
        raise AutomationError("Windows has no text recognition language installed")

    ctx.computer.reader.ocr_window = broken
    r = await run(ctx, "read_window")
    assert not r.ok and "OCR could not run" in r.message


async def test_set_control_changes_state_and_reports_it(ctx):
    _window(ctx, elements=[UIElement(name="Word wrap", control_type="CheckBox", toggled=False),
                           UIElement(name="Font", control_type="ComboBox", expanded=False),
                           UIElement(name="OK", control_type="Button")])
    assert (await risk(ctx, "set_control", name="Word wrap", action="toggle")).risk == Risk.SAFE
    r = await run(ctx, "set_control", name="Word wrap", action="toggle")
    assert r.ok and "on" in r.message
    r = await run(ctx, "set_control", name="Font", action="expand")
    assert r.ok and r.verified and "open" in r.message
    with pytest.raises(AutomationError, match="cannot be"):
        await run(ctx, "set_control", name="OK", action="expand")
    r = await risk(ctx, "set_control", name="Delete all", action="select")
    assert r.risk == Risk.CONFIRM


async def test_set_control_in_a_foreign_window_needs_approval(ctx):
    w = _window(ctx, elements=[UIElement(name="Wrap", control_type="CheckBox", toggled=False)])
    ctx.opened_windows.discard(w.handle)
    assert (await risk(ctx, "set_control", name="Wrap", action="toggle")).risk == Risk.CONFIRM


async def test_click_that_changes_nothing_is_flagged(ctx):
    _window(ctx, text="Static page", elements=[UIElement(name="Help", control_type="Button")])
    r = await run(ctx, "click_control", name="Help")
    assert r.ok and r.verified is False and "Nothing in the window seems to have changed" in r.message


async def test_click_that_changes_the_window_is_verified(ctx):
    t, a = reg.parse("launch_app", {"app": "calculator"})
    await t.run(a, ctx)
    r = await run(ctx, "click_control", name="Two")
    assert r.verified is True and "Nothing" not in r.message


async def test_list_controls_shows_states(ctx):
    _window(ctx, elements=[UIElement(name="Word wrap", control_type="CheckBox", toggled=True)])
    r = await run(ctx, "list_controls")
    assert "CheckBox 'Word wrap', on" in r.message
