"""NOVA's browser against a real Chromium and a local test site.

Runs where a Chromium is available: NOVA_TEST_CHROMIUM=<path to chrome>, or one that
`playwright install chromium` put in place. Headless, and without Chrome's sandbox
only because CI runners do not allow it; NOVA itself always runs with the sandbox.
"""

import os
from pathlib import Path

import pytest

from nova.browser.controller import PlaywrightBrowser
from nova.computer.base import AutomationError
from tests.web_support.server import TestSite


def _chromium() -> str | None:
    path = os.environ.get("NOVA_TEST_CHROMIUM")
    if path and Path(path).exists():
        return path
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = p.chromium.executable_path
            if Path(exe).exists():
                return exe
    except Exception:  # noqa: BLE001
        pass
    for cand in ("/opt/pw-browsers/chromium",):
        if Path(cand).exists():
            return cand
    return None


CHROMIUM = _chromium()
if CHROMIUM is None and os.environ.get("NOVA_REQUIRE_BROWSER_TESTS"):
    raise RuntimeError("NOVA_REQUIRE_BROWSER_TESTS is set but no Chromium was found")
pytestmark = pytest.mark.skipif(CHROMIUM is None, reason="no Chromium for browser tests")


@pytest.fixture(scope="module")
def site():
    with TestSite() as s:
        yield s


@pytest.fixture
def browser(tmp_path):
    b = PlaywrightBrowser(tmp_path / "profile", executable_path=CHROMIUM, headless=True,
                          sandbox=False)
    yield b
    b.close()


def _ref(snapshot: str, needle: str) -> str:
    for line in snapshot.splitlines():
        if needle in line and "[ref=" in line:
            return line.split("[ref=")[1].split("]")[0]
    raise AssertionError(f"{needle!r} not in snapshot:\n{snapshot}")


def test_snapshot_lists_parts_with_refs_and_absolute_links(browser, site):
    browser.open(site.url + "/")
    snap = browser.snapshot(3000).text
    assert 'link "About this site"' in snap and "[ref=e" in snap
    assert f"/url: {site.url}/about.html" in snap
    assert "[cursor=pointer]" not in snap and "- generic [ref=" not in snap


def test_click_link_and_go_back(browser, site):
    browser.open(site.url + "/")
    ref = _ref(browser.snapshot(3000).text, "About this site")
    assert browser.element(ref).href.endswith("/about.html")
    page = browser.click(ref)
    assert page.title == "About the test site"
    assert "7 pages" in browser.read(2000).text
    assert browser.back().title == "NOVA test site"


def test_stale_or_bad_ref_is_reported(browser, site):
    browser.open(site.url + "/")
    with pytest.raises(AutomationError, match="list_page_parts"):
        browser.element("e999")
    with pytest.raises(AutomationError, match="not a page part reference"):
        browser.element("button")


def test_fill_choose_and_submit_form(browser, site):
    browser.open(site.url + "/form.html")
    snap = browser.snapshot(3000).text
    name, email = _ref(snap, 'textbox "Full name"'), _ref(snap, 'textbox "Email"')
    topic, send = _ref(snap, 'combobox "Topic"'), _ref(snap, 'button "Send message"')
    assert browser.element(name).editable and not browser.element(name).is_submit
    assert browser.element(send).is_submit
    assert browser.element(topic).options == ["Sales", "Support", "Other"]
    assert browser.fill(name, "Alice Rahman") == "Alice Rahman"
    assert browser.fill(email, "alice@example.com") == "alice@example.com"
    assert browser.choose(topic, "Support") == "Support"
    page = browser.click(send)
    assert page.title == "Thank you"
    assert site.submissions[-1] == {"name": "Alice Rahman", "email": "alice@example.com",
                                    "topic": "Support", "message": ""}


def test_enter_in_a_form_field_is_seen_as_in_form(browser, site):
    browser.open(site.url + "/form.html")
    ref = _ref(browser.snapshot(3000).text, 'textbox "Full name"')
    browser.fill(ref, "Bob")
    focused = browser.focused()
    assert focused is not None and focused.in_form


def test_sensitive_pages_are_flagged(browser, site):
    browser.open(site.url + "/signin.html")
    s = browser.signals()
    assert s.password_field and not s.card_field
    pw = browser.element(_ref(browser.snapshot(3000).text, 'textbox "Password"'))
    assert pw.type == "password" and pw.autocomplete == "current-password"
    browser.open(site.url + "/checkout.html")
    assert browser.signals().card_field
    browser.open(site.url + "/human.html")
    assert browser.signals().captcha
    browser.open(site.url + "/about.html")
    assert browser.signals().notice() == ""


def test_new_tab_is_followed_and_listed(browser, site):
    browser.open(site.url + "/")
    page = browser.click(_ref(browser.snapshot(3000).text, "Open the news"))
    assert page.title == "Test news"
    tabs = browser.tabs()
    assert len(tabs) == 2 and tabs[1].current
    assert browser.switch_tab(0).title == "NOVA test site"


def test_download_only_into_the_chosen_folder(browser, site, tmp_path):
    browser.open(site.url + "/")
    ref = _ref(browser.snapshot(3000).text, "Download the report")
    assert browser.element(ref).download
    browser.click(ref)  # no folder set: cancelled
    folder = tmp_path / "approved"
    folder.mkdir()
    browser.set_download_dir(folder)
    browser.click(ref)
    browser._current().wait_for_timeout(1000)
    files = list(folder.iterdir())
    assert [f.name for f in files] == ["report.txt"]
    assert "All good." in files[0].read_text()


def test_keys_outside_the_list_are_refused(browser, site):
    browser.open(site.url + "/")
    with pytest.raises(AutomationError, match="not allowed"):
        browser.press("Control+W")


def test_search_results_are_read_in_order_without_ads(browser, site):
    browser.open(site.url + "/search.html?q=python")
    results = browser.search_results(10)
    assert [r.title for r in results] == ["Welcome to Python.org", "Python 3 documentation",
                                          "Python (programming language) - Wikipedia"]
    assert results[0].url == "https://www.python.org/"  # DuckDuckGo's redirect unwrapped
    assert results[1].snippet.startswith("Welcome! This is the official documentation")


def test_read_marks_headings_links_and_paragraphs(browser, site):
    browser.open(site.url + "/about.html")
    text = browser.read(3000).text
    assert text.splitlines() == [
        "# About",
        "The NOVA test site was made on 19 December 2026. It has 7 pages and no real accounts.",
        "[link] Home"]
    browser.open(site.url + "/")
    text = browser.read(3000).text
    assert "- About this site" in text and "# NOVA test site" in text
    assert "This site is served on your own PC for NOVA's tests. Nothing here is real." in text


def test_read_keeps_inline_links_in_their_sentence(browser, site):
    browser.open(site.url + "/text.html")
    assert browser.read(3000).text.splitlines() == [
        "## News", "Read our story and stay calm.", "First line", "Second line",
        "- One", "- Two items", "[button] Subscribe"]


def test_a_line_around_one_field_means_that_field(browser, site):
    """On the PC the model used the paragraph around the Topic list instead of the list."""
    browser.open(site.url + "/form.html")
    snap = browser.snapshot(3000).text
    line_ref = None
    for line in snap.splitlines():
        if line.strip().startswith("- paragraph") and "[ref=" in line:
            refs = line.split("[ref=")[1].split("]")[0]
            if browser.element(refs).tag == "select":
                line_ref = refs
    assert line_ref, snap
    assert browser.choose(line_ref, "Support") == "Support"
    name_line = _ref(snap, "paragraph")  # the first paragraph holds the name field
    assert browser.element(name_line).label.startswith("Full name")
    assert browser.fill(name_line, "Test User") == "Test User"


def test_form_fields_and_their_values(browser, site):
    browser.open(site.url + "/form.html")
    snap = browser.snapshot(3000).text
    send = _ref(snap, "Send message")
    fields = browser.form_fields(send)
    assert [f.label for f in fields] == ["Full name", "Email", "Topic", "Message"]
    assert [f.empty for f in fields] == [True, True, False, True]
    browser.fill(_ref(snap, 'textbox "Message"'), "Hello")
    assert browser.form_fields(send)[3].shown() == "Message = 'Hello'"


def test_submit_button_of_a_form(browser, site):
    browser.open(site.url + "/form.html")
    snap = browser.snapshot(3000).text
    assert browser.submit_button(_ref(snap, 'textbox "Message"')) == ("Send message",
                                                                     _ref(snap, "Send message"))


def test_vision_picture_point_and_click_on_icon_buttons(browser, site):
    """Package 3: a picture of the page for the vision model, the part at a point of it
    (an icon inside a button with no name), and a click on exactly that part."""
    from io import BytesIO

    from PIL import Image

    browser.open(site.url + "/icons.html")
    snap = browser.snapshot(3000).text
    assert "- button [ref=" in snap  # the icon buttons have no names in the parts list
    shot = browser.screenshot(1024, 80)
    assert shot.width == 1024 and shot.original_width > 1024
    assert Image.open(BytesIO(shot.jpeg)).size == (shot.width, shot.height)
    box = browser._current().locator("#b4").bounding_box()
    # The vision model points at the picture; the point maps back to page pixels.
    fx = (box["x"] + box["width"] / 2) / shot.original_width
    fy = (box["y"] + box["height"] / 2) / shot.original_height
    x, y = shot.to_screen(fx, fy)
    el = browser.element_at(x, y)  # hits the icon's <path>, climbs to the <button>
    assert el is not None and el.tag == "button" and not el.is_submit and not el.text.strip()
    browser.click_found()
    assert "Settings panel opened" in browser.read(2000).text
    assert browser.element_at(5, 700) is not None  # empty page area: the page body
    browser.open(site.url + "/icons.html")
    with pytest.raises(AutomationError, match="find_by_look again"):
        browser.click_found()  # the mark went with the old page
