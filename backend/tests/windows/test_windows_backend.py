"""Real Windows automation tests. Run on Windows 10/11 with a desktop session:

    uv run pytest -m windows tests/windows

They open and close real apps, so do not touch the mouse or keyboard while they run.

Safety: they only run when NOVA_ALLOW_DESKTOP_TESTS=1 is set, they refuse to start if
Notepad or Calculator is already open (so your own notes are never touched), and
they only clean up windows they opened themselves.
"""

import os
import sys
import threading
import time

import pytest

pytestmark = [pytest.mark.windows,
              pytest.mark.skipif(sys.platform != "win32", reason="needs Windows"),
              pytest.mark.skipif(os.environ.get("NOVA_ALLOW_DESKTOP_TESTS") != "1",
                                 reason="set NOVA_ALLOW_DESKTOP_TESTS=1 to let tests control the desktop")]


def _app_running(*names: str) -> bool:
    import psutil

    wanted = {n.lower() for n in names}
    return any((p.info.get("name") or "").lower() in wanted for p in psutil.process_iter(["name"]))


@pytest.fixture(scope="module")
def wc():
    if _app_running("notepad.exe", "calculatorapp.exe", "calc.exe", "win32calc.exe"):
        pytest.skip("Notepad or Calculator is already open. Close them first so the tests "
                    "cannot touch your work.")
    import pythoncom

    pythoncom.CoInitialize()
    from nova.computer.windows import WindowsComputer

    comp = WindowsComputer()
    comp._test_opened = set()  # type: ignore[attr-defined]
    yield comp
    _cleanup(comp)


def _launch(wc, app):
    w = wc.launch(app, 20)
    wc._test_opened.add(w.handle)
    return w


def _cleanup(wc):
    """Empty and close only the windows these tests opened."""
    open_now = {w.handle: w for w in wc.list_windows()}
    for h in list(wc._test_opened):
        if h not in open_now:
            continue
        try:
            wc.focus_handle(h)
            from nova.computer.apps import is_blank_document
            # Only empty unsaved test tabs; emptying a saved file would mark it modified
            # and leave a "save changes?" prompt behind.
            if "notepad" in open_now[h].title.lower() and is_blank_document(open_now[h].title):
                wc.press_keys(["ctrl", "a"])
                wc.press_keys(["backspace"])
            wc.close(h)
        except Exception:  # noqa: BLE001
            pass


def test_notepad_type_and_save(wc, tmp_path):
    w = _launch(wc, "notepad")
    assert "notepad" in w.title.lower() and w.nova_opened
    assert wc.foreground().handle == w.handle
    wc.type_text("Hello from NOVA. 123 {braces} + plus, বাংলা ✓", threading.Event())
    time.sleep(0.5)
    assert "Hello from NOVA. 123 {braces} + plus, বাংলা ✓" in wc.window_text(w.handle, 5000)
    target = tmp_path / "nova-test.txt"
    saved = wc.save_active_document(str(target), 15)
    assert saved == str(target)
    assert "Hello from NOVA." in target.read_text(encoding="utf-8", errors="ignore")
    before = target.read_text(encoding="utf-8", errors="ignore")

    # Launching again must give a NEW blank document, never the saved file
    # (Windows 11 Notepad reopens previous tabs).
    w2 = _launch(wc, "notepad")
    from nova.computer.apps import is_blank_document
    assert is_blank_document(w2.title), w2.title
    wc.type_text("second document", threading.Event())
    other = tmp_path / "second.txt"
    wc.save_active_document(str(other), 15)
    assert target.read_text(encoding="utf-8", errors="ignore") == before
    assert "second document" in other.read_text(encoding="utf-8", errors="ignore")


def test_typing_paths_are_exact(wc):
    """Blank document: text set directly. Non-empty: typed letter by letter after the
    caret. Everything selected: replaced. Each must come out exactly (a real PC run
    garbled 16 of 21 batched typing attempts)."""
    w = _launch(wc, "notepad")
    first = "NOVA test note: the quick brown fox, 0123456789."
    wc.type_text(first, threading.Event())
    time.sleep(0.3)
    assert wc._document_text(w.handle).replace("\r", "\n").strip() == first
    wc.type_text(" Second part, বাংলা ✓", threading.Event())
    time.sleep(0.3)
    assert wc._document_text(w.handle).replace("\r", "\n").strip() == first + " Second part, বাংলা ✓"
    wc.press_keys(["ctrl", "a"])
    time.sleep(0.2)
    wc.type_text("Replaced\nsecond line", threading.Event())
    time.sleep(0.3)
    text = wc._document_text(w.handle).replace("\r\n", "\n").replace("\r", "\n").strip()
    assert text == "Replaced\nsecond line", text
    # The caret is after the text, so more typing appends.
    wc.type_text("!", threading.Event())
    time.sleep(0.3)
    assert wc._document_text(w.handle).replace("\r", "\n").strip().endswith("second line!")
    # Empty the document so cleanup can close it without a "save changes?" prompt.
    wc.press_keys(["ctrl", "a"])
    wc.press_keys(["backspace"])


def test_ocr_reads_a_window(wc):
    """Windows' built-in OCR on a real window (used when a window has no readable text)."""
    w = _launch(wc, "notepad")
    wc.type_text("NOVA OCR TEST 42", threading.Event())
    time.sleep(0.5)
    text = wc.ocr_window(w.handle, 5000)
    print("OCR saw:", repr(text))
    assert "NOVA" in text.upper() and "42" in text
    wc.press_keys(["ctrl", "a"])
    wc.press_keys(["backspace"])


def test_control_states_and_expand_menu(wc):
    w = _launch(wc, "notepad")
    els = wc.list_elements(w.handle, 150)
    print("Notepad controls:", [e.describe() for e in els])
    assert all(e.rect is not None for e in els)
    el = wc.set_element_state(w.handle, "Edit", "expand", "MenuItem")
    print("After expand:", el.describe())
    assert el.expanded in (True, None)
    wc.press_keys(["esc"])
    wc.press_keys(["esc"])


def test_calculator_buttons(wc):
    w = _launch(wc, "calculator")
    time.sleep(1.5)
    print("Calculator controls:", [(e.name, e.control_type) for e in wc.list_elements(w.handle, 150)])
    for name in ["Clear", "Two", "Plus", "Three", "Equals"]:
        try:
            wc.click_element(w.handle, name, "Button")
        except Exception:
            if name != "Clear":
                raise
    time.sleep(0.5)
    assert "5" in wc.window_text(w.handle, 5000)
    names = [e.name for e in wc.list_elements(w.handle, 150)]
    assert "Equals" in names


def test_vision_window_picture_and_control_at_a_point(wc):
    """Package 3: a picture of just one window for the vision model, and what UI Automation
    says is at a point of it (only read; nothing is clicked)."""
    w = _launch(wc, "calculator")
    time.sleep(1.5)
    shot = wc.capture_window(w.handle, 1024, 80)
    assert shot.jpeg[:2] == b"\xff\xd8" and shot.width <= 1024
    # "Seven" in the Windows 11 Calculator, "7" in the classic one (CI runner).
    seven = next(e for e in wc.list_elements(w.handle, 150) if e.name in ("Seven", "7"))
    cx, cy = seven.rect.center
    # The point given as a fraction of the picture maps back to the same screen point.
    fx = (cx - shot.left) / shot.original_width
    fy = (cy - shot.top) / shot.original_height
    assert shot.to_screen(fx, fy) == (cx, cy)
    el = wc.element_at(cx, cy)
    print("At Seven's centre:", el.describe() if el else None)
    assert el is not None and el.name == seven.name and el.control_type == "Button"


def test_screenshot(wc):
    shot = wc.capture(1280, 70)
    assert shot.width <= 1280 and shot.jpeg[:2] == b"\xff\xd8"


def test_shortcut_and_focus(wc):
    w = _launch(wc, "notepad")
    wc.type_text("abc", threading.Event())
    wc.press_keys(["ctrl", "a"])
    wc.press_keys(["backspace"])
    time.sleep(0.3)
    assert "abc" not in wc.window_text(w.handle, 5000)
    assert wc.focus("Notepad").handle


def test_stop_interrupts_typing(wc):
    w = _launch(wc, "notepad")
    cancel = threading.Event()
    t = threading.Timer(0.3, cancel.set)
    from nova.computer.base import Cancelled

    # Text added at the end goes in all at once now, so put the caret at the start of a
    # non-empty document: that takes the letter-by-letter path, which Stop must interrupt.
    try:
        wc.type_text("start", threading.Event())
        wc.press_keys(["ctrl", "home"])
        t.start()
        with pytest.raises(Cancelled):
            wc.type_text("x" * 2000, cancel)
        assert wc.window_text(w.handle, 5000).count("x") < 2000
    finally:
        t.cancel()
        # Empty the document so Windows 11 Notepad does not keep it as a remembered tab.
        wc.press_keys(["ctrl", "a"])
        wc.press_keys(["backspace"])
