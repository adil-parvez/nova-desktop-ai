"""Real Windows automation tests. Run on Windows 10/11 with a desktop session:

    uv run pytest -m windows tests/windows

They open and close real apps, so do not touch the mouse or keyboard while they run.
"""

import sys
import threading
import time

import pytest

pytestmark = [pytest.mark.windows,
              pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")]


@pytest.fixture(scope="module")
def wc():
    import pythoncom

    pythoncom.CoInitialize()
    from nova.computer.windows import WindowsComputer

    return WindowsComputer()


def _close_all(wc, needle):
    for w in wc.list_windows():
        if needle.lower() in w.title.lower():
            try:
                wc.close(w.handle)
            except Exception:  # noqa: BLE001
                pass


def test_notepad_type_and_save(wc, tmp_path):
    w = wc.launch("notepad", 20)
    assert "notepad" in w.title.lower()
    assert wc.foreground().handle == w.handle
    wc.type_text("Hello from NOVA. 123 {braces} + plus", threading.Event())
    time.sleep(0.5)
    assert "Hello from NOVA. 123 {braces} + plus" in wc.window_text(w.handle, 5000)
    target = tmp_path / "nova-test.txt"
    saved = wc.save_active_document(str(target), 15)
    assert saved == str(target)
    assert "Hello from NOVA." in target.read_text(encoding="utf-8", errors="ignore")
    _close_all(wc, "nova-test")


def test_calculator_buttons(wc):
    w = wc.launch("calculator", 20)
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
    wc.close(w.handle)


def test_screenshot(wc):
    shot = wc.capture(1280, 70)
    assert shot.width <= 1280 and shot.jpeg[:2] == b"\xff\xd8"


def test_shortcut_and_focus(wc):
    w = wc.launch("notepad", 20)
    wc.type_text("abc", threading.Event())
    wc.press_keys(["ctrl", "a"])
    wc.press_keys(["backspace"])
    time.sleep(0.3)
    assert "abc" not in wc.window_text(w.handle, 5000)
    assert wc.focus("Notepad").handle
    _close_all(wc, "notepad")
    # Notepad may ask to save; dismiss with "Don't save" if it does.
    for d in wc.list_windows():
        if d.title.lower() == "notepad":
            wc.press_keys(["n"])


def test_stop_interrupts_typing(wc):
    w = wc.launch("notepad", 20)
    cancel = threading.Event()
    t = threading.Timer(0.3, cancel.set)
    t.start()
    from nova.computer.base import Cancelled

    with pytest.raises(Cancelled):
        wc.type_text("x" * 2000, cancel)
    assert len(wc.window_text(w.handle, 5000)) < 2000
    _close_all(wc, "notepad")
