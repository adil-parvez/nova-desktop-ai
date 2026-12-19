"""The real backend process must exit promptly, even with the live event stream open.

Found on the user's PC: after Ctrl+Break the backend was still running 20 s later,
because the /api/events handler only noticed a closed connection on the next event.
"""

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
from websockets.sync.client import connect


def _start(tmp_path):
    env = {**os.environ, "NOVA_TOKEN": "t0ken"}
    p = subprocess.Popen([sys.executable, "-m", "nova.main", "--fake-computer", "--data-dir",
                          str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env=env, text=True)
    deadline = time.time() + 30
    while time.time() < deadline:
        line = p.stdout.readline()
        if line.startswith("NOVA_READY port="):
            return p, int(line.split("=")[1])
        if p.poll() is not None:
            break
    p.kill()
    pytest.fail("backend did not start")


def _events_url(port):
    return f"ws://127.0.0.1:{port}/api/events?token=t0ken"


def test_shutdown_endpoint_exits_with_events_open(tmp_path):
    p, port = _start(tmp_path)
    try:
        with connect(_events_url(port)) as ws:
            assert json.loads(ws.recv())["type"] == "hello"
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/shutdown", method="POST",
                                         headers={"X-Nova-Token": "t0ken"})
            assert json.loads(urllib.request.urlopen(req, timeout=10).read())["ok"] is True
            assert p.wait(timeout=10) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_shutdown_needs_token(tmp_path):
    p, port = _start(tmp_path)
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/shutdown", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=10)
        assert e.value.code == 401
        assert p.poll() is None
    finally:
        p.kill()
        p.wait(timeout=10)


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT to a child is POSIX-only here")
def test_interrupt_exits_with_events_open(tmp_path):
    p, port = _start(tmp_path)
    try:
        with connect(_events_url(port)) as ws:
            assert json.loads(ws.recv())["type"] == "hello"
            p.send_signal(signal.SIGINT)
            p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    finally:
        if p.poll() is None:
            p.kill()
            pytest.fail("backend still running 10 s after Ctrl+C")
