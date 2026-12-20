"""Run the PC task scenarios with the real local model, on a simulated screen and browser.

Needs Ollama running with the reasoning model (qwen3:4b by default). Nothing on the real
screen or in the real browser is touched; files are made in a temporary folder.

    uv run python -m tests.eval.run_scenarios                 # every scenario once
    uv run python -m tests.eval.run_scenarios --repeat 2 --only 1,7 --out results.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from pathlib import Path

from nova.computer.fake import fake_backend
from nova.services.container import build_services
from tests.eval.scenarios import SCENARIOS, FakeVision, Scenario, prepare

TERMINAL = ("completed", "failed", "needs_user", "cancelled", "timeout", "error")


def _use_fake_trash(folder: Path) -> None:
    """Deleted test files go to a temporary folder, not the user's Recycle Bin."""
    import shutil
    import uuid

    import send2trash

    folder.mkdir(parents=True, exist_ok=True)

    def fake(path):
        shutil.move(str(path), folder / f"{uuid.uuid4().hex[:8]}-{Path(path).name}")

    send2trash.send2trash = fake


async def run_one(scenario: Scenario, model: str | None, base: Path) -> dict:
    root = base / "nova-test"
    root.mkdir(parents=True)
    _use_fake_trash(base / "trash")
    computer, fc = fake_backend()
    browser = prepare(scenario, root, fc)
    svc = build_services(base / "data", computer=computer, browser=browser)
    if model:
        svc.settings.model.reasoning_model = model
    svc.db.add_folder(str(root.resolve()))
    if scenario.vision:
        # The screen is simulated, so the vision model's answers are too; this checks that
        # the reasoning model uses the vision tools well (tests/eval/vision_check.py checks
        # the real vision model on real pictures).
        svc.settings.model.vision_enabled = True
        svc.engine.vision = FakeVision(scenario.vision)
    t0 = time.monotonic()
    rt = svc.engine.start(scenario.instruction.format(root=root, files=root / "files"))

    async def approve_all():  # the screen and browser are simulated, so approve everything
        while rt.status not in TERMINAL:
            for req in svc.approvals.pending():
                svc.approvals.resolve(req.id, True)
            await asyncio.sleep(0.05)

    helper = asyncio.create_task(approve_all())
    try:
        await rt.task
    finally:
        helper.cancel()
    task = svc.db.get_task(rt.id)
    problem = scenario.check(task, fc, browser, root)
    stats = svc.engine.stats
    svc.db.engine.dispose()  # release nova.db so Windows can delete the temporary folder
    return {
        "scenario": scenario.name, "passed": problem == "", "problem": problem,
        "status": task.status, "seconds": round(time.monotonic() - t0, 1),
        "summary": task.summary, "error": task.error, "plan": task.plan,
        "steps": [{"tool": s.tool, "args": s.args, "status": s.status,
                   "result": (s.result or "")[:300], "thought": s.reason} for s in task.steps],
        "model_calls": len(stats),
        "cut_off_replies": sum(1 for s in stats if s.get("output_tokens", 0)
                               >= svc.settings.model.max_reply_tokens),
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", default="", help="scenario numbers, e.g. 1,7")
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", default="scenario-results.json")
    a = ap.parse_args()
    wanted = {x.strip() for x in a.only.split(",") if x.strip()}
    chosen = [s for s in SCENARIOS if not wanted or s.name.split()[0] in wanted]
    results = []
    for round_no in range(1, a.repeat + 1):
        for s in chosen:
            with tempfile.TemporaryDirectory(prefix="nova-eval-",
                                             ignore_cleanup_errors=True) as tmp:
                try:
                    r = await run_one(s, a.model, Path(tmp))
                except Exception as e:  # noqa: BLE001 - report and go on
                    r = {"scenario": s.name, "passed": False, "problem": f"crashed: {e}",
                         "status": "error", "seconds": 0, "steps": []}
            r["round"] = round_no
            results.append(r)
            tools = " > ".join(f"{st['tool']}{'' if st['status'] == 'done' else '(' + st['status'] + ')'}"
                               for st in r["steps"])
            print(f"[{'PASS' if r['passed'] else 'FAIL'}] round {round_no} {s.name}: "
                  f"{r['status']}, {r['seconds']} s, {len(r['steps'])} steps. {r['problem']}\n"
                  f"       {tools}", flush=True)
    Path(a.out).write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed} of {len(results)} runs passed. Details in {a.out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
