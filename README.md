# NOVA Desktop AI

A fully local, subscription-free Windows desktop AI agent. You type what you want done; NOVA plans it, operates Windows apps step by step, checks every result, asks before anything risky, and reports back. All AI runs on your PC through [Ollama](https://ollama.com). No accounts, no API keys, no cloud AI.

**Status: Phase 1 (MVP) in development.** See [docs/TESTING.md](docs/TESTING.md) for what is verified and where.

## What the MVP can do

- Open Notepad, Calculator, Chrome, Edge and File Explorer
- Type text, press safe shortcuts, click controls by name
- Save the open document into folders you approved
- Open a web page in its own browser window and read the text
- Show every step live, with a screenshot after each action
- Ask for your OK before risky actions; Stop button and **Ctrl+Alt+Esc** emergency stop

## Quick start (development)

Requirements: Windows 10/11, Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22, Ollama.

```powershell
ollama pull qwen3:4b
cd backend; uv sync; cd ..
cd desktop; npm install; npm run dev
```

The ordinary-user installer (`NOVA-Desktop-AI-Setup.exe`) is Phase 5.

## Repository layout

| Folder | What it is |
|---|---|
| `backend/` | Python agent: FastAPI API, agent engine, Ollama provider, tools, Windows automation, security |
| `desktop/` | Electron + React + TypeScript + Tailwind app |
| `docs/` | Architecture, development, installation, testing, security |
| `installer/` | Windows installer (Phase 5) |
| `.github/workflows/` | CI on Linux and Windows |

## Documentation

[Architecture](docs/ARCHITECTURE.md) · [Development](docs/DEVELOPMENT.md) · [Installation](docs/INSTALLATION.md) · [Testing](docs/TESTING.md) · [Security](docs/SECURITY.md) · [Changelog](CHANGELOG.md)
