"""A tiny local web site for NOVA's browser tests (and the Phase 2 checks on a real PC).

Serves ``pages/`` on 127.0.0.1 and answers form posts to ``/submit`` with a page that
echoes the fields, so tests can see exactly what was submitted. Nothing leaves the PC.

    python -m tests.web_support.server        # prints the address, Ctrl+C to stop
"""

from __future__ import annotations

import html
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

PAGES = Path(__file__).parent / "pages"


class _Handler(SimpleHTTPRequestHandler):
    submissions: list[dict[str, str]]

    def log_message(self, *args):  # keep test output quiet
        pass

    def do_POST(self):  # noqa: N802
        if self.path != "/submit":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        fields = dict(parse_qsl(self.rfile.read(length).decode("utf-8"), keep_blank_values=True))
        self.server.submissions.append(fields)  # type: ignore[attr-defined]
        rows = "".join(f"<li>{html.escape(k)}: {html.escape(v)}</li>" for k, v in fields.items())
        body = (f"<!doctype html><html><head><meta charset='utf-8'><title>Thank you</title></head>"
                f"<body><h1>Thank you</h1><p>We received:</p><ul>{rows}</ul>"
                f"<a href='/'>Home</a></body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestSite:
    __test__ = False  # not a pytest test class

    def __init__(self, port: int = 0):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), partial(_Handler, directory=str(PAGES)))
        self.httpd.submissions = []  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    @property
    def submissions(self) -> list[dict[str, str]]:
        return self.httpd.submissions  # type: ignore[attr-defined]

    def __enter__(self) -> TestSite:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    import time

    with TestSite(8765) as site:
        print(f"NOVA test site at {site.url}  (Ctrl+C to stop)", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
