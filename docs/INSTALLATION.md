# Installation

## Ordinary users

The Windows installer `NOVA-Desktop-AI-Setup.exe` is planned for Phase 5. It will check the PC, ask for consent to install Ollama with its official installer, download the selected model with a progress bar, and create Start menu and desktop shortcuts. Models will not be bundled in the installer.

## Testers (Phase 1)

1. Install [Ollama for Windows](https://ollama.com/download) and run `ollama pull qwen3:4b` (about 2.5 GB).
   Optional: the vision model for buttons that are only icons, `ollama pull qwen3-vl:4b` (about 3.3 GB, needs Ollama 0.12.7 or newer), or download it later in Settings > AI model and switch it on there.
2. Install Python 3.12 via [uv](https://docs.astral.sh/uv/) and Node.js 22.
3. `cd backend && uv sync`, then `cd ../desktop && npm install && npm run dev`.
4. In NOVA, open Settings > Approved folders and add a folder (for example `Documents\NOVA`).

Optional for web tasks: Chrome or Edge must be installed (Edge ships with Windows). Playwright drives the installed browser, so no extra browser download is needed.

## Requirements

Windows 10/11 64-bit, 8 GB RAM minimum (16 GB recommended), 10 GB free disk, no GPU needed.

## Uninstall (Phase 1)

Delete the repository folder and `%LOCALAPPDATA%\NOVA`. Remove models with `ollama rm qwen3:4b` or from Settings.
