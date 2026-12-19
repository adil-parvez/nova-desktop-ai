# Changelog

## 0.1.0 (unreleased): Phase 1 MVP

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
- `javascript:` URLs were treated as web addresses (found by unit test).
- Live updates never reached the UI because the backend lacked a WebSocket library (found by full-app smoke test).
- Backend child process stayed running after the app closed on Linux/macOS (found by smoke test; now the whole process group is stopped).
