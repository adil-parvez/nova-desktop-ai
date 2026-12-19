# Security

## Principles

- All AI runs locally. The backend only talks to Ollama on 127.0.0.1 and, for web tasks the user asks for, to the requested websites. No telemetry.
- The model cannot run code or shell commands. It can only call registered tools with validated arguments.
- Every proposed action is risk-assessed before it runs: **SAFE** runs, **CONFIRM** waits for the user's approval, **DENY** never runs.

## Controls in Phase 1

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
| Closing windows needs approval | `CloseWindow` |
| Only http/https URLs; browser uses a separate NOVA profile, never the user's passwords or cookies | `browser/controller.py` |
| Limits: 25 actions, 10 minutes per task, same action blocked on its third repeat, 30 s per action, 3 failures in a row | `config.py` |
| Stop: button, Ctrl+Alt+Esc global hotkey, tray menu; cancels model calls and pending approvals immediately and typing within 20 characters | engine, Electron |
| Audit log of every proposed action, approval, result and setting change | `audit_log` table, `/api/audit` |

## Not yet covered

- Detection of sensitive content on web pages (payments, sign-in forms) beyond button names: Phase 2 with browser form tools.
- Approval keywords are English only.
- Windows UIPI prevents controlling elevated windows; NOVA does not try to bypass this or request admin rights.
