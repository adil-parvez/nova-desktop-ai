"""Phase 2 web tasks end to end with a scripted model and the simulated browser."""

from nova.browser.controller import FakePage, PageSignals, WebElement
from tests.conftest import act, finish, plan
from tests.e2e.test_agent_e2e import run_to_end


def _form_site():
    return {"shop.test": FakePage(url="https://shop.test/contact", title="Contact", parts={
        "e1": WebElement(ref="e1", tag="input", label="Full name", editable=True, in_form=True),
        "e2": WebElement(ref="e2", tag="select", label="Topic", options=["Sales", "Support"],
                         in_form=True),
        "e3": WebElement(ref="e3", tag="button", text="Send message", in_form=True,
                         is_submit=True)}),
        "login.test": FakePage(url="https://login.test/", title="Sign in",
                               signals=PageSignals(password_field=True), parts={
            "e1": WebElement(ref="e1", tag="input", type="password", label="Password",
                             editable=True, in_form=True)})}


async def test_fill_and_submit_form_asks_before_submitting(make_services):
    svc, _, _ = make_services([
        plan("Open the form", "Fill it in", "Send it"),
        act("open_web_page", url="shop.test"), act("list_page_parts"),
        act("fill_web_field", ref="e1", text="Alice"),
        act("choose_web_option", ref="e2", option="Support"),
        act("click_web", ref="e3"), finish("Sent the form."),
    ], pages=_form_site())
    t = await run_to_end(svc, "Fill in the contact form on shop.test as Alice, topic Support, "
                              "and send it", approve=True)
    assert t.status == "completed", t.error
    assert [s.tool for s in t.steps] == ["open_web_page", "list_page_parts", "fill_web_field",
                                         "choose_web_option", "click_web"]
    assert svc.browser.values == {"e1": "Alice", "e2": "Support"}
    assert svc.browser.clicked == ["e3"]
    assert t.steps[4].status == "done"  # ran only after the approval


async def test_denied_submit_is_not_clicked(make_services):
    svc, _, _ = make_services([
        plan("Open", "Send"), act("open_web_page", url="shop.test"),
        act("fill_web_field", ref="e1", text="Alice"),
        act("click_web", ref="e3"), finish("Could not send.", status="failed"),
    ], pages=_form_site())
    t = await run_to_end(svc, "Send the contact form on shop.test", approve=False)
    assert svc.browser.clicked == []
    assert t.steps[2].status == "denied"


async def test_empty_field_stops_the_first_send_and_the_report_shows_real_values(make_services):
    """Regression: the real model sent a form with the message empty and said it was in."""
    site = _form_site()
    site["shop.test"].parts["e4"] = WebElement(ref="e4", tag="textarea", label="Message",
                                               editable=True, in_form=True)
    svc, _, _ = make_services([
        plan("Open", "Fill", "Send"), act("open_web_page", url="shop.test"),
        act("fill_web_field", ref="e1", text="Alice"),
        act("click_web", ref="e3"),                       # refused: Message is empty
        act("fill_web_field", ref="e4", text="Hello"),
        act("click_web", ref="e3"), finish("Sent."),
    ], pages=site)
    t = await run_to_end(svc, "Fill in the form on shop.test as Alice with message Hello and "
                              "send it", approve=True)
    assert [s.status for s in t.steps][2:] == ["blocked", "done", "done"]
    assert "Message should be 'Hello' but is empty" in t.steps[2].result
    assert svc.browser.clicked == ["e3"]
    assert "sent with: Full name = 'Alice'; Topic = 'Sales'; Message = 'Hello'" in t.steps[4].result


async def test_password_is_never_typed_and_user_is_asked(make_services):
    svc, _, prov = make_services([
        plan("Open", "Sign in"), act("open_web_page", url="login.test"),
        act("fill_web_field", ref="e1", text="hunter2"),
        finish("Please type your password in NOVA's browser.", status="need_user"),
    ], pages=_form_site())
    t = await run_to_end(svc, "Sign in to login.test", approve=True)
    assert t.status == "needs_user"
    assert t.steps[1].status == "blocked" and "never types passwords" in t.steps[1].result
    assert svc.browser.values == {}


async def test_password_and_card_in_instruction_are_never_stored(make_services):
    svc, _, prov = make_services([
        plan("Open", "Sign in"), act("open_web_page", url="login.test"),
        act("fill_web_field", ref="e1", text="Sup3rSecret"),
        finish("Use Sup3rSecret and card 4242424242424242 yourself.", status="need_user"),
    ], pages=_form_site())
    t = await run_to_end(svc, "Sign in to login.test with password Sup3rSecret and pay with "
                              "card 4242 4242 4242 4242", approve=True)
    stored = [t.instruction, t.summary or "", t.error or ""]
    for s in t.steps:
        stored += [str(s.args), s.reason or "", s.result or ""]
    stored += [str(a.detail) for a in svc.db.audit_entries()]
    stored += [m.content for call in prov.calls for m in call["messages"]]
    joined = "\n".join(stored)
    assert "Sup3rSecret" not in joined
    assert "4242 4242 4242 4242" not in joined and "4242424242424242" not in joined
    assert "[hidden]" in t.instruction and "[card number hidden]" in t.instruction


async def test_done_is_refused_until_the_form_is_really_sent(make_services):
    """Regression: the real model said "successfully submitted" without sending, after
    clicking a text box instead of Send."""
    svc, _, _ = make_services([
        plan("Open", "Fill", "Send"), act("open_web_page", url="shop.test"),
        act("fill_web_field", ref="e1", text="Alice"),
        act("choose_web_option", ref="e2", option="Support"),
        act("click_web", ref="e1"),                      # not the send button
        finish("The form was successfully submitted."),  # refused: nothing was sent
        act("click_web", ref="e3"), finish("Sent."),
    ], pages=_form_site())
    t = await run_to_end(svc, "Fill in the form on shop.test with full name Alice, topic "
                              "Support, and send it", approve=True)
    assert t.status == "completed" and svc.browser.clicked == ["e1", "e3"]
    assert "Every field the user gave is filled in correctly" in t.steps[2].result
    assert "Next: click the send button 'Send message' (e3)" in t.steps[2].result


async def test_repeating_a_blocked_action_repeats_its_hint(make_services, approved):
    svc, _, _ = make_services([
        {"goal": "x", "clarification": "", "steps": [
            {"do": f"Delete {approved / 'Docs' / 'b.txt'}", "tool": "delete_files"},
            {"do": f"List {approved / 'Docs'}", "tool": "list_folder"}]},
        act("delete_files", paths=[str(approved / "Docs" / "b.txt")]),
        act("delete_files", paths=[str(approved / "Docs" / "b.txt")]),
        act("list_folder", path=str(approved / "Docs")), finish("x", status="failed")])
    (approved / "files" / "Docs").mkdir(parents=True)
    (approved / "files" / "Docs" / "b.txt").write_text("B")
    t = await run_to_end(svc, f"In {approved / 'files'} delete Docs\\b.txt")
    assert [s.status for s in t.steps] == ["blocked", "blocked", "done"]
    assert all("Did you mean" in s.result for s in t.steps[:2])
    # Listing the wrong folder lists the one clearly meant, and says so.
    assert "does not exist, so NOVA listed" in t.steps[2].result
    # The plan now shows the right paths.
    last_prompt = svc.models.provider.calls[-1]["messages"][-1].content
    assert str(approved / "files" / "Docs" / "b.txt") in last_prompt
