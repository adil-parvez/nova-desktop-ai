"""Risk policy and results of the Phase 2 web tools (simulated browser)."""

import pytest

from nova.browser.controller import (
    FakeBrowser,
    FakePage,
    PageSignals,
    SearchResult,
    WebElement,
    search_url,
)
from nova.computer.fake import fake_backend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.paths import FolderGuard
from nova.tools.base import Risk, ToolContext
from nova.tools.builtin import default_registry
from nova.tools.web import _luhn_card

reg = default_registry()


def _site() -> dict:
    form = FakePage(url="https://shop.test/form", title="Contact", parts={
        "e1": WebElement(ref="e1", tag="input", label="Full name", editable=True, in_form=True),
        "e2": WebElement(ref="e2", tag="select", label="Topic", options=["Sales", "Support"],
                         in_form=True),
        "e3": WebElement(ref="e3", tag="button", text="Send message", in_form=True,
                         is_submit=True),
        "e4": WebElement(ref="e4", tag="a", text="About us", href="https://shop.test/about"),
        "e5": WebElement(ref="e5", tag="a", text="Report", href="https://shop.test/r.pdf"),
        "e6": WebElement(ref="e6", tag="button", text="Buy now"),
        "e7": WebElement(ref="e7", tag="input", type="password", label="Password",
                         editable=True, in_form=True),
        "e8": WebElement(ref="e8", tag="input", label="Card number", autocomplete="cc-number",
                         editable=True, in_form=True),
        "e9": WebElement(ref="e9", tag="input", label="Notes", editable=True),
        "e10": WebElement(ref="e10", tag="button", text="Next", in_form=True),
    }, links={"e4": "about.test"})
    about = FakePage(url="https://about.test/", title="About", text="We sell mugs.",
                     parts={"e1": WebElement(ref="e1", tag="a", text="Home")})
    return {"shop.test": form, "about.test": about}


@pytest.fixture
def ctx(approved, tmp_path):
    computer, _ = fake_backend()
    c = ToolContext(task_id="t", computer=computer, automation=ThreadRunner("t"),
                    browser=FakeBrowser(_site()), browser_runner=ThreadRunner("b"),
                    settings=AppSettings(), folders=FolderGuard([str(approved)]), data_dir=tmp_path,
                    instruction="fill in the contact form on shop.test")
    return c


async def risk(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.assess(a, ctx)


async def run(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.run(a, ctx)


async def _open(ctx):
    await run(ctx, "open_web_page", url="shop.test")


async def test_web_tools_need_a_page_opened_in_this_task(ctx):
    for tool, args in [("list_page_parts", {}), ("click_web", {"ref": "e4"}),
                       ("fill_web_field", {"ref": "e1", "text": "x"}), ("go_back", {}),
                       ("scroll_web", {"direction": "down"})]:
        r = await risk(ctx, tool, **args)
        assert r.risk == Risk.DENY and "open_web_page or search_web" in r.deny_reason, tool


async def test_click_policy(ctx):
    await _open(ctx)
    assert (await risk(ctx, "click_web", ref="e4")).risk == Risk.SAFE
    # Empty fields: the first click is refused with their names, the second asks the user
    # and shows every value (the real model once sent a form with the message empty).
    r = await risk(ctx, "click_web", ref="e3")
    assert r.risk == Risk.DENY and "still empty: Full name" in r.deny_reason
    r = await risk(ctx, "click_web", ref="e3")
    assert r.risk == Risk.CONFIRM and "submits the form with: Full name = (empty)" in r.description
    assert "Password = (hidden)" in r.description and "Topic = 'Sales'" in r.description
    r = await risk(ctx, "click_web", ref="e6")
    assert r.risk == Risk.CONFIRM and "Buy now" in r.description
    r = await risk(ctx, "click_web", ref="e5")
    assert r.risk == Risk.CONFIRM and "downloads a file" in r.description
    r = await risk(ctx, "click_web", ref="e99")
    assert r.risk == Risk.DENY and "list_page_parts" in r.deny_reason
    r = await risk(ctx, "click_web", ref="Send")
    assert r.risk == Risk.DENY


async def test_form_buttons_on_sign_in_or_payment_pages_need_approval(ctx):
    await _open(ctx)
    assert (await risk(ctx, "click_web", ref="e10")).risk == Risk.SAFE
    ctx.browser.current.signals = PageSignals(password_field=True)
    r = await risk(ctx, "click_web", ref="e10")
    assert r.risk == Risk.CONFIRM and "sign-in or payment" in r.description


async def test_download_without_approved_folder_is_refused(ctx):
    await _open(ctx)
    ctx.folders = FolderGuard([])
    r = await risk(ctx, "click_web", ref="e5")
    assert r.risk == Risk.DENY and "approved folder" in r.deny_reason


async def test_download_folder_is_set_only_during_the_click(ctx, approved):
    await _open(ctx)
    seen = []
    orig = ctx.browser.click

    def spy(ref):
        seen.append(ctx.browser.download_dir)
        return orig(ref)

    ctx.browser.click = spy
    await run(ctx, "click_web", ref="e5")
    await run(ctx, "click_web", ref="e6")
    assert seen[0] is not None and seen[0].name == approved.name and seen[1] is None
    assert ctx.browser.download_dir is None


async def test_never_types_secrets(ctx):
    await _open(ctx)
    r = await risk(ctx, "fill_web_field", ref="e7", text="hunter2")
    assert r.risk == Risk.DENY and "never types passwords" in r.deny_reason
    r = await risk(ctx, "fill_web_field", ref="e8", text="4111 1111 1111 1111")
    assert r.risk == Risk.DENY
    r = await risk(ctx, "fill_web_field", ref="e9", text="4111 1111 1111 1111")
    assert r.risk == Risk.DENY and "card number" in r.deny_reason
    r = await risk(ctx, "fill_web_field", ref="e3", text="x")
    assert r.risk == Risk.DENY and "not a text field" in r.deny_reason
    assert (await risk(ctx, "fill_web_field", ref="e1", text="Alice")).risk == Risk.SAFE


def test_card_number_check():
    assert _luhn_card("4111 1111 1111 1111") and _luhn_card("5500-0000-0000-0004")
    assert not _luhn_card("4111 1111 1111 1112") and not _luhn_card("+880 1711 000000")
    assert not _luhn_card("hello")


async def test_fill_and_choose_report_the_result(ctx):
    await _open(ctx)
    r = await run(ctx, "fill_web_field", ref="e1", text="Alice")
    assert r.ok and r.verified and "Alice" in r.message
    assert (await risk(ctx, "choose_web_option", ref="e2", option="Support")).risk == Risk.SAFE
    r = await run(ctx, "choose_web_option", ref="e2", option="Support")
    assert r.ok and ctx.browser.values["e2"] == "Support"
    assert (await risk(ctx, "choose_web_option", ref="e1", option="x")).risk == Risk.DENY


async def test_click_returns_the_new_page_parts(ctx):
    await _open(ctx)
    r = await run(ctx, "click_web", ref="e4")
    assert "Now on 'About'" in r.message and '"Home" [ref=e1]' in r.message
    r = await run(ctx, "go_back")
    assert "Now on 'Contact'" in r.message


async def test_page_parts_carry_a_notice_on_sensitive_pages(ctx):
    await _open(ctx)
    r = await run(ctx, "list_page_parts")
    assert "NOTE" not in r.message
    ctx.browser.current.signals = PageSignals(captcha=True, password_field=True)
    r = await run(ctx, "list_page_parts")
    assert "need_user" in r.message and "CAPTCHA" in r.message


async def test_enter_in_a_form_needs_approval(ctx):
    await _open(ctx)
    assert (await risk(ctx, "press_web_key", key="Enter")).risk == Risk.SAFE
    ctx.browser.focused = lambda: WebElement(ref="", tag="input", in_form=True)
    r = await risk(ctx, "press_web_key", key="Enter")
    assert r.risk == Risk.CONFIRM and "submit" in r.description
    assert (await risk(ctx, "press_web_key", key="Tab")).risk == Risk.SAFE
    with pytest.raises(ValueError):
        reg.parse("press_web_key", {"key": "Control+W"})


async def test_search_web_opens_results(ctx):
    ctx.instruction = "search the web for mugs"
    assert (await risk(ctx, "search_web", query="blue mugs & cups")).risk == Risk.SAFE
    r = await run(ctx, "search_web", query="blue mugs & cups")
    assert r.ok and ctx.web_page_opened
    assert "q=blue+mugs+%26+cups" in ctx.browser.current.url
    assert search_url("https://x.test/s?q={query}", "a b") == "https://x.test/s?q=a+b"



async def test_search_web_lists_titles_in_order(ctx):
    ctx.browser.pages["html.duckduckgo.com"] = FakePage(
        url="https://html.duckduckgo.com/html/?q=x", title="x at DuckDuckGo",
        text="All regions Argentina Australia ...", results=[
            SearchResult(title="First title", url="https://a.test/", snippet="About A."),
            SearchResult(title="Second title", url="https://b.test/")])
    r = await run(ctx, "search_web", query="x")
    assert "1. First title\n   https://a.test/\n   About A.\n2. Second title" in r.message
    assert "Argentina" not in r.message


async def test_tabs(ctx):
    assert "not open" in (await run(ctx, "list_tabs")).message
    await _open(ctx)
    assert "<- current" in (await run(ctx, "list_tabs")).message
    assert (await run(ctx, "switch_tab", index=0)).ok


async def test_filling_a_dropdown_chooses_the_matching_option(ctx):
    await _open(ctx)
    r = await risk(ctx, "fill_web_field", ref="e2", text="support")
    assert r.risk == Risk.SAFE and "Choose" in r.description
    res = await run(ctx, "fill_web_field", ref="e2", text="support")
    assert res.ok and ctx.browser.values["e2"] == "Support"
    r = await risk(ctx, "fill_web_field", ref="e2", text="Billing")
    assert r.risk == Risk.DENY and "choose_web_option" in r.deny_reason and "Sales" in r.deny_reason


def test_values_the_user_gave_are_found_and_checked():
    from nova.browser.controller import FormField
    from nova.tools.web import expected_values, form_problems

    ask = ("Open http://127.0.0.1:8765/form.html, fill in the contact form with name Test User, "
           "email test@example.com, topic Support, message Hello from NOVA, and send it.")
    fields = [FormField(label="Full name", value="Test User", kind="text"),
              FormField(label="Email", value="test@example.com", kind="email"),
              FormField(label="Topic", value="Sales", kind="select",
                        options=["Sales", "Support", "Other"]),
              FormField(label="Message", value="", kind="textarea")]
    assert expected_values(ask, fields) == {"Full name": "Test User", "Email": "test@example.com",
                                            "Topic": "Support", "Message": "Hello from NOVA"}
    wrong, empty = form_problems(ask, fields)
    assert wrong == ["Topic should be 'Support' but is 'Sales'",
                     "Message should be 'Hello from NOVA' but is empty"]
    assert empty == []
    fields[2].value, fields[3].value = "Support", "Hello from NOVA"
    assert form_problems(ask, fields) == ([], [])


async def test_wrong_values_block_sending_twice_then_the_card_warns(ctx):
    ctx.instruction = "Fill in the form on shop.test with full name Alice, topic Support and send it"
    await _open(ctx)
    await run(ctx, "fill_web_field", ref="e1", text="Alice")
    for _ in range(2):
        r = await risk(ctx, "click_web", ref="e3")
        assert r.risk == Risk.DENY and "Topic should be 'Support' but is 'Sales'" in r.deny_reason
    ctx.warned_forms.add("https://shop.test/form#e3")  # other empty fields already warned about
    r = await risk(ctx, "click_web", ref="e3")
    assert r.risk == Risk.CONFIRM and "WARNING, not as the user asked: Topic" in r.description


def test_summary_gets_the_values_really_sent():
    from nova.agent.engine import _with_sent_values

    sent = ["Full name = 'Test User'", "Topic = 'Sales'", "Message = (empty)"]
    out = _with_sent_values("Sent with Topic: Support.", sent)
    assert out.endswith("What the form really sent: Full name = 'Test User'; Topic = 'Sales'; "
                        "Message = (empty).")
    ok = "Sent: Test User, Sales, message empty."
    assert _with_sent_values(ok, sent) == ok
