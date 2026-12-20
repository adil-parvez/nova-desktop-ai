# Development

## Setup

```bash
cd backend && uv sync --python 3.12        # Python deps incl. dev tools
cd desktop && npm install                   # Electron, React, Vite, Tailwind
```

On Windows also install Ollama and run `ollama pull qwen3:4b`.

## Run

```bash
cd desktop && npm run dev                   # starts Electron, which starts the backend via `uv run`
NOVA_FAKE_COMPUTER=1 npm run dev            # simulated computer (any OS); still needs Ollama
```

Backend alone: `cd backend && NOVA_TOKEN=dev uv run nova-backend --port 8765 --fake-computer`.

## Checks

```bash
cd backend && uv run ruff check nova tests && uv run pytest -q
cd desktop && npm run typecheck && npm test && npm run build
cd desktop && xvfb-run -a node tests/e2e/smoke.mjs     # Linux; on Windows: node tests/e2e/smoke.mjs
cd backend && uv run pytest -m windows tests/windows    # Windows only
NOVA_TEST_OLLAMA=1 uv run pytest -m ollama -s           # needs Ollama + model
```

Browser tests (`tests/integration/test_browser_real.py`) drive a real Chromium against a local test site (`tests/web_support`). They run when `uv run playwright install chromium` has been done or `NOVA_TEST_CHROMIUM` points at a Chrome binary; CI sets `NOVA_REQUIRE_BROWSER_TESTS=1` so they cannot be skipped silently. To try web tasks by hand, start the test site with `uv run python -m tests.web_support.server` (http://127.0.0.1:8765).

## Adding a tool

1. Subclass `Tool` in `backend/nova/tools/builtin.py` with a Pydantic `Args`, a `summary`, `describe()`, `assess()` (risk) and `run()` that checks its own effect.
2. Register it in `default_registry()`.
3. Add policy tests in `tests/unit/test_tools_policy.py` and an e2e scenario.

## Data folder

`%LOCALAPPDATA%\NOVA` on Windows (`~/.local/share/nova` elsewhere, or `NOVA_DATA_DIR`): `nova.db`, `screenshots/`, `browser-profile/`.
