# Security

## Principles

- All AI runs locally. The backend only talks to Ollama on 127.0.0.1 and, for web tasks the user asks for, to the requested websites. No telemetry.
- The model cannot run code or shell commands. It can only call registered tools with validated arguments.
- Every proposed action is risk-assessed before it runs: **SAFE** runs, **CONFIRM** waits for the user's approval, **DENY** never runs.

## Controls

| Control | Where |
|---|---|
| Backend bound to 127.0.0.1, random port, 32-byte per-launch token (passed via environment, not command line), constant-time comparison, Host header must be local (anti DNS-rebinding) | `api/app.py`, `main.py`, `desktop/src/main/backend.ts` |
| Renderer sandboxed: `contextIsolation`, no Node, CSP, no new windows, no navigation | `desktop/src/main/index.ts`, `index.html` |
| Approved folders only; paths fully resolved (`..`, symlinks); device paths, network paths, alternate data streams and reserved names rejected; whole drives cannot be approved | `security/paths.py` |
| Overwriting an existing file needs approval | `SaveFile.assess` |
| Typing or shortcuts are blocked while a Save/Open dialog is in front, so file paths can only go through the checked `save_file` tool | `TypeText.assess`, `PressKeys.assess` |
| Only windows NOVA itself opened count as its own (an app that was already open, like the user's Chrome, is never adopted). Typing, editing shortcuts, clicking and tab switching in any other window need approval; typing web addresses into browsers is refused; saving a file the user did not ask for needs approval; apps that reopen old documents get a new blank one first; saving always uses Save As | `TypeText`, `PressKeys`, `windows.py` |
| App allowlist (Notepad, Calculator, Chrome, Edge, File Explorer by default) | `computer/apps.py`, settings |
| Shortcut policy: Windows-key combos, Ctrl+Alt+Del, Task Manager blocked; Alt+F4, Ctrl+W, Delete, Ctrl+P, Ctrl+Enter need approval | `PressKeys` |
| Clicking controls named like Send, Delete, Pay, Buy, Submit, Install, Sign in, Publish, Share needs approval | `ClickControl` |
| Coordinate clicks always need approval | `ClickAt` |
| File tools work only inside approved folders (every path resolved and checked, including the final target). Deleting always needs approval and uses the Recycle Bin; replacing files, moving folders and changing more than 5 items need approval with the full list; approved folders themselves are protected | `tools/files.py` |
| `set_control` follows the same rules as `click_control`: sensitive names and windows NOVA did not open need approval | `SetControl` |
| OCR runs locally through Windows; window images are never stored or sent anywhere | `windows.py` |
| Closing windows needs approval | `CloseWindow` |
| Only http/https URLs; browser uses a separate NOVA profile, never the user's passwords or cookies | `browser/controller.py` |
| Limits: 25 actions, 10 minutes per task, same action blocked on its third repeat, 30 s per action, 3 failures in a row | `config.py` |
| Stop: button, Ctrl+Alt+Esc global hotkey, tray menu; cancels model calls and pending approvals immediately and typing within 20 characters | engine, Electron |
| Web pages (Phase 2): clicking a form's submit button, buttons or links named like submit, send, publish, post, buy, pay, order, checkout, sign in, sign up, register, subscribe, delete, confirm, transfer, donate, upload, share, book; any form button on a page with password, code or card fields; Enter inside a form; and downloads need approval. Downloads go only to the first approved folder, and only for that approved click | `tools/web.py` |
| NOVA never types into password, one-time-code or card fields (by type, autocomplete, name, label or placeholder), never types text that is a valid card number, and never solves CAPTCHAs. Pages with such fields or a human check get a note telling the model to hand that step to the user (`need_user`) | `tools/web.py`, `browser/controller.py` |
| Website sign-ins: the user signs in by hand in NOVA's own browser profile; NOVA never reads saved passwords | `browser/controller.py` |
| Passwords, PINs, codes and card numbers written in an instruction are hidden before it is stored, logged, shown or sent to the model; the same values are hidden in steps, approvals, the audit log and the summary | `security/redact.py`, engine |
| Typing or deleting after Ctrl+A in a window that has text needs approval ("Replace all the text"); a typing mismatch never leads to select-all-and-retype; adding text to existing text puts the old text back if the result is wrong | `TypeText`, `PressKeys`, `windows.py` |
| In NOVA's browser window, keys, typing and coordinate clicks are refused, so web actions always go through the web tools' checks | `TypeText`, `PressKeys`, `ClickAt` |
| File Explorer opens only when the user asks for it; file work goes through the checked file tools | `LaunchApp` |
| Vision (optional, off by default): pictures of a window or page go only to the local Ollama server and are kept with the task's screenshots. `click_found` is checked on the real control at the point (UI Automation or the page), plus the words the user and the vision model used: names or looks like delete, bin, send, pay, buy, sign in, close need approval, as do windows NOVA did not open and points where NOVA can't identify a control; a form's send button, a download or a text field found by look is refused and must go through `click_web` / `fill_web_field` and their checks; a click is refused if another window came to the front since the look | `tools/vision.py`, `ai/vision.py` |
| Audit log of every proposed action, approval, result and setting change | `audit_log` table, `/api/audit` |

## Not yet covered

- Web page checks rely on page structure and English words; a page that hides a payment step behind an unlabelled button would not be flagged before the click (the next page's card fields still are).
- Approval keywords are English only.
- Windows UIPI prevents controlling elevated windows; NOVA does not try to bypass this or request admin rights.
