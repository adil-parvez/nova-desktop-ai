# Testing

## How to run

See [DEVELOPMENT.md](DEVELOPMENT.md#checks). Markers: `windows` (real Windows desktop), `ollama` (real model).

## Phase 1 test report (2026-12-19, in progress)

### Windows CI (GitHub Actions, image windows-2025-vs2026)

All green on 2026-12-19: 86 backend tests passed (2 skipped: real Ollama, Linux-only symlink test) and **5 of 5 real Windows automation tests passed**: launch Notepad, type text (including `{ } +`), read it back through UI Automation, save to a file through the real Save dialog, keyboard shortcuts, screenshot capture, Stop interrupting typing, and Calculator 2 + 3 = 5 by clicking buttons.

The first two Windows runs found one real problem: the runner has the classic Calculator, which names its buttons "2" and "Add", while Windows 10/11 Calculator uses "Two" and "Plus". Control lookup now waits up to 3 seconds for UWP apps to finish loading and accepts both names.

Windows Server is not Windows 10/11, and the CI runner has no Ollama, so the acceptance run on a real PC is still required.

### Linux container results

Environment for these results: Linux cloud container (Ubuntu 24.04, 4 cores, 15 GB RAM, no GPU), Python 3.12, Node 22, Electron 45. **Not Windows, and no Ollama** (its download host was blocked). So every result below uses either the scripted model, the simulated computer, or both. These do not prove real Qwen3 behaviour.

### Automated results

| Suite | Result | What it covers |
|---|---|---|
| Backend unit (`tests/unit`) | 52 passed | Approved-folder guard (escapes, symlinks, Windows name rules), tool registry validation, risk policy of every tool, DB, settings fallback, approvals, thread timeouts, shortcut mapping, Ollama client (mocked HTTP), model manager |
| Backend integration (`tests/integration/test_api.py`) | 10 passed | Token auth, Host check, settings validation, folders, models, full task over HTTP + WebSocket, approvals and Stop via API, screenshot name validation |
| Backend e2e (`tests/e2e`) | 24 passed | MVP tasks and failure cases with scripted model + simulated computer (table below) |
| Windows automation (`tests/windows`) | 5 skipped here, 5 passed on Windows CI | Real Notepad, Calculator, typing, saving, shortcuts, screenshots, Stop |
| Real Ollama (`test_real_ollama.py`) | 1 skipped | Needs Ollama |
| Desktop unit/component (Vitest) | 13 passed | Backend launcher helpers, event store, Dashboard, TaskPanel, approval card |
| Electron to Python (Vitest, real process) | included above | Real backend process start, token auth, clean stop, no leftover processes |
| Full app smoke (`tests/e2e/smoke.mjs`) | passed | Real Electron + real Python backend + real UI: submit, live steps, approval card, report, history, settings |

### MVP acceptance tasks

| Task | Simulated (scripted model + fake computer) | Real Windows + Qwen3 |
|---|---|---|
| Open Notepad | passed | not yet run |
| Type a user-provided sentence | passed | not yet run |
| Save a document in an approved folder | passed (real file written) | not yet run |
| Open Calculator (and compute) | passed | not yet run |
| Launch Chrome | passed | not yet run |
| Navigate to a website | passed (fake browser) | not yet run |
| Read visible webpage content | passed (fake browser) | not yet run |
| Simple multi-step workflow (read page, write note, save) | passed | not yet run |

### Failure cases

| Case | Result (simulated) |
|---|---|
| Ollama unavailable | passed: clear error, no crash |
| Model missing | passed: tells user to download in Settings |
| Invalid tool call / non-JSON reply | passed: feedback to model, recovers |
| Model keeps replying invalid | passed: stops after 3 with a clear error |
| App not responding | passed: stops after 3 failures |
| App fails to launch | passed |
| Permission denied (save outside approved folder) | passed: blocked, no file written |
| Disallowed app (cmd, powershell, regedit) | passed: blocked |
| Network unavailable | covered as Ollama unreachable; web pages offline not yet tested |
| Stop while model is thinking | passed: stopped in under 1 s |
| Stop while waiting for approval | passed |
| Stop during typing | passed: typing interrupted |
| Task timeout / max actions | passed |

### Bugs found and fixed by these tests

1. `javascript:alert(1)` was accepted as a web address (unit test).
2. The UI never received live updates because Uvicorn had no WebSocket library installed (smoke test).
3. Closing the app left the Python backend running on Linux/macOS (smoke test and process-cleanup test).

### Performance

Not measured yet: needs Ollama. `test_real_ollama.py` prints model load time, per-call time and token counts; results will be recorded here.

### Still to do for Phase 1 acceptance

1. On a real Windows 10/11 PC with Ollama and `qwen3:4b`: `uv run pytest -m windows tests/windows`, `NOVA_TEST_OLLAMA=1 uv run pytest -m ollama -s`, then the 8 acceptance tasks by hand in the app, plus RAM/CPU readings during a task.
