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
uv run dracula --doctor

# 4. Launch Dracula
uv run dracula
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
uv run dracula --doctor

# 4. Launch Dracula
uv run dracula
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
