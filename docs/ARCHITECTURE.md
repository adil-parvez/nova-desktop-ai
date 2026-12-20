# Architecture

## Processes

1. **Electron main** (`desktop/src/main`): windows, tray, global Stop hotkey, control banner, and the backend's lifecycle. Starts the backend with a random 32-byte token in its environment, waits for `NOVA_READY port=N`, restarts it once on a crash, and on quit asks it to exit through `POST /api/shutdown`, killing its process tree only if it has not exited within 6 s.
2. **Renderer** (`desktop/src/renderer`): React UI, sandboxed (`contextIsolation`, no Node, strict CSP). Talks to the backend over HTTP + WebSocket on 127.0.0.1 with the token, which it gets from the preload bridge.
3. **Backend** (`backend/nova`): FastAPI + Uvicorn on 127.0.0.1, random port.
4. **Ollama**: local model server on 127.0.0.1:11434.

## Backend modules

| Module | Responsibility |
|---|---|
| `ai/base.py` | `ReasoningProvider` and `VisionProvider` interfaces (kept separate so text models never get images) |
| `ai/ollama.py` | Ollama REST client: `/api/version`, `/api/tags`, `/api/ps`, `/api/pull`, `/api/delete`, `/api/chat` with JSON-schema `format` |
| `ai/manager.py` | Readiness, missing-model detection, unloads other models before a task |
| `ai/vision.py` | Optional vision model (Phase 2): checks it is on, downloaded and that 4 GB of memory is free, unloads the reasoning model first, asks for a point (Qwen3-VL's 0-1000 scale) or an answer, and unloads itself right after (`keep_alive` 0) |
| `agent/engine.py` | The agent loop |
| `agent/prompts.py` | Planner and actor prompts, kept short for a 4B model |
| `agent/focus.py` | Tool groups per task (files, web, desktop) and the plan tracker that tells the model which planned step is next |
| `security/redact.py` | Hides passwords, codes and card numbers from instructions and everything stored or shown |
| `tools/base.py` | Tool, risk levels, registry, JSON schema for one action |
| `tools/builtin.py` | The 16 core tools (apps, keyboard, mouse, windows, files, open/read page) |
| `tools/files.py` | Phase 2 file tools inside approved folders: list, create folder, copy, move, rename, delete to Recycle Bin |
| `tools/vision.py` | Phase 2 vision tools, offered only when vision is on: `find_by_look` (vision point, then what UI Automation or the page says is there), `click_found`, `look_at_screen` |
| `tools/web.py` | Phase 2 web tools: `list_page_parts`, `click_web`, `fill_web_field`, `choose_web_option`, `press_web_key`, `scroll_web`, `go_back`, `list_tabs`, `switch_tab`, `search_web` |
| `computer/base.py` | Automation interfaces |
| `computer/windows.py` | Windows implementation: UI Automation (controls with toggle, expand, selection and value states), SendInput/UIA text entry, mss screenshots, Windows.Media.Ocr for windows without accessible text |
| `computer/fake.py` | Simulated computer for tests |
| `computer/runner.py` | One dedicated thread per automation stack (UIA/COM and Playwright are thread-bound) with timeouts |
| `browser/controller.py` | Playwright persistent context on installed Chrome/Edge, separate profile, Chrome sandbox on. Pages are shown to the model as an accessibility snapshot in Playwright's "ai" mode (parts with refs such as `e7`, unnamed wrappers dropped, links made absolute) and acted on with `get_by_ref`. Before each action the tools read the part's details (type, label, autocomplete, form, submit, download) and the page's signals (password, one-time code, card fields, CAPTCHA). New tabs become the current page; downloads are cancelled unless a tool set an approved folder for that click |
| `security/paths.py` | Approved-folder guard |
| `security/approvals.py` | Approval broker |
| `services/` | DB, events, hardware info, service container |
| `api/app.py` | HTTP/WebSocket API |

## Agent loop

```
instruction
  -> readiness check (Ollama running? model installed?) -> unload other models
  -> choose tool groups from the instruction (files / web / desktop); only those tools
     are listed to the model and allowed by the JSON schema
  -> PLAN (JSON: goal, steps[{do, tool}], clarification)  -- clarification only => needs_user
  -> repeat up to max_actions:
       observe (front window with app name, open windows, front window text;
                skipped for file-only tasks)
       prompt: plan with [done]/[NOW] marks, "NEXT: do step N (use tool)", recent actions,
               the latest useful results in full (search results, page or window text)
       if the last action was blocked, failed or a pointless repeat: the menu shrinks to
               the current and next planned step's tools (plus launch_app) and finish
       model returns ONE action (JSON schema: thought, action{tool,args}, expect)
       validate (registry + Pydantic)                -- invalid => feedback + retry (max 3)
       assess risk: SAFE | CONFIRM | DENY            -- DENY => blocked, told to model
       CONFIRM => approval card, wait                -- denied => told to model
       execute on automation thread (timeout)
       tool checks its own effect (verified true/false); a success marks its plan step done
       screenshot, store step, publish events
       3 failures in a row => stop
       finish tool => report
```

The model never runs code. It can only pick one of the registered tools, and every argument is validated. The model is told the real result of each action (including "NOT verified"), so it never has to assume success.

## Model configuration

Default `qwen3:4b`, context 8192, temperature 0.2 per step and 0.4 for planning, thinking off, kept loaded 10 minutes after the last task. All configurable in Settings or `/api/settings`.

Optional vision model `qwen3-vl:4b` (off by default, `model.vision_enabled`): context 4096, temperature 0, pictures at most 1024 pixels wide (a window's area on the desktop, the visible page in NOVA's browser). A vision step goes: unload the reasoning model, check free memory (4 GB by default), one request with the picture, unload the vision model; the next reasoning step loads Qwen3 4B again. The vision answer is a point; NOVA then asks UI Automation (`element_at`, which climbs from an icon to the button around it) or the page (`elementFromPoint`, marked so the click finds exactly that part) what is really there, and the click's safety check uses that.

## Known design limits (Phase 1)

- Only one task at a time.
- Automation calls cannot be force-killed mid-call; timeouts free the agent, and typing checks Stop before every letter (text set directly through UI Automation is instant).
- Save-dialog detection relies on English dialog titles ("Save As").
- No vision model yet; understanding comes from UI Automation text.
