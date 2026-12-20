"""Check the real vision model on real pictures of the local test site.

Needs Ollama with the vision model (qwen3-vl:4b by default) and Chrome or Edge. The browser
runs hidden (headless) and nothing on the real screen is touched. For each target the
vision model is asked where it is, and the answer counts as right when the point falls
inside that part of the page.

    uv run python -m tests.eval.vision_check                  # every target once
    uv run python -m tests.eval.vision_check --repeat 2 --out vision.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path

from nova.ai.manager import ModelManager
from nova.ai.ollama import OllamaProvider
from nova.ai.vision import VisionService, free_ram_gb
from nova.browser.controller import PlaywrightBrowser
from nova.computer.runner import ThreadRunner
from nova.config import ModelSettings
from tests.web_support.server import TestSite

# (page, what the user would call it, CSS selector of the right part)
TARGETS = [
    ("/icons.html", "the gear icon in the toolbar", "#b4"),
    ("/icons.html", "the bell icon", "#b1"),
    ("/icons.html", "the star icon at the top right", "#b2"),
    ("/icons.html", "the red bin icon", "#b3"),
    ("/form.html", "the Send message button", "button"),
    ("/", "the link to the contact form", "a[href='/form.html']"),
]
QUESTIONS = [("/icons.html", "How many buttons are in the dark bar at the top?", "4")]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="vision model (default from settings)")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    settings = ModelSettings(vision_enabled=True)
    if args.model:
        settings.vision_model = args.model
    provider = OllamaProvider(settings.ollama_url, settings.request_timeout_s)
    status = await provider.status()
    if not status.running:
        raise SystemExit(f"Ollama is not running: {status.error}")
    vision = VisionService(provider, ModelManager(provider, settings), settings)
    if not await vision.installed():
        raise SystemExit(f"The vision model {settings.vision_model} is not downloaded.")
    print(f"Ollama {status.version}, vision model {settings.vision_model}, "
          f"free RAM {free_ram_gb():.1f} GB")

    results: list[dict] = []
    lowest_ram = free_ram_gb()
    with TestSite() as site, tempfile.TemporaryDirectory() as tmp:
        browser = PlaywrightBrowser(Path(tmp) / "profile", headless=True)
        runner = ThreadRunner("vision-check-browser")  # Playwright's sync API off the loop

        async def web(fn, *a):
            return await runner.run(fn, *a, timeout_s=60)

        def box_of(selector):
            return browser._current().locator(selector).first.bounding_box()

        try:
            for _ in range(args.repeat):
                for page, description, selector in TARGETS:
                    await web(browser.open, site.url + page)
                    shot = await web(browser.screenshot, settings.vision_max_width, 85)
                    box = await web(box_of, selector)
                    title = (await web(browser.read, 1)).title
                    t0 = time.monotonic()
                    point = await vision.locate(shot.jpeg, description,
                                                f"a web page titled '{title}'")
                    seconds = time.monotonic() - t0
                    lowest_ram = min(lowest_ram, free_ram_gb())
                    hit = False
                    xy = None
                    if point is not None:
                        xy = shot.to_screen(point.x, point.y)
                        hit = (box["x"] <= xy[0] <= box["x"] + box["width"] and
                               box["y"] <= xy[1] <= box["y"] + box["height"])
                    results.append({"target": description, "page": page, "hit": hit,
                                    "point": xy, "label": point.label if point else None,
                                    "box": box, "seconds": round(seconds, 1)})
                    print(f"{'HIT ' if hit else 'MISS'} {description}: {xy} "
                          f"({point.label if point else 'not found'}) {seconds:.0f} s")
                for page, question, expect in QUESTIONS:
                    await web(browser.open, site.url + page)
                    shot = await web(browser.screenshot, settings.vision_max_width, 85)
                    t0 = time.monotonic()
                    answer = await vision.ask(shot.jpeg, question, "a web page")
                    seconds = time.monotonic() - t0
                    ok = expect in answer or {"4": "four"}.get(expect, "?") in answer.lower()
                    results.append({"question": question, "answer": answer, "hit": ok,
                                    "seconds": round(seconds, 1)})
                    print(f"{'HIT ' if ok else 'MISS'} {question} -> {answer} {seconds:.0f} s")
        finally:
            await web(browser.close)
            runner.shutdown()

    hits = sum(1 for r in results if r["hit"])
    summary = {"model": settings.vision_model, "ollama": status.version, "hits": hits,
               "total": len(results), "lowest_free_ram_gb": round(lowest_ram, 1),
               "calls": vision.calls, "results": results}
    print(f"{hits}/{len(results)} right; lowest free RAM {lowest_ram:.1f} GB")
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
