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

### Gemini API Key (Core + Browser Use)

Store your Gemini API key in the OS credential store via the HUD (**Settings → Keys → Google Gemini**) or, for local development:

```powershell
$env:JARVIS_KEY_GEMINI = "<your-gemini-key>"
```

Dracula selects the model configured in **Settings → Models → Google Gemini** (defaulting to `gemini-2.5-flash`).

### Optional Browser Use (`1.0.12`) Environment (`.venv-browser-use`)

```powershell
uv venv .venv-browser-use --python 3.12
uv pip install --python .venv-browser-use "browser-use==1.0.12"
.venv-browser-use\Scripts\python -m playwright install chromium
```

### Optional Microsoft UFO² Environment (`.venv-ufo2`, Windows Only)

```powershell
uv venv .venv-ufo2 --python 3.11
git clone https://github.com/microsoft/UFO.git external/UFO
uv pip install --python .venv-ufo2 -r external/UFO/requirements.txt
```

### Troubleshooting Specialists

- **`unsupported` / `worker_not_installed`**: Expected when `.venv-browser-use` or `.venv-ufo2` is not created; simple commands continue using `dracula_tools`.
- **`needs_user_input` (CAPTCHA / Login)**: Dracula stops the specialist immediately and hands over so you enter credentials yourself.
- **Permission / Self-target refusal**: Browser Use requires `allowed_domains` from your request; UFO² refuses actions without Windows or targeting Dracula's own UI.

