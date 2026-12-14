# Linux Support & Parity Guide (Phase C6)

Dracula targets **Ubuntu 24.04 LTS (X11)** as the primary supported Linux desktop environment and provides an explicitly degraded mode under **GNOME / Wayland**.

## System Prerequisites

Run the non-mutating environment checker first:

```bash
bash scripts/linux_setup.sh
```

Recommended Ubuntu 24.04 apt dependencies:

```bash
sudo apt-get update && sudo apt-get install -y \
  python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-gtk-layer-shell-0.1 \
  python3-pyatspi at-spi2-core wmctrl xclip wl-clipboard \
  pulseaudio-utils playerctl brightnessctl grim libportaudio2 ffmpeg
```

## HUD, Orb & Systemd User Service

- **HUD & default Supervisor (`C6.2` / `R1.1`):** `dracula` launches under the multi-process `Supervisor` by default (`--direct` runs single-process for debugging). When native `pywebview` GTK/Qt WebKit bindings are unavailable, `dracula` falls back to launching the authenticated HUD URL (`http://127.0.0.1:47821/#t=...`) in your default browser while the standalone `dracula orb` child process renders the status orb. Run `dracula --no-window` cleanly on servers/tilers.
- **Systemd user unit (`C6.3`):** Generate `~/.config/systemd/user/dracula.service` (`Restart=on-failure`, `WatchdogSec=30`) and hicolor icons via:

```bash
uv run python scripts/install_linux.py --autostart
systemctl --user daemon-reload && systemctl --user enable --now dracula.service
```

## X11 vs Wayland Behaviour (`C6.4`)

| Feature | Ubuntu X11 | GNOME / Wayland |
|---|---|---|
| Core gateway, tools, browser, LLM/Voice | Full | Full |
| Global hotkeys (`Ctrl+Alt+J` / `Escape`) | Full (`python-xlib`) | **Disabled** (compositor blocks global grabs). Bind compositor shortcuts to `dracula push-to-talk start`, `dracula push-to-talk stop`, and `dracula kill`. |
| Desktop UI control (`ui_*`) | Full (`pyatspi` / AT-SPI2) | **Degraded** (window enumeration / synthetic input blocked by compositor security). |
| Always-on-top Orb | Full (GTK3 RGBA visual / click-through input region) | Uses `gtk-layer-shell` when installed (`gir1.2-gtk-layer-shell-0.1`); otherwise tray indicator (`pystray` white-mono icon) + notification actions. |

`uv run dracula --doctor` checks the live session and prints warnings explaining every degraded capability honestly.

## Packaging Choice (`DEC-020`)

Linux binary packaging uses **AppImage** (built from `packaging/linux.spec` PyInstaller output + `packaging/dracula.desktop` + `packaging/io.dracula.assistant.metainfo.xml` + `packaging/icons/`) rather than Flatpak, keeping unrestricted access to host AT-SPI2, `wpctl`/`pactl`, `wmctrl`, and user files without sandbox portal prompts.
