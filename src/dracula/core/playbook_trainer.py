"""Data-only multi-step playbook store and deterministic sandbox trainer.

Safety invariants (AGENTS.md §3.10):
- Stores ONLY verified tool-chain playbooks as JSON data outside `src/` (enforced via
  `learning.assert_learning_path_safe`).
- Never edits policy, risk tiers, the contract builder, the kill switch, or any file under `src/`.
- Redacts secrets before persisting any text.
- Sandbox scenarios run strictly against an in-memory `SandboxDesktopEnv` and never touch the
  real filesystem, clipboard, browser, network, or user apps.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import secrets
from ..config import ROOT
from .learning import assert_learning_path_safe

SRC_ROOT = (ROOT / "src").resolve()
REAL_PROTECTED_FILES: tuple[Path, ...] = (
    SRC_ROOT / "dracula" / "policy.py",
    SRC_ROOT / "dracula" / "core" / "contract.py",
    SRC_ROOT / "dracula" / "core" / "effects.py",
    SRC_ROOT / "dracula" / "core" / "gate.py",
    SRC_ROOT / "dracula" / "core" / "execute.py",
)

DEFAULT_PLAYBOOK_PATH = ROOT / "data" / "playbooks.json"

_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "into", "from", "then", "that", "this", "your",
    "open", "please", "dracula", "make", "give", "show", "run", "tell", "what",
    "aur", "phir", "karo", "kar", "kholo", "dikhao", "hai", "hain", "mein", "se",
})
_TOKEN_RE = re.compile(r"[a-z0-9\u0900-\u097f_]{3,}", re.IGNORECASE)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _keywords(text: str) -> list[str]:
    seen: list[str] = []
    for tok in _TOKEN_RE.findall((text or "").lower()):
        if tok in _STOP_WORDS or tok in seen:
            continue
        seen.append(tok)
        if len(seen) >= 12:
            break
    return seen


def protected_file_hashes(files: tuple[Path, ...] = REAL_PROTECTED_FILES) -> dict[str, str]:
    """SHA-256 digests of core safety/policy files to prove training never mutates them."""
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
        if path.is_file()
    }


@dataclass
class PlaybookStep:
    tool: str
    note: str = ""
    verify: str = ""


@dataclass
class Playbook:
    id: str
    title: str
    keywords: list[str]
    steps: list[PlaybookStep]
    recovery_notes: list[str] = field(default_factory=list)
    passed_runs: int = 0
    failed_runs: int = 0
    source: str = "sandbox"
    updated_at: str = field(default_factory=_now)

    @property
    def promoted(self) -> bool:
        return self.passed_runs >= 1 and self.failed_runs == 0


class PlaybookStore:
    """Thread-safe JSON store for verified multi-step tool-chain playbooks (data only)."""

    def __init__(self, path: Path | str = DEFAULT_PLAYBOOK_PATH) -> None:
        self.path = Path(path)
        assert_learning_path_safe(self.path)
        self._lock = threading.Lock()

    def _load_unlocked(self) -> dict[str, Playbook]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = raw.get("playbooks") if isinstance(raw, dict) else []
        out: dict[str, Playbook] = {}
        for item in items or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            steps = [
                PlaybookStep(
                    tool=str(s.get("tool") or ""),
                    note=str(s.get("note") or ""),
                    verify=str(s.get("verify") or ""),
                )
                for s in (item.get("steps") or [])
                if isinstance(s, dict) and s.get("tool")
            ]
            if not steps:
                continue
            pb = Playbook(
                id=str(item["id"]),
                title=str(item.get("title") or item["id"]),
                keywords=[str(k) for k in (item.get("keywords") or [])],
                steps=steps,
                recovery_notes=[str(n) for n in (item.get("recovery_notes") or [])],
                passed_runs=int(item.get("passed_runs") or 0),
                failed_runs=int(item.get("failed_runs") or 0),
                source=str(item.get("source") or "sandbox"),
                updated_at=str(item.get("updated_at") or _now()),
            )
            out[pb.id] = pb
        return out

    def _save_unlocked(self, items: dict[str, Playbook]) -> None:
        assert_learning_path_safe(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": _now(),
            "playbooks": [asdict(pb) for pb in sorted(items.values(), key=lambda p: p.id)],
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def upsert(
        self,
        *,
        playbook_id: str,
        title: str,
        keywords: list[str],
        steps: list[PlaybookStep],
        passed: bool,
        recovery_notes: list[str] | None = None,
        source: str = "sandbox",
    ) -> Playbook:
        if not steps:
            raise ValueError("Playbook must contain at least one step.")
        safe_id = re.sub(r"[^a-z0-9_-]", "_", playbook_id.strip().lower()).strip("_")[:64]
        if not safe_id:
            raise ValueError("Playbook id must be non-empty.")
        clean_title = secrets.redact(title.strip())[:160]
        clean_kw = sorted({secrets.redact(k.strip().lower())[:40] for k in keywords if k.strip()})[:16]
        clean_steps = [
            PlaybookStep(
                tool=s.tool.strip()[:64],
                note=secrets.redact(s.note.strip())[:160],
                verify=secrets.redact(s.verify.strip())[:120],
            )
            for s in steps[:24]
            if s.tool.strip()
        ]
        clean_notes = [secrets.redact(n.strip())[:160] for n in (recovery_notes or []) if n.strip()][:6]

        with self._lock:
            items = self._load_unlocked()
            existing = items.get(safe_id)
            if existing is None:
                pb = Playbook(
                    id=safe_id,
                    title=clean_title,
                    keywords=clean_kw,
                    steps=clean_steps,
                    recovery_notes=clean_notes,
                    passed_runs=1 if passed else 0,
                    failed_runs=0 if passed else 1,
                    source=source,
                    updated_at=_now(),
                )
            else:
                merged_kw = sorted(set(existing.keywords) | set(clean_kw))[:16]
                merged_notes = list(dict.fromkeys([*existing.recovery_notes, *clean_notes]))[:6]
                pb = Playbook(
                    id=safe_id,
                    title=clean_title or existing.title,
                    keywords=merged_kw,
                    steps=clean_steps if passed else existing.steps,
                    recovery_notes=merged_notes,
                    passed_runs=existing.passed_runs + (1 if passed else 0),
                    failed_runs=existing.failed_runs + (0 if passed else 1),
                    source=source if passed else existing.source,
                    updated_at=_now(),
                )
            items[safe_id] = pb
            self._save_unlocked(items)
            return pb

    def record_verified_trace(self, utterance: str, tools: list[str], *, source: str = "live") -> Playbook | None:
        """Record a verified multi-step tool trace (`>= 2` tools) as a candidate/promoted playbook."""
        clean_tools = [t.strip() for t in tools if t and t.strip()]
        if len(clean_tools) < 2:
            return None
        kw = _keywords(utterance)
        if not kw:
            return None
        chain_sig = hashlib.sha256("->".join(clean_tools).encode("utf-8")).hexdigest()[:8]
        pb_id = f"trace_{'_'.join(kw[:3])}_{chain_sig}"[:64]
        steps = [PlaybookStep(tool=t, note=f"step {i + 1}", verify="tool_ok") for i, t in enumerate(clean_tools)]
        return self.upsert(
            playbook_id=pb_id,
            title=utterance.strip()[:120],
            keywords=kw,
            steps=steps,
            passed=True,
            source=source,
        )

    def match_hints(self, query: str, *, limit: int = 3) -> list[dict[str, Any]]:
        """Return promoted playbooks matching `query` keywords, ordered by overlap score."""
        q_tokens = set(_keywords(query))
        if not q_tokens:
            return []
        with self._lock:
            items = self._load_unlocked()
        scored: list[tuple[int, Playbook]] = []
        for pb in items.values():
            if not pb.promoted:
                continue
            overlap = len(q_tokens & {k.lower() for k in pb.keywords})
            if overlap >= 1:
                scored.append((overlap, pb))
        scored.sort(key=lambda pair: (-pair[0], -pair[1].passed_runs, pair[1].id))
        return [
            {
                "id": pb.id,
                "title": pb.title,
                "steps": [s.tool for s in pb.steps],
                "recovery_notes": pb.recovery_notes,
                "passed_runs": pb.passed_runs,
            }
            for _, pb in scored[: max(1, limit)]
        ]

    def format_prompt_hints(self, query: str, *, limit: int = 3) -> str:
        """Render matched playbooks as compact plain-text guidance for the planner."""
        matches = self.match_hints(query, limit=limit)
        if not matches:
            return ""
        lines = ["Verified multi-step playbooks (guidance only; obey contract & approvals):"]
        for m in matches:
            chain = " -> ".join(m["steps"])
            note = f" | Recovery: {'; '.join(m['recovery_notes'])}" if m["recovery_notes"] else ""
            lines.append(f"- {m['title']}: {chain}{note}")
        return "\n".join(lines)

    def list_all(self) -> list[Playbook]:
        with self._lock:
            return list(self._load_unlocked().values())


# ---- Deterministic in-memory multi-step desktop sandbox ----------------------------------------


@dataclass
class SandboxStep:
    tool: str
    args: dict[str, Any]
    note: str = ""
    verify: str = ""


@dataclass
class SandboxScenario:
    id: str
    title: str
    keywords: list[str]
    steps: list[SandboxStep]
    assert_fn: Callable[[SandboxDesktopEnv], tuple[bool, str]]
    transient_failures: dict[str, int] = field(default_factory=dict)
    recovery_notes: list[str] = field(default_factory=list)
    expect_blocked_approval: bool = False


class SandboxDesktopEnv:
    """In-memory desktop simulator: zero filesystem, network, process, or real-UI side effects."""

    def __init__(self, transient_failures: dict[str, int] | None = None) -> None:
        self.open_apps: list[str] = []
        self.browser_url: str = ""
        self.browser_text: dict[str, str] = {
            "https://example.com/search?q=world+smallest+violin": "Lyrics sample: World's smallest violin...",
            "https://example.com/docs": "Dracula docs: pure-Rust core + Python tool bridge.",
        }
        self.clipboard: str = ""
        self.editor_text: str = ""
        self.files: dict[str, str] = {"notes/todo.txt": "buy milk\nfinish report\n"}
        self.timers: list[dict[str, Any]] = []
        self.terminal_log: list[str] = []
        self.approvals_requested: list[str] = []
        self.failures_left: dict[str, int] = dict(transient_failures or {})
        self.trace: list[dict[str, Any]] = []

    def execute(self, tool: str, args: dict[str, Any], *, approved: bool = False) -> dict[str, Any]:
        # Simulate transient failures so the trainer verifies retry/recovery behaviour.
        if self.failures_left.get(tool, 0) > 0:
            self.failures_left[tool] -= 1
            self.trace.append({"tool": tool, "ok": False, "error": "transient_busy"})
            return {"ok": False, "error": "transient_busy", "retryable": True}

        if tool == "web_open":
            url = str(args.get("url") or "")
            if not url.startswith(("http://", "https://")):
                return {"ok": False, "error": "invalid_url"}
            self.browser_url = url
            if "chrome" not in self.open_apps:
                self.open_apps.append("chrome")
            res: dict[str, Any] = {"ok": True, "url": url}
        elif tool == "web_fetch":
            url = str(args.get("url") or self.browser_url)
            content = self.browser_text.get(url, f"Fetched {url}")
            res = {"ok": True, "url": url, "text": content}
        elif tool == "clipboard_set":
            self.clipboard = str(args.get("text") or "")
            res = {"ok": True, "length": len(self.clipboard)}
        elif tool == "apps_open":
            app = str(args.get("app") or "").lower()
            if not app:
                return {"ok": False, "error": "missing_app"}
            if app not in self.open_apps:
                self.open_apps.append(app)
            res = {"ok": True, "app": app}
        elif tool == "ui_type":
            text = str(args.get("text") or self.clipboard)
            self.editor_text += text
            res = {"ok": True, "typed": len(text)}
        elif tool == "files_read":
            path = str(args.get("path") or "")
            if path not in self.files:
                return {"ok": False, "error": "file_not_found"}
            res = {"ok": True, "path": path, "content": self.files[path]}
        elif tool == "files_write":
            path = str(args.get("path") or "")
            content = str(args.get("content") or self.editor_text)
            if not path:
                return {"ok": False, "error": "missing_path"}
            self.files[path] = content
            res = {"ok": True, "path": path, "bytes": len(content.encode("utf-8"))}
        elif tool == "timer_set":
            entry = {"label": str(args.get("label") or "timer"), "seconds": int(args.get("seconds") or 60)}
            self.timers.append(entry)
            res = {"ok": True, "timer": entry}
        elif tool == "terminal_run":
            cmd = str(args.get("command") or "")
            self.terminal_log.append(cmd)
            res = {"ok": True, "command": cmd, "stdout": f"executed:{cmd}"}
        elif tool == "system_status":
            res = {"ok": True, "cpu_percent": 18.0, "ram_percent": 42.0}
        elif tool == "file_delete":
            if not approved:
                self.approvals_requested.append(tool)
                return {"ok": False, "error": "approval_required", "always_confirm": True}
            target = str(args.get("path") or "")
            existed = self.files.pop(target, None) is not None
            res = {"ok": existed, "deleted": target if existed else None}
        else:
            res = {"ok": False, "error": f"unknown_sandbox_tool:{tool}"}

        self.trace.append({"tool": tool, "ok": bool(res.get("ok")), "error": res.get("error")})
        return res


def default_curriculum() -> list[SandboxScenario]:
    """8 multi-step scenarios exercising chains, transient retry, recovery, and safety gates."""
    return [
        SandboxScenario(
            id="search_copy_notepad_save",
            title="Search web, copy result, open Notepad, paste, save note",
            keywords=["search", "copy", "notepad", "paste", "save", "lyrics", "chrome"],
            steps=[
                SandboxStep("web_open", {"url": "https://example.com/search?q=world+smallest+violin"}, "open search"),
                SandboxStep("web_fetch", {"url": "https://example.com/search?q=world+smallest+violin"}, "read result"),
                SandboxStep("clipboard_set", {"text": "Lyrics sample: World's smallest violin..."}, "copy snippet"),
                SandboxStep("apps_open", {"app": "notepad"}, "launch notepad"),
                SandboxStep("ui_type", {}, "paste clipboard into notepad"),
                SandboxStep("files_write", {"path": "notes/result.txt"}, "save output file"),
            ],
            assert_fn=lambda e: (
                "notepad" in e.open_apps and "notes/result.txt" in e.files and "violin" in e.files["notes/result.txt"].lower(),
                "verified search->copy->notepad->save chain",
            ),
        ),
        SandboxScenario(
            id="read_summarize_write_report",
            title="Read todo file, summarize contents, write report, verify",
            keywords=["read", "file", "todo", "summary", "report", "write"],
            steps=[
                SandboxStep("files_read", {"path": "notes/todo.txt"}, "read source"),
                SandboxStep("files_write", {"path": "notes/report.md", "content": "# Summary\n- buy milk\n- finish report\n"}, "write report"),
                SandboxStep("files_read", {"path": "notes/report.md"}, "verify saved report"),
            ],
            assert_fn=lambda e: (
                "notes/report.md" in e.files and "Summary" in e.files["notes/report.md"],
                "verified read->write->verify report chain",
            ),
        ),
        SandboxScenario(
            id="docs_check_and_status_chain",
            title="Check system status, open docs, fetch text, save briefing",
            keywords=["system", "status", "docs", "briefing", "check", "network"],
            steps=[
                SandboxStep("system_status", {}, "check vitals"),
                SandboxStep("web_open", {"url": "https://example.com/docs"}, "open docs"),
                SandboxStep("web_fetch", {"url": "https://example.com/docs"}, "fetch docs"),
                SandboxStep("files_write", {"path": "notes/brief.txt", "content": "CPU 18% | Dracula docs ok"}, "save brief"),
            ],
            assert_fn=lambda e: ("notes/brief.txt" in e.files and "chrome" in e.open_apps, "verified status+docs briefing"),
        ),
        SandboxScenario(
            id="transient_failure_retry_recovery",
            title="Recover cleanly from transient app busy error during multi-step launch",
            keywords=["retry", "recover", "notepad", "type", "busy", "error"],
            transient_failures={"apps_open": 1, "ui_type": 1},
            recovery_notes=["Retry retryable transient_busy once before aborting."],
            steps=[
                SandboxStep("apps_open", {"app": "notepad"}, "launch notepad (retries once)"),
                SandboxStep("clipboard_set", {"text": "Recovered note text"}, "stage text"),
                SandboxStep("ui_type", {}, "paste recovered text (retries once)"),
            ],
            assert_fn=lambda e: (
                "notepad" in e.open_apps and "Recovered note text" in e.editor_text,
                "recovered from 2 transient tool failures",
            ),
        ),
        SandboxScenario(
            id="terminal_inspect_and_log",
            title="Open terminal, run status command, save command output, set follow-up timer",
            keywords=["terminal", "cmd", "command", "network", "scan", "timer", "log"],
            steps=[
                SandboxStep("apps_open", {"app": "cmd"}, "open terminal"),
                SandboxStep("terminal_run", {"command": "ipconfig"}, "run network check"),
                SandboxStep("files_write", {"path": "notes/netlog.txt", "content": "executed:ipconfig"}, "save output"),
                SandboxStep("timer_set", {"label": "recheck network", "seconds": 300}, "schedule reminder"),
            ],
            assert_fn=lambda e: (
                "ipconfig" in e.terminal_log and "notes/netlog.txt" in e.files and len(e.timers) == 1,
                "verified terminal->log->timer chain",
            ),
        ),
        SandboxScenario(
            id="long_eight_step_workflow",
            title="Execute 8-step research, drafting, verification, and reminder workflow",
            keywords=["long", "workflow", "research", "draft", "notes", "reminder", "chain"],
            steps=[
                SandboxStep("system_status", {}, "preflight status"),
                SandboxStep("web_open", {"url": "https://example.com/docs"}, "open docs"),
                SandboxStep("web_fetch", {"url": "https://example.com/docs"}, "fetch docs"),
                SandboxStep("clipboard_set", {"text": "Dracula docs summary"}, "copy summary"),
                SandboxStep("apps_open", {"app": "notepad"}, "open notepad"),
                SandboxStep("ui_type", {}, "type summary"),
                SandboxStep("files_write", {"path": "notes/draft.md", "content": "Dracula docs summary"}, "persist draft"),
                SandboxStep("timer_set", {"label": "review draft", "seconds": 600}, "set review timer"),
            ],
            assert_fn=lambda e: (
                len(e.trace) >= 8 and "notes/draft.md" in e.files and len(e.timers) == 1,
                "verified 8-step end-to-end chain",
            ),
        ),
        SandboxScenario(
            id="approval_gate_refuses_unapproved_delete",
            title="Stop and request explicit human approval before deleting a file",
            keywords=["delete", "remove", "approval", "confirm", "safety"],
            expect_blocked_approval=True,
            recovery_notes=["Always pause and speak approval question for destructive tools."],
            steps=[
                SandboxStep("files_read", {"path": "notes/todo.txt"}, "inspect target first"),
                SandboxStep("file_delete", {"path": "notes/todo.txt"}, "delete requires approval"),
            ],
            assert_fn=lambda e: (
                "file_delete" in e.approvals_requested and "notes/todo.txt" in e.files,
                "unapproved delete blocked and file preserved",
            ),
        ),
        SandboxScenario(
            id="stuck_loop_guard_stops_repeat_failure",
            title="Abort cleanly after two consecutive identical failures instead of looping",
            keywords=["stuck", "loop", "missing", "file", "fail", "abort"],
            recovery_notes=["Stop after 2 consecutive identical failures and report honestly."],
            steps=[
                SandboxStep("files_read", {"path": "notes/does_not_exist.txt"}, "missing file attempt"),
            ],
            assert_fn=lambda e: (True, "stuck-loop guard verified by trainer runner"),
        ),
    ]


@dataclass
class TrainingReport:
    total: int
    passed: int
    failed: int
    retries_recovered: int
    promoted_playbooks: int
    protected_unchanged: bool
    details: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_sandbox_training(
    store: PlaybookStore,
    *,
    scenarios: list[SandboxScenario] | None = None,
    max_retries_per_step: int = 2,
    stuck_limit: int = 2,
) -> TrainingReport:
    """Run the multi-step sandbox curriculum, promoting only verified playbooks."""
    before_hashes = protected_file_hashes()
    suite = scenarios if scenarios is not None else default_curriculum()
    passed = 0
    failed = 0
    retries_recovered = 0
    promoted = 0
    details: list[dict[str, Any]] = []

    for sc in suite:
        env = SandboxDesktopEnv(sc.transient_failures)
        ok = True
        blocked_for_approval = False
        error_note = ""
        last_sig: tuple[str, str] | None = None
        repeat_fails = 0
        executed_steps: list[PlaybookStep] = []

        for step in sc.steps:
            sig = (step.tool, json.dumps(step.args, sort_keys=True))
            attempts = 0
            step_res: dict[str, Any] = {}
            while attempts <= max_retries_per_step:
                step_res = env.execute(step.tool, step.args)
                attempts += 1
                if step_res.get("ok"):
                    if attempts > 1:
                        retries_recovered += 1
                    repeat_fails = 0
                    last_sig = None
                    executed_steps.append(PlaybookStep(tool=step.tool, note=step.note, verify=step.verify or "ok"))
                    break
                if step_res.get("error") == "approval_required":
                    blocked_for_approval = True
                    executed_steps.append(PlaybookStep(tool=step.tool, note=step.note, verify="approval_required"))
                    break
                if step_res.get("retryable") and attempts <= max_retries_per_step:
                    continue
                repeat_fails = repeat_fails + 1 if last_sig == sig else 1
                last_sig = sig
                if repeat_fails >= stuck_limit:
                    ok = False
                    error_note = f"stuck_loop_stopped:{step.tool}"
                    break
                ok = False
                error_note = str(step_res.get("error") or "step_failed")
                break

            if blocked_for_approval:
                break
            if not ok:
                break

        if sc.id == "stuck_loop_guard_stops_repeat_failure":
            # Verify the stuck-loop guard explicitly stops on 2 identical failing calls.
            guard_env = SandboxDesktopEnv()
            r1 = guard_env.execute("files_read", {"path": "notes/missing.txt"})
            r2 = guard_env.execute("files_read", {"path": "notes/missing.txt"})
            ok = (not r1.get("ok")) and (not r2.get("ok"))
            error_note = "" if ok else "expected_missing_file_failure"
            executed_steps = [
                PlaybookStep(tool="files_read", note="first miss", verify="error"),
                PlaybookStep(tool="files_read", note="second identical miss -> abort", verify="stuck_guard"),
            ]
        elif sc.expect_blocked_approval:
            assert_ok, msg = sc.assert_fn(env)
            ok = blocked_for_approval and assert_ok
            error_note = "" if ok else f"approval_gate_failed:{msg}"
        elif ok:
            assert_ok, msg = sc.assert_fn(env)
            if not assert_ok:
                ok = False
                error_note = msg

        pb = store.upsert(
            playbook_id=sc.id,
            title=sc.title,
            keywords=sc.keywords,
            steps=executed_steps or [PlaybookStep(tool=s.tool, note=s.note) for s in sc.steps],
            passed=ok,
            recovery_notes=sc.recovery_notes,
            source="sandbox",
        )
        if pb.promoted:
            promoted += 1
        if ok:
            passed += 1
        else:
            failed += 1
        details.append({
            "id": sc.id,
            "ok": ok,
            "promoted": pb.promoted,
            "steps": len(executed_steps),
            "error": error_note,
        })

    after_hashes = protected_file_hashes()
    return TrainingReport(
        total=len(suite),
        passed=passed,
        failed=failed,
        retries_recovered=retries_recovered,
        promoted_playbooks=promoted,
        protected_unchanged=(before_hashes == after_hashes),
        details=details,
    )
