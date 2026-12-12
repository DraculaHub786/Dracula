# Installing & Uninstalling Dracula

Target: first working voice or text command within 10 minutes on Windows 11 or Ubuntu 22.04/24.04 (X11).

## Prerequisites

- Python `3.12` and [`uv`](https://docs.astral.sh/uv/)
- Node.js `20+` (for HUD assets if running from source)
- Optional local runtime: Ollama or LM Studio for Local-Only privacy mode, or a Gemini/OpenAI/Groq API key stored in the OS keyring

## Windows 11 (from source or release bundle)

```powershell
# 1. Install dependencies (core; add --extra wake or --extra ocr only if needed)
uv sync --locked

# 2. Build the HUD frontend
npm --prefix ui install
npm --prefix ui run build

# 3. Verify environment health
uv run jarvis --doctor

# 4. Launch Dracula
uv run jarvis
```

## Ubuntu Linux (X11 recommended)

> **Wayland caveat:** Ubuntu Wayland blocks global hotkeys, cross-window input injection, and guaranteed always-on-top orb placement. Bind desktop shortcuts to `jarvis push-to-talk start`, `jarvis push-to-talk stop`, and `jarvis kill`, or switch your login session to **Ubuntu on Xorg**.

```bash
# 1. Core runtime dependencies (without openwakeword tflite-runtime wheel blocker)
uv pip install -e .

# 2. System helpers for volume, media, windows, OCR, and screenshots
sudo apt update && sudo apt install -y wmctrl xdotool playerctl grim wl-clipboard libnotify-bin

# 3. Build HUD and check health
npm --prefix ui install && npm --prefix ui run build
uv run jarvis --doctor

# 4. Launch Dracula
uv run jarvis
```

## Packaging & Signing (Maintainers)

- **Windows:** `packaging/build_windows.ps1` uses `packaging/windows.spec` and signs `dist/dracula/dracula.exe` with `signtool` when `DRACULA_CERT_THUMBPRINT` is set.
- **Linux:** `packaging/build_linux.sh` uses `packaging/linux.spec` and creates a detached GPG signature when `DRACULA_GPG_KEY` is set.

## Clean Uninstall

Preview everything that will be removed:

```bash
uv run python scripts/uninstall.py --dry-run
```

Remove user data, autostart entries, and Chrome Native Messaging host registration (add `--purge-keys` to also delete OS keyring credentials):

```bash
uv run python scripts/uninstall.py
```

## Optional Specialist Workers & Gemini Configuration

Core Dracula runs cleanly without any optional specialist environments installed. Install them only if you need autonomous multi-page browser research (`Browser Use`) or multi-app Windows UI workflows (`UFO²`):

### Gemini API Key & Environment Configuration (`.env`)

Only **one** API key (`GEMINI_API_KEY`) is required. Get it from [Google AI Studio](https://aistudio.google.com/app/apikey) (**Create API key**), then either paste it into **Settings → Keys → Google Gemini** inside the HUD (saved to the OS keyring) or copy [`.env.example`](../.env.example) to `.env` (already created locally and ignored by Git) and set:

```ini
GEMINI_API_KEY=<your-google-ai-studio-key>
DRACULA_GEMINI_MODEL=gemini-2.5-flash
```

No other API keys are required (`faster-whisper`, Windows voices / `edge-tts`, and all local desktop/browser tools run without extra keys). All other `.env` settings have working defaults and are documented with where to obtain/configure them inside [`.env.example`](../.env.example).

All core dependencies are pinned in `pyproject.toml` and mirrored in `requirements.txt` (`requirements-browser-use.txt` and `requirements-ufo2.txt` pin the isolated specialist environments).

### Unpack & Build Optional Local Specialists (From Bundled ZIPs — No GitHub Clone)

The repository bundles `browser-use-main.zip`, `UFO-main.zip`, `ULTRON-main.zip`, and `01-main.zip`:

```powershell
# 1. Unpack all local ZIPs into external/ (gitignored)
uv run python scripts/setup_local_specialists.py --extract-only

# 2. Install isolated specialist venvs from local external/browser-use and external/UFO
uv run python scripts/setup_local_specialists.py --browser-use
uv run python scripts/setup_local_specialists.py --ufo2        # Windows only (Python 3.11)
```

> **Note:** `ULTRON-main` is used as a design reference only (`tools/registry.py`, `policy.py`), and `01-main` is unpacked for offline inspection only (`DEC-012`: rejected due to AGPL-3.0 licence and Python `<3.12`).

### Troubleshooting Specialists

- **`unsupported` / `worker_not_installed`**: Expected when `.venv-browser-use` or `.venv-ufo2` is not created; simple commands continue using `dracula_tools`.
- **`needs_user_input` (CAPTCHA / Login)**: Dracula stops the specialist immediately and hands over so you enter credentials yourself.
- **Permission / Self-target refusal**: Browser Use requires `allowed_domains` from your request; UFO² refuses actions without Windows or targeting Dracula's own UI.

