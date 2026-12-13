#!/usr/bin/env bash
# Non-mutating Ubuntu/Debian prerequisite audit for Dracula (Phase C6.1).
# Checks system binaries, GTK3/AT-SPI Python bindings, and session type without installing silently.
set -u

echo "Dracula Linux Setup Audit"
echo "Session: XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-unset} DISPLAY=${DISPLAY:-unset} WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-unset}"

missing_pkgs=()

check_cmd() {
  local cmd="$1"
  local pkg="$2"
  if command -v "$cmd" >/dev/null 2>&1; then
    printf "[OK]   cmd  %-18s -> %s\n" "$cmd" "$(command -v "$cmd")"
  else
    printf "[MISS] cmd  %-18s (apt: %s)\n" "$cmd" "$pkg"
    missing_pkgs+=("$pkg")
  fi
}

check_py_mod() {
  local mod="$1"
  local pkg="$2"
  local py="${DRACULA_PYTHON:-python3}"
  if "$py" -c "import $mod" >/dev/null 2>&1; then
    printf "[OK]   py   %-18s\n" "$mod"
  else
    printf "[MISS] py   %-18s (apt: %s)\n" "$mod" "$pkg"
    missing_pkgs+=("$pkg")
  fi
}

check_cmd wmctrl wmctrl
check_cmd xclip xclip
check_cmd wl-copy wl-clipboard
check_cmd pactl pulseaudio-utils
check_cmd wpctl wireplumber
check_cmd playerctl playerctl
check_cmd brightnessctl brightnessctl
check_cmd grim grim
check_cmd ffmpeg ffmpeg

check_py_mod gi python3-gi
check_py_mod pyatspi python3-pyatspi

if ldconfig -p 2>/dev/null | grep -q libportaudio; then
  printf "[OK]   lib  libportaudio2\n"
else
  printf "[MISS] lib  libportaudio2      (apt: libportaudio2)\n"
  missing_pkgs+=("libportaudio2")
fi

echo ""
echo "Recommended Ubuntu 24.04 package line:"
echo "  sudo apt-get update && sudo apt-get install -y python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-gtk-layer-shell-0.1 python3-pyatspi at-spi2-core wmctrl xclip wl-clipboard pulseaudio-utils playerctl brightnessctl grim libportaudio2 ffmpeg"

if [ "${#missing_pkgs[@]}" -eq 0 ]; then
  echo "All checked Linux runtime tools/bindings appear present."
  exit 0
fi

# Deduplicate missing suggestions
uniq_missing=$(printf "%s\n" "${missing_pkgs[@]}" | sort -u | tr '\n' ' ')
echo "Missing packages detected: $uniq_missing"
echo "Run: sudo apt-get update && sudo apt-get install -y $uniq_missing"
exit 1
