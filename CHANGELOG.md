# Changelog

## 0.2.0 (in progress): Phase 2, advanced computer use

### Added
- Package 1, acting on web pages: page parts with refs from Playwright's accessibility snapshot ("ai" mode), and tools to click, fill fields, choose options, press keys, scroll, go back, list and switch tabs, and search the web (DuckDuckGo by default, changeable in Settings). After a click NOVA gets the new page's parts at once, saving a model step. New tabs are followed.
- Web safety: approval for submit, send, buy, pay, sign-in and similar buttons, Enter in forms, and downloads (approved folder only). NOVA never types passwords, one-time codes or card details, and hands sign-in, CAPTCHA and payment steps to the user.
- A local test site for browser tests and manual checks; real-Chromium tests run in CI on Linux and against Google Chrome on Windows.
- Package 4, file management in approved folders: `list_folder`, `create_folder`, `copy_files`, `move_files`, `rename_file`, `delete_files`. Deleting always asks and moves items to the Recycle Bin; replacing a file, moving folders and changing more than 5 items at once ask once with the full list; approved folders themselves can't be moved, renamed or deleted.
- Package 2, better screen and window understanding: `read_window` falls back to Windows' built-in offline OCR (Windows.Media.Ocr) when a window has little or no accessible text, and says so; control lists show states (on/off, open/closed, selected, value); new `set_control` tool toggles, expands, collapses or selects a control; controls are scrolled into view before use; `click_control` and `click_at` compare the window before and after and tell the model when nothing changed.
- Package 3, optional local vision (off by default): a vision model (Qwen3-VL 4B through Ollama) that NOVA uses only when the control list or OCR can't help, for example for a button that is only an icon. New tools, offered only when vision is on: `find_by_look` (find something by how it looks; NOVA then checks what UI Automation or the page itself says is at that point), `click_found` (click it, with the usual safety rules applied to the real control there) and `look_at_screen` (ask about what a window or page shows). The main model is unloaded before each vision step and the vision model right after it, so two large models are never in memory at once; a vision step is refused with a clear message when less than 4 GB of memory is free. Settings has a download button and an on/off switch. The picture the vision model saw is kept in the task history with a ring where it pointed. A new test page with icon-only buttons, a vision scenario in the model checks, and `tests/eval/vision_check.py` to check the real vision model on real pictures of the test site (headless, the screen is not touched).

### Fixed after PC test round 1
- **Safety, data loss:** when typed text did not match (Notepad had autocorrected "harbour" to "harbor"), NOVA told the model to select all and type again, which erased the text already there. Now NOVA never suggests that; adding to existing text sets old plus new text in one go and checks it (autocorrect can't touch it), and puts the old text back if anything goes wrong. Typing or deleting after Ctrl+A in a window with text asks first ("Replace all the text in ...").
- **Privacy:** passwords, PINs, codes and card numbers written in an instruction are hidden ("[hidden]", "[card number hidden]") before the instruction is stored, logged, shown or sent to the model, and the same values are hidden in steps, approvals, the audit log and the summary (they had been stored and repeated in the summary).
- The AI now sees the latest result in full (page part lists were cut at 600 characters, which hid the form's Send button).
- A stopped task's running or waiting step is marked stopped instead of showing "Running".
- Saving waits for Notepad's Save dialog to be ready and checks the file name went in (3 of 5 saves had failed on the PC).
- File and folder tasks use the file tools: File Explorer opens only when the user asks for it (the model had got lost clicking in Explorer).
- Keys, typing and coordinate clicks are refused in NOVA's browser window, with a pointer to the web tools and to `read_web_page` then `type_text` for copying text (the model had tried Ctrl+A there).
- Web search results are read from the page structure as a numbered list of titles, links and snippets, skipping ads (plain text started with DuckDuckGo's region list, and a snippet was taken for a title).
- Reply limit raised from 400 to 1000 tokens, with short thought/expect fields (at least 12 replies had been cut off and retried, 20-70 s each). Saved settings with the old 400 are upgraded.
- The model is told to give asked-for text in full and word for word.
- The search engine chosen in Settings now takes effect (the browser section was not applied when saving).

### Changed after the round 1 re-test
- NOVA now guides the small model through its plan: each task gets only the tools it needs (file tasks get only the file tools and no screen view; web-only tasks get no desktop tools), each planned step names its tool, the model is told which step is next, and after a blocked, failed or repeated action it may only use the next planned step's tool or finish. Reading the same thing twice in a row is blocked at once, and the latest search results and page or window text are kept in full for the answer.
- Windows are found by app name as well as title, and the screen view shows app names ("'ocr.png' (Photos)").
- New model checks: the PC tasks as scenarios on a simulated screen and browser, run with a scripted model in every test run and with the real model on demand (`python -m tests.eval.run_scenarios`).
- The Windows Stop-while-typing test was updated for the new typing path and now always empties its Notepad document.
- After the first model check (4 of 12 runs passed): filling a drop-down with one of its options chooses it; plans are repaired before use (one step for repeated folder listings, no unrequested save, apps opened before typing into them); after a block the menu leaves out the tool that was blocked and adds the tools the message names; typing in NOVA's browser while an app still needs opening says which app to open; a blocked repeat of a read counts its plan step as done; when the user asks for text exactly, NOVA adds the text it read if the answer left some out.
- `read_web_page` marks page structure: one line per heading ("# "), paragraph, list item ("- "), standalone link ("[link] ") or button ("[button] "), with inline links kept in their sentence (the model had copied a page's heading and link text along with the paragraph).
- Tests no longer put files in the real Recycle Bin on Windows (12 test files had ended up there).
- After the run in NOVA's own window (3 of 6 passed): a page part that is not a control but holds exactly one (like the line around the Topic list) now means that control; a wrong file path gets "Did you mean ...?" and the nearest folder's contents (the model had dropped "files" from a path); `read_window` uses OCR for pictures and image apps, and when a window's readable text is only its buttons (Photos' button names had been taken for the picture's text). The practice scenarios now include these three situations.
- After the next model check (10 of 12): a block that offers a corrected path ("Did you mean ...?") keeps that tool available; a new folder made above the folder the user named is refused with the right path; refused paths (such as a garbled one with a colon) also get a hint; OCR answers for pictures no longer include the app's button names. The practice folder is no longer called "files", which had made "files\files" paths.
- **Forms:** before sending, NOVA reads the form itself. If a text field is empty, the first send is refused with the empty fields named; a second click asks as before. The approval card lists every field's value (empty ones marked, secret ones hidden), and the step's result says what was really sent, so the summary can't claim a value that wasn't there (the model once sent a form with the message empty and said it was included). Plans for "fill in and send" get any missing fill and send steps.
- **Forms, stricter:** NOVA finds the values the user gave in the request (including the option for a drop-down list) and refuses to send while a field differs, naming the field and the expected value; after two refusals the approval card carries a clear warning instead. A form step stays current until every field is filled. The final answer gets "What the form really sent" added whenever it doesn't match (the model had sent "Sales" and reported "Support").
- **Forms, truthful:** "done" is refused while a requested form hasn't really been sent, and only a click on the form's send button completes the send step (the model had clicked a text box, then reported "successfully submitted"). After each fill NOVA says what is still missing, or that every field is right and which button sends the form. Repeating a blocked action gets the same reason and path hint again instead of "this was just done".
- Wrong folder paths from the plan: `list_folder` on a missing folder lists the one folder that clearly fits and says so, and any corrected path ("Did you mean ...?") is written into the remaining plan steps (the model had followed its plan's wrong path three times).

## 0.1.0 (2026-12-19): Phase 1 MVP, accepted

### Added
- Python backend: FastAPI on 127.0.0.1 with per-launch token, WebSocket live events, SQLite storage (tasks, steps, settings, approved folders, audit log).
- Ollama provider (status, list, pull with progress, delete, unload, JSON-schema constrained chat) and model manager (readiness checks, one large model loaded at a time).
- Agent engine: plan, choose one validated tool call, policy check, approval, execute, observe, verify, repeat; limits for actions, time and failures; Stop at any point.
- 16 MVP tools with risk levels and result checks.
- Security: approved-folder guard, app allowlist, shortcut policy, file-dialog typing block, URL scheme block, approval broker, audit log.
- Windows automation backend (pywinauto UI Automation, SendInput, mss) and a simulated computer for tests.
- Minimal Playwright browser: open a page, read its text, in a separate NOVA browser profile.
- Electron shell: starts and supervises the backend, restarts it once after a crash, kills the whole process tree on exit, global Ctrl+Alt+Esc Stop, tray, always-on-top "NOVA is controlling your computer" banner.
- React UI: dashboard, live task panel with approval cards and screenshots, history, settings (models, approved folders, limits, theme, startup, hardware, local data).

### Fixed during testing
- Fresh setup: `npm install`/`npm ci` now downloads the Electron program (Electron 45 no longer does it by itself, so `npm run dev` failed with "Electron uninstall").
- After text is set directly, the caret is placed at the end through UI Automation and checked (on Windows 11 Notepad the next text had gone to the end of the first line).
- History and task times now include the time zone, so they show local time (they were 6 hours behind in UTC+6).
- Launching a browser for a website is refused; `open_web_page` uses NOVA's own browser (the model had opened the user's normal Chrome first). Refused `close_window` now tells the model closing other windows is never needed (it had tried three times before "Open Calculator").
- The first "NOVA is controlling your computer" banner now shows the actual step: the banner asks for the current text when it starts (a re-send on page load still raced its listener).
- The planner no longer plans a browser launch for a website.
- The backend now exits promptly: the live event stream noticed a closed connection only on the next event, so shutdown could hang (seen on the PC after Ctrl+Break). Graceful shutdown is capped at 5 s, and the desktop app asks the backend to exit through `POST /api/shutdown` before killing it.
- Saving a file the user did not ask for is refused without asking (the model asked in every PC run).
- The model is told to keep a page's exact meaning when summarising (a summary had dropped "needing" from "without needing permission").
- Typing is now exact under load: empty or fully selected editors (e.g. a new Notepad document) get their text set through UI Automation and checked, with NOVA correcting any mismatch itself; elsewhere it types one letter at a time. Batched key events were garbled in 16 of 21 attempts on the PC while the model was running.
- After correct text is typed for a request that asks for a file, the model is told that saving is the next step.
- **Security:** NOVA's Playwright browser now runs with Chrome's sandbox enabled (Playwright disables it by default).
- Typing uses Unicode key events (layout-independent, supports Bangla), and the result is read back: if the window's text does not match, the step fails and saving is not attempted (found on the PC: "domain" typed as "aaaain").
- The same text cannot be typed twice into the same window (the model had typed a summary four times).
- `close_window` is refused for windows NOVA did not open unless the user asked to close something (the model had asked to close the user's Chrome window).
- Model replies are capped at 400 tokens and a stalled reply is retried once; request timeout lowered to 120 s.
- "Done" now also requires the request's main action: if the user asked to open or launch an app, `launch_app` must have succeeded for it; if they named a website, it must have been opened. Only looking (listing windows, reading) no longer counts. Three rejected finishes become "needs your help" (found in the final PC run).
- If the model reads a page before opening it and the request names a web address, NOVA opens that address itself instead of relying on the model to recover.
- A task could be reported "completed" with zero actions (seen on the user's PC: "Launch Chrome" while Chrome was open). "Done" is now rejected until at least one action succeeded; a second empty finish becomes "needs your help".
- `read_web_page` now requires `open_web_page` in the same task, so NOVA never reads a stale page left open by an earlier task.
- **Safety:** "launch Chrome" with the user's Chrome already open returned the user's own window and NOVA treated it as its own, so it typed a web address into it without asking (found on the user's PC). Now only windows NOVA really opened count as NOVA's; browsers are asked for a new window; an already-open window is reported as the user's, and typing, editing keys or clicking in it needs approval. Single-instance apps no longer make NOVA wait 20 s.
- Typing a web address into any browser window is refused; the model is told to use `open_web_page`.
- NOVA's browser window reopens if it was closed.
- The same action with the same arguments is blocked the third time.
- Saving a file the user did not ask for needs approval.
- Default task time limit raised to 10 minutes (steps take about 20 s on CPU); approvals time out after 10 minutes.
- **Safety:** on Windows 11, Notepad reopens old tabs, so NOVA could type into an existing document and Ctrl+S saved over it without asking (found on the user's PC). NOVA now opens a new blank document when an app reopens an old one, always saves with Save As (so folder and overwrite checks apply), and asks before typing or editing in any window it did not open in the current task. Switching tabs with Ctrl+Tab now needs approval.
- **Test safety:** the Windows desktop tests closed every Notepad window and discarded an unsaved user note (recovered from backup). They now run only with NOVA_ALLOW_DESKTOP_TESTS=1, refuse to start while Notepad or Calculator is open, and only clean up windows they opened.
- Process-cleanup test used a Linux-only command; it now works on Windows too.
- Calculator buttons have different names on different Windows versions ("Two" vs "2"); both are accepted.
- `javascript:` URLs were treated as web addresses (found by unit test).
- Live updates never reached the UI because the backend lacked a WebSocket library (found by full-app smoke test).
- Backend child process stayed running after the app closed on Linux/macOS (found by smoke test; now the whole process group is stopped).
