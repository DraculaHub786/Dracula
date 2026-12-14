"""R1 supervision & crash-resistance gate tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from dracula.core.instance import pick_free_port


def test_r11_default_launch_uses_supervisor_subprocess(tmp_path: Path) -> None:
    """R1.1: running `dracula` with no supervision flags starts Supervisor -> core child."""
    port = pick_free_port(47910, "127.0.0.1", span=40)
    env = {k: v for k, v in os.environ.items() if k != "DRACULA_SUPERVISED"}
    env["DRACULA_DATA_DIR"] = str(tmp_path)

    sup_proc = subprocess.Popen(
        [sys.executable, "-m", "dracula", "--no-window", "--port", str(port)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        sup_state_file = tmp_path / "supervisor.json"
        snap: dict = {}
        deadline = time.monotonic() + 35.0
        while time.monotonic() < deadline:
            if sup_state_file.is_file():
                try:
                    data = json.loads(sup_state_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("children", {}).get("core", {}).get("running"):
                        snap = data
                        break
                except (OSError, ValueError):
                    pass
            assert sup_proc.poll() is None, f"supervisor exited early ({sup_proc.returncode})"
            time.sleep(0.15)

        assert snap.get("safe_mode") is False
        core_info = snap["children"]["core"]
        assert isinstance(core_info["pid"], int) and core_info["pid"] != sup_proc.pid

        health = None
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
                    if resp.status == 200:
                        health = json.loads(resp.read().decode("utf-8"))
                        break
            except Exception:
                time.sleep(0.15)
        assert health and health["ok"] is True
    finally:
        sup_proc.terminate()
        try:
            sup_proc.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            sup_proc.kill()
            sup_proc.wait(timeout=5.0)
