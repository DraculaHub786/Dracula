"""`dracula --doctor`: check what works on this computer and print a report to paste into a bug report.

Every check is read-only or puts things back as it found them (the clipboard test restores the clipboard,
the key-store test deletes its probe entry). Nothing is sent anywhere.
"""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__, host
from .config import DATA_DIR, DB_PATH, LOG_PATH, UI_DIST, env_var
from .errors import ToolError

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
Result = tuple[str, str]


def _platform() -> Result:
    mac = platform.mac_ver()[0]
    system = f"macOS {mac}" if mac else f"{platform.system()} {platform.release()} ({platform.version()})"
    detail = f"{system}, {platform.machine()}, Python {platform.python_version()}"
    if host.IS_MAC and platform.machine() != "arm64":
        return WARN, detail + " - Intel Macs are not supported yet (no PyTorch wheels)"
    if host.IS_LINUX:
        from .core.orb.linux_overlay import probe_overlay_mode

        sess = host.linux.session_type()
        overlay_mode, _overlay_detail = probe_overlay_mode(session_type=sess)
        if sess == "wayland":
            return WARN, f"{detail}, session=Wayland, orb_overlay={overlay_mode} - {_wayland_summary()}"
        if sess == "x11":
            return OK, f"{detail}, session=X11, orb_overlay={overlay_mode}"
        return WARN, f"{detail}, session={sess}, orb_overlay={overlay_mode} - no graphical display detected"
    if not (host.IS_WINDOWS or host.IS_MAC):
        return WARN, detail + " - unsupported platform"
    return OK, detail


def _wayland_summary() -> str:
    return (
        "Wayland is degraded (no global hotkeys, no input injection, no always-on-top guarantee; "
        "use `dracula push-to-talk start|stop` and `dracula kill`)"
    )


def _tools() -> Result:
    from . import tools

    return OK, (f"{len(tools.default_allowlist())} tools offered to the model, "
                f"{len(tools.REGISTRY)} registered")


def _data_dir() -> Result:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    probe = DATA_DIR / ".doctor"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()
    return OK, str(DATA_DIR)


def _hud() -> Result:
    if (UI_DIST / "index.html").exists():
        return OK, "built"
    return FAIL, "ui/dist is missing - run: npm --prefix ui install && npm --prefix ui run build"


def _webview() -> Result:
    from importlib.metadata import version

    overlay_suffix = ""
    if host.IS_LINUX:
        from .core.orb.linux_overlay import probe_overlay_mode

        overlay_mode, _ = probe_overlay_mode(session_type=host.linux.session_type())
        overlay_suffix = f", orb_overlay={overlay_mode}"

    try:
        import webview  # noqa: F401 - importing it is the check: a broken install raises here
    except Exception as exc:
        if host.IS_LINUX:
            return WARN, (
                f"pywebview unavailable on Linux ({type(exc).__name__}); "
                f"orb uses native GTK3{overlay_suffix}; HUD uses browser/tray or --no-window"
            )
        raise

    detail = f"pywebview {version('pywebview')}{overlay_suffix}"
    if host.IS_MAC:
        import importlib

        # The check is that the macOS bindings import cleanly without IDE missing-import noise on Windows/Linux.
        importlib.import_module("AppKit")
        importlib.import_module("WebKit")

        detail += ", WKWebView available"
    return OK, detail


def _keystore() -> Result:
    import keyring
    from keyring.errors import KeyringError

    backend = type(keyring.get_keyring()).__name__
    try:
        keyring.set_password("dracula-doctor", "probe", "probe-value")
        try:
            if keyring.get_password("dracula-doctor", "probe") != "probe-value":
                return FAIL, f"{backend}: a saved value did not read back"
        finally:
            keyring.delete_password("dracula-doctor", "probe")
    except KeyringError:
        try:
            from . import secrets

            secrets.set_key("dracula_probe", "probe-value-1234")
            read_back = secrets.get_key("dracula_probe")
            secrets.set_key("dracula_probe", None)
            if read_back == "probe-value-1234":
                return (
                    WARN,
                    (
                        f"{backend}: no OS keyring active; using encrypted file fallback (weaker than OS keyring). "
                        "Set DRACULA_VAULT_PASSPHRASE or start SecretService."
                    ),
                )
        except Exception:
            pass
        return WARN, f"{backend}: no active OS keyring service; set GEMINI_API_KEY in .env or start SecretService"
    return OK, f"{backend} stores and returns keys"


def _clipboard() -> Result:
    before = host.clipboard_get()
    if before is None and env_var("DOCTOR_WRITE") != "1":
        # Empty, or an image or file that could not be put back: leave it alone.
        return OK, "readable (write test skipped: the clipboard holds no text to restore)"
    probe = f"dracula-doctor-{time.time_ns()} é✓"
    host.clipboard_set(probe)
    try:
        got = host.clipboard_get()
        if got != probe:
            if got is None and host.IS_LINUX and before is None:
                return WARN, "headless X11 clipboard returned empty after write (no selection manager)"
            return FAIL, "text written to the clipboard did not read back"
    finally:
        host.clipboard_set(before or "")
    return OK, "read, write and non-ASCII text work"


def _shell() -> Result:
    done = subprocess.run(host.shell_argv("echo dracula-ok"), capture_output=True, text=True, timeout=30, check=False,
                          creationflags=host.NO_WINDOW)
    if "dracula-ok" not in done.stdout:
        return FAIL, f"{host.SHELL_NAME} returned {done.returncode}: {(done.stderr or done.stdout).strip()[:120]}"
    return OK, f"{host.SHELL_NAME} runs commands"


def _foreground() -> Result:
    fg = host.foreground_app()
    if not fg:
        return WARN, "no foreground window could be identified"
    return OK, f"{fg['process']} - \"{fg['title'][:50]}\""


def _apps() -> Result:
    from .tools import desktop

    apps = desktop._load_apps()
    return (OK if apps else WARN), f"{len(apps)} installed apps found"


def _windows() -> Result:
    from .tools import desktop

    rows = desktop._windows()
    if host.IS_MAC and desktop._window_note:
        return WARN, f"{len(rows)} windows (limited): Accessibility permission is off"
    if host.IS_LINUX and desktop._window_note:
        return WARN, desktop._window_note
    return OK, f"{len(rows)} windows listed"


def _volume() -> Result:
    if host.IS_MAC:
        level, muted = host.mac._volume_state()
        if level is None:
            return WARN, "the current output device has no volume control"
        return OK, f"{level}%{' (muted)' if muted else ''}"
    if host.IS_LINUX:
        level, muted = host.linux.volume_state()
        if level is None:
            return WARN, "no Linux volume control detected (install wpctl or pactl)"
        return OK, f"{level}%{' (muted)' if muted else ''}"
    from .tools import media

    vol = media._endpoint()
    return OK, f"{round(vol.GetMasterVolumeLevelScalar() * 100)}%"


def _voices() -> Result:
    from . import ack

    voices = ack.list_voices()
    if not voices:
        return WARN, "no English system voices found; spoken replies need a cloud voice"
    return OK, f"{len(voices)} English voices, default \"{ack.default_voice()}\""


def _speech_tts() -> Result:
    """Flag unofficial edge-tts when selected and report official/local TTS posture (C5.3)."""
    from . import secrets, speech
    from .store import Store

    store = Store(DB_PATH)
    try:
        settings = store.get_settings()
    finally:
        store.close()
    voice_cfg = settings.get("voice") or {}
    tts_engine = str(voice_cfg.get("tts_engine") or "system")
    if tts_engine == "edge_tts":
        return (
            WARN,
            "using unofficial edge_tts fallback; set OpenAI/ElevenLabs/Deepgram key or Piper for reliable TTS",
        )
    if tts_engine in ("system", "piper", "voicestudio"):
        return OK, f"local/system TTS engine ({tts_engine})"
    if secrets.has_key(tts_engine):
        return OK, f"official API TTS engine ({tts_engine})"
    return WARN, f"TTS engine {tts_engine} selected without saved API key (fallback: {speech.TTS_FALLBACK_ORDER[-1]})"


def _screen() -> Result:
    from . import vision

    try:
        png = vision.capture_screen()
    except Exception as exc:
        if host.IS_LINUX and type(exc).__name__ == "ScreenShotError":
            return WARN, f"screen capture unavailable on this display ({exc})"
        raise
    detail = f"captured {len(png) // 1024} KB"
    if host.IS_MAC and host.mac.screen_recording_granted() is False:
        return WARN, detail + " - Screen Recording permission is off, so only the desktop picture is visible"
    return OK, detail


def _microphone() -> Result:
    try:
        import sounddevice
    except OSError as exc:
        return WARN, f"audio backend unavailable ({exc}); voice input disabled"
    try:
        inputs = [d for d in sounddevice.query_devices() if d.get("max_input_channels", 0) > 0]
    except (OSError, sounddevice.PortAudioError) as exc:
        return WARN, f"audio backend unavailable ({exc}); voice input disabled"
    if not inputs:
        return WARN, "no input device; the wake word and voice input will not work"
    return OK, f"{len(inputs)} input device(s), e.g. {inputs[0]['name']}"


def _accessibility() -> Result:
    if host.IS_LINUX:
        import importlib.util

        if importlib.util.find_spec("pyatspi") is not None:
            return OK, "AT-SPI (pyatspi) available"
        return WARN, "python3-pyatspi is not installed; ui_* tools will be unavailable"
    if not host.IS_MAC:
        return SKIP, "not needed on this OS"
    granted = host.mac.accessibility_granted()
    if granted:
        return OK, "granted"
    if granted is None:
        return WARN, "could not be determined"
    return WARN, ("off - window control, typing, shortcuts and media keys are unavailable until you enable the app "
                  "you start Dracula from under System Settings > Privacy & Security > Accessibility")


def _hotkeys() -> Result:
    if host.IS_LINUX:
        sess = host.linux.session_type()
        if sess == "wayland":
            return WARN, "Wayland: global hotkeys disabled; configure compositor shortcuts for `dracula push-to-talk start|stop` and `dracula kill`"
        if sess != "x11":
            return WARN, "no X11 display detected for global hotkeys"
        from .hotkeys import HotkeyThread

        keys = HotkeyThread(lambda: None, lambda: None)
        keys.start()
        time.sleep(0.1)
        registered = dict(keys.registered)
        keys.stop()
        if all(registered.values()):
            return OK, f"X11: {host.HOTKEYS['summon']} and {host.HOTKEYS['kill']} registered"
        return WARN, "X11 hotkeys could not be grabbed (libX11 missing or key taken)"
    if not host.IS_MAC:
        return SKIP, "registered when the app starts"
    from .hotkeys import HotkeyThread

    keys = HotkeyThread(lambda: None, lambda: None)
    keys.start()
    registered = dict(keys.registered)
    keys.stop()
    if all(registered.values()):
        return OK, f"{host.HOTKEYS['summon']} and {host.HOTKEYS['kill']} can be registered"
    taken = ", ".join(host.HOTKEYS[name] for name, ok in registered.items() if not ok)
    return WARN, f"could not register {taken} (another app may be using it)"


def _trash() -> Result:
    import send2trash  # noqa: F401 - the check is that the package imports

    return OK, f"deletions go to the {host.TRASH_NAME}"


def _audit_chain(db_path: Path | None = None) -> Result:
    """Verify audit chain sealing and WARN loudly when any rows are unsealed (R1.6)."""
    target = db_path or DB_PATH
    if not target.is_file():
        return SKIP, "no audit database yet"
    from .store import Store

    st = Store(target)
    try:
        report = st.verify_audit()
    finally:
        st.close()
    if report.first_bad_id is not None:
        return FAIL, report.summary()
    if report.unsealed > 0:
        return WARN, f"{report.unsealed} of {report.total} audit row(s) are unsealed"
    if report.total == 0:
        return OK, "0 rows (MAC sealing ready)"
    return OK, f"{report.sealed} sealed row(s) verified"


def _browser_extension() -> Result:
    """Whether Chrome could launch Dracula's native host, which is what browser control needs.

    Read-only, and read from the places Chrome reads: the manifest on disk plus the registry key (or
    on Linux the config directory). `register.status()` owns that knowledge so this check and the
    `register` command cannot disagree about what "registered" means.
    """
    from .core.browser import register

    status = register.status()
    if not (status["registered"] and status["present"]):
        if status["present"] and not status["registered"]:
            return WARN, "the host manifest exists but Chrome is not pointed at it - run: python -m dracula.core.browser.register register"
        return WARN, ("the browser extension is not set up. Load extension/ as an unpacked extension in "
                      "Chrome, then run: python -m dracula.core.browser.register register")
    from .config import DATA_DIR
    from .core.browser.pairing import PairingStore

    paired = PairingStore(DATA_DIR / "pairings.json").mapping()
    if not paired:
        return WARN, (f"{status['host']} registered, extension {status['extension_id']}; "
                      "no Chrome profile paired yet - run onboarding")
    profiles = ", ".join(sorted(paired))
    return OK, f"{status['host']} registered, extension {status['extension_id']}, paired: {profiles}"


CHECKS: list[tuple[str, Callable[[], Result]]] = [
    ("System", _platform),
    ("Tools", _tools),
    ("Data folder", _data_dir),
    ("HUD build", _hud),
    ("Window shell", _webview),
    ("Key store", _keystore),
    ("Shell", _shell),
    ("Clipboard", _clipboard),
    ("Foreground app", _foreground),
    ("Installed apps", _apps),
    ("Window list", _windows),
    ("Volume", _volume),
    ("System voices", _voices),
    ("Speech TTS", _speech_tts),
    ("Screen capture", _screen),
    ("Microphone", _microphone),
    ("Accessibility", _accessibility),
    ("Global hotkeys", _hotkeys),
    ("Trash", _trash),
    ("Audit chain", _audit_chain),
    ("Browser extension", _browser_extension),
]

_MARK = {OK: "PASS", WARN: "WARN", FAIL: "FAIL", SKIP: "SKIP"}


def run() -> list[dict[str, Any]]:
    results = []
    for name, check in CHECKS:
        started = time.perf_counter()
        try:
            status, detail = check()
        except ToolError as exc:
            status, detail = WARN, str(exc)
        except Exception as exc:
            status, detail = FAIL, f"{type(exc).__name__}: {exc}"[:300]
        results.append({"check": name, "status": status, "detail": detail,
                        "ms": int((time.perf_counter() - started) * 1000)})
    return results


def boot_check(*, has_provider: bool | None = None) -> dict[str, Any]:
    """Fast boot-time self-check returning explicit degraded modes (C2.11)."""
    degraded: list[str] = []
    checks: dict[str, tuple[str, str]] = {}
    for name, fn in (("System voices", _voices), ("Microphone", _microphone)):
        try:
            st, detail = fn()
        except Exception as exc:
            st, detail = WARN, str(exc)
        checks[name] = (st, detail)
    if checks["Microphone"][0] in (FAIL, WARN):
        degraded.append("no_mic")
    if checks["System voices"][0] in (FAIL, WARN):
        degraded.append("no_tts")
    if has_provider is False:
        degraded.append("no_provider")
    if host.IS_LINUX and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        degraded.append("no_display")
    return {"ok": len(degraded) == 0, "degraded_modes": degraded, "checks": checks}


def write_bundle(dest: Path | None = None, *, include_slow_doctor: bool = True) -> Path:
    """Write a redacted diagnostic bundle zip with logs, faults, versions, and audit headers (C2.12)."""
    from . import secrets

    bundles_dir = DATA_DIR / "bundles"
    bundles_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_path = dest or (bundles_dir / f"dracula-bundle-{stamp}.zip")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    checks = run() if include_slow_doctor else []
    faults_path = DATA_DIR / "selfheal" / "faults.json"
    faults_text = secrets.redact(faults_path.read_text(encoding="utf-8", errors="replace")) if faults_path.is_file() else "{}"
    log_tail = ""
    if LOG_PATH.is_file():
        log_tail = secrets.redact(LOG_PATH.read_text(encoding="utf-8", errors="replace")[-200_000:])

    audit_rows: list[dict[str, Any]] = []
    if DB_PATH.is_file():
        try:
            conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                rows = conn.execute(
                    "SELECT id, ts, run_id, tool, tier, decision, decided_by, status, duration_ms, error, engine, contract_id "
                    "FROM audit ORDER BY id DESC LIMIT 50"
                ).fetchall()
                audit_rows = [
                    {**dict(r), "error": secrets.redact(r["error"]) if r["error"] else None}
                    for r in rows
                ]
            finally:
                conn.close()
        except sqlite3.DatabaseError:
            pass

    versions = {
        "dracula": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "os": host.NAME,
    }
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("versions.json", json.dumps(versions, indent=2))
        zf.writestr("doctor.json", json.dumps({"dracula": __version__, "os": host.NAME, "checks": checks}, indent=2))
        zf.writestr("faults.json", faults_text)
        zf.writestr("logs/dracula.log", log_tail)
        zf.writestr("audit_summary.json", json.dumps(audit_rows, indent=2, default=str))
        crash_dir = DATA_DIR / "crash"
        if crash_dir.is_dir():
            for crash_file in sorted(crash_dir.glob("fault-*.log"))[-10:]:
                zf.writestr(
                    f"crash/{crash_file.name}",
                    secrets.redact(crash_file.read_text(encoding="utf-8", errors="replace")[-100_000:]),
                )
    return out_path


def main(as_json: bool = False, *, bundle: bool = False) -> int:
    """Print the report. Exit code 1 when any check failed (warnings do not fail)."""
    if bundle:
        path = write_bundle()
        print(json.dumps({"bundle": str(path)}) if as_json else f"Diagnostic bundle written to {path}")
        return 0
    results = run()
    if as_json:
        print(json.dumps({"dracula": __version__, "os": host.NAME, "checks": results}, indent=2, ensure_ascii=False))
    else:
        out = [f"Dracula {__version__} doctor - {host.NAME}", ""]
        out += [f"[{_MARK[r['status']]}] {r['check']:<15} {r['detail']}" for r in results]
        counts = {s: sum(r["status"] == s for r in results) for s in (OK, WARN, FAIL)}
        out += ["", f"{counts[OK]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed."]
        text = "\n".join(out)
        try:
            print(text)
        except UnicodeEncodeError:  # legacy Windows consoles
            sys.stdout.buffer.write(text.encode("utf-8", "replace") + b"\n")
    return 1 if any(r["status"] == FAIL for r in results) else 0
