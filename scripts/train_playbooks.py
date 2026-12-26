"""Run Dracula's deterministic multi-step sandbox trainer and persist verified playbooks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dracula.core.playbook_trainer import DEFAULT_PLAYBOOK_PATH, PlaybookStore, run_sandbox_training


def main() -> int:
    parser = argparse.ArgumentParser(description="Train verified multi-step playbooks in an in-memory sandbox.")
    parser.add_argument("--store", type=Path, default=DEFAULT_PLAYBOOK_PATH, help="Output JSON path outside src/.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = parser.parse_args()

    store = PlaybookStore(args.store)
    report = run_sandbox_training(store)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(
            f"Sandbox training: {report.passed}/{report.total} passed, "
            f"{report.promoted_playbooks} promoted, "
            f"{report.retries_recovered} transient retries recovered, "
            f"protected_files_unchanged={report.protected_unchanged}"
        )
        for item in report.details:
            mark = "PASS" if item["ok"] else "FAIL"
            tail = f" ({item['error']})" if item["error"] else ""
            print(f"  [{mark}] {item['id']} — {item['steps']} steps{tail}")
        print(f"Saved playbooks: {args.store}")

    return 0 if report.failed == 0 and report.protected_unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
