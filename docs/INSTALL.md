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
pnpm --dir ui install
pnpm --dir ui run build

# 3. Verify environment health
uv run dracula --doctor

# 4. Launch Dracula (runs multi-process Supervisor by default; use `--direct` for single-process debug)
uv run dracula
```

## Ubuntu Linux (X11 recommended)

> **Wayland caveat:** Ubuntu Wayland blocks global hotkeys, cross-window input injection, and guaranteed always-on-top orb placement. Bind desktop shortcuts to `dracula push-to-talk start`, `dracula push-to-talk stop`, and `dracula kill`, or switch your login session to **Ubuntu on Xorg**. See [docs/LINUX.md](LINUX.md).

```bash
# 1. Inspect missing Linux binaries & GTK/AT-SPI bindings (non-mutating)
bash scripts/linux_setup.sh

# 2. System helpers for GTK3 orb/tray, AT-SPI, volume, media, windows, and screenshots
sudo apt-get update && sudo apt-get install -y \
  python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-gtk-layer-shell-0.1 \
  python3-pyatspi at-spi2-core wmctrl xclip wl-clipboard \
  pulseaudio-utils playerctl brightnessctl grim libportaudio2 ffmpeg

# 3. Core runtime dependencies + HUD build
uv sync --locked
pnpm --dir ui install && pnpm --dir ui run build
uv run dracula --doctor

# 4. Optional: install systemd user unit, XDG autostart, and desktop icons
uv run python scripts/install_linux.py --autostart

# 5. Launch Dracula (supervised by default; use `--direct` for single-process debug)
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

## Optional Specialist Workers & Gemini Configuration

Core Dracula runs cleanly without any optional specialist environments installed. Install them only if you need autonomous multi-page browser research (`Browser Use`) or multi-app Windows UI workflows (`UFO²`):

### Gemini API Key & Environment Configuration (`.env`)

Only **one** API key (`GEMINI_API_KEY`) is required. Get it from [Google AI Studio](https://aistudio.google.com/app/apikey) (**Create API key**), then either paste it into **Settings → Keys → Google Gemini** inside the HUD (saved to the OS keyring) or copy [`.env.example`](../.env.example) to `.env` (already created locally and ignored by Git) and set:

```ini
GEMINI_API_KEY=<your-google-ai-studio-key>
# Optional override only; leave empty for dynamic Gemini model discovery + catalog fallback:
DRACULA_GEMINI_MODEL=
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

### Optional NVIDIA NOCA Specialist (Windows + WSL2 Ubuntu, `DEC-026`)

NOCA is **off by default**, **Windows-only**, and blocked when `privacy_mode = "local"`. It sends screenshots to your cloud model provider and runs PowerShell outside Dracula's tool allowlist, so **Dracula's domain, app, and step limits are not enforced inside NOCA**. Only enable it after completing the external WSL2/Docker/OpenSSH setup yourself:

1. **Windows (Admin PowerShell):** Install WSL2 Ubuntu, Docker Desktop (WSL integration enabled), and OpenSSH Server (`sshd`), restricting firewall rules to WSL2 only:
   ```powershell
   Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -RemoteAddress 172.16.0.0/12
   New-NetFirewallRule -Name NOCA-Controllers -DisplayName "NOCA Controllers" -Direction Inbound -Protocol TCP -LocalPort 8000-8002 -RemoteAddress 172.16.0.0/12 -Action Allow
   ```
2. **Ubuntu WSL2 prerequisites:** Confirm `systemctl --user status`, install `curl tar lsof`, and download the real `cosign` binary:
   ```bash
   curl -fsSLO https://github.com/sigstore/cosign/releases/download/v3.1.3/cosign-linux-amd64
   sudo install -m 0755 cosign-linux-amd64 /usr/local/bin/cosign
   ```
3. **Install NOCA (`v0.0.1`), start gateway & router** (use per-session key entry rather than `~/.bashrc`, and use `https://integrate.api.nvidia.com`):
   ```bash
   export NOCA_TAG=v0.0.1
   curl -fsSL "https://github.com/NVIDIA/NOCA/releases/download/$NOCA_TAG/install.sh" | NOCA_INSTALL_VERSION="$NOCA_TAG" sh
   noca gateway start
   read -rs -p 'NVIDIA API key: ' NVIDIA_API_KEY; export NVIDIA_API_KEY
   noca router provider create --name nvidia-nim --type nvidia --base-url https://integrate.api.nvidia.com --from-existing
   noca router route add --alias noca/planning --provider nvidia-nim --model "nvidia/nemotron-3.5-super-vl-120b-a12b" --timeout 600
   noca router route add --alias noca/general --provider nvidia-nim --model "nvidia/nemotron-3.5-lightning-30b-a3b" --timeout 600
   noca router start
   ```
4. **Register Windows target (`--os windows`), sandbox & smoke test:**
   ```bash
   read -rs -p 'Windows password: ' PW; echo
   printf '%s\n' "$PW" | noca vm add --kind byovm --os windows --name win-desktop --host <wsl-vethernet-ip> --user <windows-user> --password-stdin --service-tag "$NOCA_TAG"
   unset PW
   noca sandbox create --name win-agent --base-tag "$NOCA_TAG"
   noca sandbox link win-agent win-desktop
   noca router probe win-agent
   ```
5. Enable **Settings → Optional Specialists → Enable NOCA specialist** in Dracula. Every NOCA run still requires explicit human approval and supports mid-task feedback cards.

> **No WSL2/Docker installed?** Dracula already uses `NVIDIA_API_KEY` directly from `.env` via `https://integrate.api.nvidia.com/v1` for multi-step desktop chains with zero extra downloads.

