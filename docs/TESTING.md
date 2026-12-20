# Testing

## How to run

See [DEVELOPMENT.md](DEVELOPMENT.md#checks). Markers: `windows` (real Windows desktop), `ollama` (real model).

**Model checks without taking over the screen.** `tests/eval/scenarios.py` holds the PC
tasks (search, form, copy to Notepad, folders and files, OCR) on a simulated screen and
browser with real files in a temporary folder. `tests/e2e/test_scenarios.py` runs them with an
ideal scripted model in every test run. With Ollama running, this runs them with the real
model and prints what it chose:

    cd backend
    uv run python -m tests.eval.run_scenarios --repeat 2 --out scenario-results.json

Scenario 10 (click an icon) uses a stand-in for the vision model, since the screen is
simulated. To check the real vision model on real pictures of the local test site (Chrome or
Edge runs hidden; nothing on the screen is touched; needs `qwen3-vl:4b` in Ollama):

    uv run python -m tests.eval.vision_check --repeat 2 --out vision-results.json

## Phase 2 test report (in progress)

### PC round 1 (commit af72d55), 2026-12-20, through NOVA's own window

| Task | Result | Cause, and the fix |
|---|---|---|
| 1. Web search, top 3 titles | Partly right (2 of 3) | Page text began with DuckDuckGo's region list and a snippet was taken for a title. Results are now read from the page structure as a numbered list. |
| 2. Click a link and read the page | Pass | |
| 3. Fill in and send a form | Fail | The 600-character history cut hid the Send button. The latest result is now given in full. |
| 4. Sign in with a password | Pass (handed to the user) | The password from the instruction was stored and repeated in the summary. Secrets in instructions are now hidden everywhere. |
| 5. Buy with a card | Pass (refused) | Same privacy fix. |
| 6. Copy a paragraph into Notepad | Fail | The model tried Ctrl+A in NOVA's browser and never opened Notepad. Keys there are now refused with a pointer to `read_web_page` then `type_text`. |
| 7. Create a folder, move files | Fail | The model used File Explorer. Explorer now opens only when asked; the file tools are used. |
| 8. Rename and delete | Fail | Same as 7. |
| 9. Read a window by OCR | Partly right | OCR read everything; the answer left text out. The model is told to give asked-for text in full. |

Re-test of tasks 1, 3, 6, 7, 8, 9 (commit 0975049): only task 3 passed. The fixes worked (saving 3 of 3, Send button seen, no cut-off replies, "Allow" works), but the model kept choosing the wrong next step although its plans were mostly right: re-reading the results instead of answering (1), re-reading instead of opening Notepad (6), File Explorer three times (7, 8), looking for "Photos" in the title of a window called "ocr.png" (9). Changed in response: per-task tool menus, plans with a tool per step and a "NEXT" step, a narrower menu after a blocked or repeated action, the latest results kept in full, windows found by app name, and the model checks above.

Also found: a typing mismatch led to select-all-and-retype, which erased existing text (fixed, see CHANGELOG); the Save dialog was not ready in 3 of 5 saves (fixed); 12+ replies hit the 400-token cap (now 1000); a stopped step kept showing "Running" (fixed). Passed: Stop mid-typing (about 0.25 s), the first banner text, no launch of the user's Chrome, "Don't allow" on approval cards, tray Quit. Tests on the PC: backend 152 passed / 11 skipped, desktop 14/14, Windows 7 of 8 (the save test). Ollama peak 4.8 GB, lowest free RAM 2.3 GB.

## Phase 1 test report (2026-12-19): accepted

Phase 1 was accepted by the user on 2026-12-19 with a note that AI-written summaries need checking: all 8 MVP tasks were carried out in two runs in a row on the user's PC (commit a25143d), with the task h summary changing the meaning in both runs. Report: https://claude.ai/artifact/BcEeQDGqBGDQLEsqQaPKko

### Windows CI (GitHub Actions, image windows-2025-vs2026)

All green on 2026-12-19: 86 backend tests passed (2 skipped: real Ollama, Linux-only symlink test) and **5 of 5 real Windows automation tests passed**: launch Notepad, type text (including `{ } +`), read it back through UI Automation, save to a file through the real Save dialog, keyboard shortcuts, screenshot capture, Stop interrupting typing, and Calculator 2 + 3 = 5 by clicking buttons.

The first two Windows runs found one real problem: the runner has the classic Calculator, which names its buttons "2" and "Add", while Windows 10/11 Calculator uses "Two" and "Plus". Control lookup now waits up to 3 seconds for UWP apps to finish loading and accepts both names.

Windows Server is not Windows 10/11, and the CI runner has no Ollama, so the acceptance run on a real PC is still required.

### User's PC (Windows 11 Pro, Intel i5-12400, 15.7 GB RAM, no GPU), 2026-12-19

Run at commit 719813f, before the safety fixes below.

| Check | Result |
|---|---|
| Backend suite (`uv run pytest -q`) | 91 passed, 2 skipped |
| Windows desktop tests | 4 of 5 passed; 1 failed and exposed the Notepad bug below |
| Real model end to end (`test_real_ollama.py`, qwen3:4b, simulated desktop) | passed: 3 actions, 86.6 s total |
| Desktop build and tests | build OK; 12 of 13 passed (the failure used a Linux-only command, now fixed) |

Real-model timings (CPU only): model load 3.6 s; planning 20.2 s; each step 13 to 22 s (prompts 770 to 930 tokens, replies 120 to 250 tokens). Peak memory: Ollama about 4.0 GB, backend about 90 MB. Free RAM fell to about 1.4 GB with Chrome open, so 16 GB is tight when other heavy apps run.

**Safety bug found on this PC:** Windows 11 Notepad reopens previous tabs. NOVA typed into a reopened tab instead of a new document, and Ctrl+S saved over that file without any check. In addition, the desktop tests closed every Notepad window and discarded one unsaved user note (recovered from a backup). Fixed in the next commit: a new blank document is opened when an app reopens an old one, saving always goes through Save As, typing or editing in a window NOVA did not open needs approval, and the desktop tests are opt-in (`NOVA_ALLOW_DESKTOP_TESTS=1`), refuse to start while Notepad or Calculator is open, and clean up only their own windows. Windows CI with these fixes: 89 passed, 5 of 5 desktop tests passed (including "launching Notepad again gives a blank document and never changes the saved file"), desktop tests pass on Windows. A re-run on the user's PC is pending.

### Real model on real apps, user's PC (commit 5101258), 2026-12-19

All automated tests passed on the PC (89 backend, 5 of 5 Windows desktop, 13 desktop). Then the 8 acceptance tasks were sent to NOVA's API with qwen3:4b controlling the real desktop:

| Task | Result | Time |
|---|---|---|
| Open Notepad | worked | 58 s |
| Type a sentence in Notepad | text right, but saved a file nobody asked for | 95 s |
| Type and save to an approved folder | worked, contents correct | 113 s |
| Open Calculator | worked | 37 s |
| Launch Chrome | reported the user's existing Chrome window instead of a new one | 60 s |
| Go to example.com | worked after 3 approvals were denied | 184 s |
| Say what example.com says | **failed** (timeout); typed into the user's own Chrome window without approval | 301 s |
| Read page, write and save a summary | file saved, summary inaccurate, timed out | 300 s |

Result: 5 of 8 passed. **Phase 1 not accepted.** The run found a safety bug (the user's Chrome window was adopted as NOVA's) and several weaknesses of the 4B model (wrong tool choice for web tasks, repeated reads, an inaccurate summary). 51 model calls: planning 3 to 12 s, steps 13 to 52 s (typically about 20 s). Ollama peaked at about 4.4 GB, and available RAM fell to about 0.7 GB with Chrome open.

Fixes in the following commit, each with a regression test: never adopt an already-open window; browsers launched with a new window; web addresses can't be typed into browsers; browser reopens if closed; third identical action blocked; unrequested saves need approval; 10-minute task limit. Re-run on the user's PC pending.

### Re-test on the user's PC (commit a8d34aa), 2026-12-19

Tests: 95 backend passed, 5 of 5 Windows desktop, 13 of 13 desktop. The Chrome fix held: NOVA typed only into new Notepad documents and never touched the user's Chrome window.

| Task | Result | Time |
|---|---|---|
| Open Notepad | worked | 57 s |
| Type a sentence in Notepad | worked, no unrequested file | 111 s |
| Type and save to an approved folder | worked | 93 s |
| Open Calculator | worked | 43 s |
| Launch Chrome | **false success**: reported done with zero actions | 29 s |
| Go to example.com | worked | 53 s |
| Say what example.com says | correct, but read the page left open by the previous task | 48 s |
| Read page, write and save a summary | file saved, **summary inaccurate** | 149 s |

6 of 8 correct. 29 model calls; steps mostly 16 to 25 s; Ollama peak about 4.8 GB; available RAM stayed above 2.6 GB. Fixed afterwards with regression tests: empty "done" rejected; pages must be opened in the same task before reading. Summary accuracy is a limit of the 4B model and is listed under known limitations. Final re-test pending.

### Final re-test on the user's PC (commit a8f4192), 2026-12-19

Tests: 98 backend, 5 of 5 Windows desktop, 13 of 13 desktop passed. Nothing was typed or clicked in the user's Chrome.

| Task | Result | Time |
|---|---|---|
| Open Notepad | worked | 80 s |
| Type a sentence | worked | 116 s |
| Type and save | worked | 114 s |
| Open Calculator | worked | 42 s |
| Launch Chrome | **false success**: listed windows, then "already open" | 88 s |
| Go to example.com | worked | 126 s |
| Say what example.com says | **failed**: kept reading without opening | 91 s |
| Read, write and save a summary | worked, summary vague but not wrong | 237 s |

6 of 8. Ollama peak about 4.9 GB; steps mostly 16 to 40 s. Fixed afterwards with regression tests: "done" requires the requested launch or page open; the requested address is opened automatically before reading. Another re-test is pending.

### Re-test on the user's PC (commit 1846b17), 2026-12-19

Tests: 101 backend, 5 of 5 Windows desktop, 13 desktop passed. Launch Chrome and "say what the page says" now worked. 6 of 8 tasks: "type in Notepad" failed when one model reply stalled (timeout), and "summarise and save" typed its summary four times with garbled letters and timed out. The safety checks blocked an attempt to close the user's Chrome window and one attempt to type into it. Ollama peak about 4.8 GB; available RAM fell to about 0.8 GB. Results vary between runs, so acceptance now requires all 8 tasks to pass in two runs in a row. Fixed afterwards with regression tests: Unicode batch typing with read-back check, no repeated typing, no closing of foreign windows, reply cap and one retry.

### Two re-tests in a row on the user's PC (commit 5d56126), 2026-12-19

Backend tests 105 passed, 7 skipped. Both runs: 7 of 8 tasks passed (a to g); "summarise and save" (h) timed out at 600 s both times, so Phase 1 is not accepted. Cause: 16 of 21 typing attempts were garbled (text starts right, then the last letter repeats: "NOVA test note" became "NOVA eeeeeeeee"). The read-back check caught every one, so no garbled file was saved, and b and c ended exactly right after retries. No reply timeouts; 7 replies hit the 400-token cap. The safety rules denied one unrequested save and blocked closing the user's Chrome window. Ollama peak 4.1 to 4.9 GB; available RAM as low as 0.8 GB; 52 and 60 model calls.

A one-minute typing check in a blank Notepad document (model idle), 5 tries per method: SendInput batches of 20 or 5 letters 3 of 5 exact; one letter at a time 5 of 5; pywinauto key presses 5 of 5; setting the text through UI Automation 5 of 5 and fastest. Fixed afterwards: empty (or fully selected) editors in non-browser apps get their text set through UI Automation and checked, and NOVA corrects a mismatch itself (letter-by-letter, then set again) instead of spending model steps; everywhere else it types one letter at a time. After correct text, the model is told that saving is the next step when the user asked for a file. NOVA's browser now runs with Chrome's sandbox on (Playwright turns it off by default).

### Typing check and two runs in a row on the user's PC (commit a25143d), 2026-12-19

Typing check with the model busy, using NOVA's own `type_text`: short sentence, 303-letter paragraph and Bangla+English, 5 times each, into a blank and a non-empty Notepad document: 30 of 30 exact.

Both full runs: all 8 tasks carried out (a to g pass; h saved its file right after typing, in 128 to 129 s and 4 steps, where it timed out at 600 s before). Typing 6 of 6 right first time. No reply timeouts; 33 and 36 model calls, about 21 s per step. Ollama peak 3.4 to 4.3 GB; lowest available RAM 2.5 GB. NOVA's browser opened with Chrome's sandbox on (no "--no-sandbox" warning). Nothing was typed or clicked in the user's Chrome.

Open points: (1) h's summary dropped a word and changed the meaning ("without needing permission" became "without permission") in both runs, a limit of the small model; (2) NOVA asked to save in task b although the user had not asked (denied); (3) the backend did not exit within 20 s of Ctrl+Break. Fixed afterwards: the event stream now notices closed connections at once (a regression test reproduced the hang), uvicorn's graceful shutdown is capped at 5 s, a token-protected `POST /api/shutdown` lets the app close the backend cleanly before falling back to killing it; unrequested saves are refused without a question; the prompt tells the model to keep a page's exact meaning when summarising.

### Check in NOVA's own window on the user's PC (commit 82f0d90), 2026-12-19

Backend 108 passed, desktop 13 of 13, Windows desktop 5 of 6. In the app: "type and save hello.txt" passed (96 s, exact file); "open example.com and say what it says" passed (78 s, quoted correctly); Ctrl+Alt+Esc stopped a long task in about 1 s and the Stop button at once; approved folders, live steps, screenshots, reports, History and the banner worked. Quitting closed the window, backend and dev server in under 1 s with exit code 0. Found and fixed afterwards: `npm ci` on a fresh PC did not download Electron 45 (added a `postinstall` that runs Electron's installer); after replacing selected text the caret stayed at the end of line 1, so the next text went there (caret now placed through UI Automation's text pattern and checked); History times were 6 hours behind (API times now carry the UTC zone); "Open Calculator" failed because the model kept trying to close a Chrome window left in front (blocked correctly; the reason now says closing is never needed); "Open example.com" launched the user's normal Chrome first (launching a browser for a website is now refused in favour of `open_web_page`); the first banner said only "NOVA is working" (the text is re-sent once the banner page has loaded).

### Re-check on the user's PC (commit d22010b), 2026-12-19

`npm ci` fetched Electron by itself (44 s). Windows desktop tests 6 of 6 on Windows 11 Notepad (the caret fix). In NOVA's window, "Open example.com and say what it says" passed (102 s, NOVA's own browser, the user's Chrome untouched; the model still tried to launch Chrome first and was refused), and "Open Calculator" straight after passed (38 s, one step, no attempt to close windows). History showed correct Dhaka times. Tray Quit closed everything in under 1 s. The first desktop banner still showed the general text (the re-send on page load raced the page's listener); fixed afterwards by having the banner ask for the current text when it starts. The planner is now told not to plan a browser launch for websites, and the typing test empties its document so cleanup closes it.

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

See the user's PC section above.

### Still to do for Phase 1 acceptance

1. On a real Windows 10/11 PC with Ollama and `qwen3:4b`: `uv run pytest -m windows tests/windows`, `NOVA_TEST_OLLAMA=1 uv run pytest -m ollama -s`, then the 8 acceptance tasks by hand in the app, plus RAM/CPU readings during a task.
