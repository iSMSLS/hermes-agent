"""Read-only ops control-plane snapshots for final-push-only workflows.

This module intentionally does not send gateway messages, edit Telegram
progress bubbles, restart services, or read secret files.  It produces a local
CLI/dashboard-friendly artifact operators can poll while messaging platforms
stay quiet until the final assistant answer.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hermes_constants import get_hermes_home


_SECRETISH_KEYS = {
    "api_key",
    "apikey",
    "auth",
    "authorization",
    "bearer",
    "client_secret",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "token",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _redact_text(text: str) -> str:
    def _fallback(value: str) -> str:
        key_names = "api_?key|apikey|auth|authorization|client_secret|password|refresh_token|secret|token"
        return re.sub(
            rf"(?i)\b({key_names})\s*=\s*([^\s,;]+)",
            lambda match: f"{match.group(1)}=[REDACTED]",
            value,
        )

    try:
        from agent.redact import redact_sensitive_text

        return _fallback(redact_sensitive_text(text, force=True))
    except Exception:
        return _fallback(text)


def _redact_obj(value: Any) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            if key_text.lower() in _SECRETISH_KEYS:
                redacted[key_text] = "[REDACTED]"
            else:
                redacted[key_text] = _redact_obj(child)
        return redacted
    if isinstance(value, list):
        return [_redact_obj(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _load_yaml_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        import yaml

        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # pragma: no cover - defensive for broken user YAML
        return {"_error": f"failed to read config.yaml: {exc}"}


def _profile_name(hermes_home: Path) -> str:
    parts = hermes_home.parts
    if len(parts) >= 2 and parts[-2] == "profiles":
        return parts[-1]
    return os.environ.get("HERMES_PROFILE") or "default"


def _platform_visibility(config: dict[str, Any]) -> dict[str, Any]:
    display_raw = config.get("display")
    display: dict[str, Any] = display_raw if isinstance(display_raw, dict) else {}
    platforms_raw = display.get("platforms")
    platforms: dict[str, Any] = platforms_raw if isinstance(platforms_raw, dict) else {}
    telegram_raw = platforms.get("telegram")
    telegram: dict[str, Any] = telegram_raw if isinstance(telegram_raw, dict) else {}
    tool_progress = telegram.get("tool_progress", display.get("tool_progress", "default"))
    busy_ack_detail = telegram.get("busy_ack_detail", display.get("busy_ack_detail", "default"))
    telegram_progress_quiet = tool_progress in {False, "false", "off", 0} and busy_ack_detail in {False, "false", "off", 0}
    return {
        "telegram_tool_progress": tool_progress,
        "telegram_busy_ack_detail": busy_ack_detail,
        "telegram_progress_quiet": telegram_progress_quiet,
        "artifact_final_push_safe": True,
        "final_push_safe": True,
        "note": "local snapshot only; no gateway send/edit side effects",
    }


def _cron_snapshot(hermes_home: Path, limit: int) -> dict[str, Any]:
    jobs_path = hermes_home / "cron" / "jobs.json"
    if not jobs_path.exists():
        return {"jobs_path": str(jobs_path), "exists": False, "jobs": [], "counts": {}}
    try:
        data = json.loads(jobs_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"jobs_path": str(jobs_path), "exists": True, "error": str(exc), "jobs": [], "counts": {}}
    jobs_raw = data.get("jobs", []) if isinstance(data, dict) else []
    jobs = []
    counts: Counter[str] = Counter()
    for job in jobs_raw:
        if not isinstance(job, dict):
            continue
        state = str(job.get("state") or ("enabled" if job.get("enabled") else "disabled"))
        counts[state] += 1
        jobs.append(
            {
                "id": job.get("id"),
                "name": job.get("name") or job.get("id"),
                "state": state,
                "enabled": bool(job.get("enabled")),
                "schedule": job.get("schedule_display") or job.get("schedule"),
                "next_run_at": job.get("next_run_at"),
                "last_run_at": job.get("last_run_at"),
                "last_status": job.get("last_status"),
                "last_error": _redact_text(str(job.get("last_error") or "")) or None,
                "deliver": _redact_text(str(job.get("deliver") or "")) or None,
            }
        )
    return {
        "jobs_path": str(jobs_path),
        "exists": True,
        "total": len(jobs),
        "counts": dict(counts),
        "jobs": jobs[:limit],
    }


def _resolve_kanban_db(hermes_home: Path, board: str | None) -> tuple[str, Path]:
    if os.environ.get("HERMES_KANBAN_DB") and not board:
        return "env", Path(os.environ["HERMES_KANBAN_DB"])
    slug = board
    if not slug:
        current = hermes_home / "kanban" / "current"
        try:
            slug = current.read_text(encoding="utf-8").strip() or "default"
        except OSError:
            slug = os.environ.get("HERMES_KANBAN_BOARD") or "default"
    if slug == "default":
        return slug, hermes_home / "kanban.db"
    return slug, hermes_home / "kanban" / "boards" / slug / "kanban.db"


def _kanban_snapshot(hermes_home: Path, board: str | None, limit: int) -> dict[str, Any]:
    board_label, db_path = _resolve_kanban_db(hermes_home, board)
    if not db_path.exists():
        return {"board": board_label, "db_path": str(db_path), "exists": False, "counts": {}, "tasks": []}
    try:
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        counts = {
            row["status"]: row["n"]
            for row in con.execute("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")
        }
        rows = con.execute(
            """
            SELECT id, title, status, assignee, priority, updated_at, created_at, started_at, completed_at
            FROM tasks
            WHERE status IN ('running', 'blocked', 'review', 'ready', 'scheduled')
            ORDER BY CASE status
                WHEN 'running' THEN 0 WHEN 'blocked' THEN 1 WHEN 'review' THEN 2
                WHEN 'ready' THEN 3 WHEN 'scheduled' THEN 4 ELSE 5 END,
                priority DESC, created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        tasks = [dict(row) for row in rows]
    except Exception as exc:
        return {"board": board_label, "db_path": str(db_path), "exists": True, "error": str(exc), "counts": {}, "tasks": []}
    finally:
        try:
            con.close()  # type: ignore[possibly-undefined]
        except Exception:
            pass
    return {"board": board_label, "db_path": str(db_path), "exists": True, "counts": counts, "tasks": tasks}


def _file_info(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False}
    stat = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size_bytes": stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
    }


def _tail_redacted(path: Path, lines: int) -> list[str]:
    if not path.exists() or lines <= 0:
        return []
    try:
        raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        return []
    return [_redact_text(line) for line in raw_lines]


def _logs_snapshot(hermes_home: Path, tail_lines: int) -> dict[str, Any]:
    logs_dir = hermes_home / "logs"
    files = ["gateway.log", "agent.log", "errors.log", "cron.log"]
    return {
        name: {
            **_file_info(logs_dir / name),
            "tail": _tail_redacted(logs_dir / name, tail_lines),
        }
        for name in files
    }


def collect_snapshot(*, board: str | None = None, limit: int = 10, tail_lines: int = 20, hermes_home: Path | None = None) -> dict[str, Any]:
    """Collect a read-only, redacted ops snapshot."""
    home = Path(hermes_home) if hermes_home is not None else get_hermes_home()
    config = _load_yaml_config(home / "config.yaml")
    snapshot = {
        "generated_at": _utc_now(),
        "hermes_home": str(home),
        "profile": _profile_name(home),
        "visibility": _platform_visibility(config),
        "cron": _cron_snapshot(home, limit),
        "kanban": _kanban_snapshot(home, board, limit),
        "logs": _logs_snapshot(home, tail_lines),
    }
    return _redact_obj(snapshot)


def _render_counts(counts: dict[str, Any]) -> str:
    if not counts:
        return "none"
    return ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def render_markdown(snapshot: dict[str, Any]) -> str:
    lines = [
        "# Hermes Ops Control Plane Snapshot",
        "",
        f"Generated: {snapshot.get('generated_at')}",
        f"Profile: {snapshot.get('profile')}",
        f"Hermes home: `{snapshot.get('hermes_home')}`",
        "",
        "## Final-push visibility",
    ]
    visibility = snapshot.get("visibility", {})
    lines.extend(
        [
            f"- Telegram tool progress: `{visibility.get('telegram_tool_progress')}`",
            f"- Telegram busy ack detail: `{visibility.get('telegram_busy_ack_detail')}`",
            f"- Telegram progress quiet: `{visibility.get('telegram_progress_quiet')}`",
            f"- Artifact final-push safe: `{visibility.get('artifact_final_push_safe')}`",
            f"- Note: {visibility.get('note')}",
            "",
            "## Cron",
        ]
    )
    cron = snapshot.get("cron", {})
    lines.append(f"Jobs path: `{cron.get('jobs_path')}`")
    lines.append(f"Counts: {_render_counts(cron.get('counts') or {})}")
    for job in cron.get("jobs") or []:
        lines.append(
            f"- `{job.get('id')}` {job.get('name')} — {job.get('state')} — "
            f"last={job.get('last_status')} next={job.get('next_run_at')}"
        )
    lines.extend(["", "## Kanban"])
    kanban = snapshot.get("kanban", {})
    lines.append(f"Board: `{kanban.get('board')}`")
    lines.append(f"DB: `{kanban.get('db_path')}`")
    lines.append(f"Counts: {_render_counts(kanban.get('counts') or {})}")
    for task in kanban.get("tasks") or []:
        lines.append(
            f"- `{task.get('id')}` {task.get('status')} p{task.get('priority')} "
            f"@{task.get('assignee')}: {task.get('title')}"
        )
    lines.extend(["", "## Logs"])
    for name, info in (snapshot.get("logs") or {}).items():
        lines.append(f"### {name}")
        lines.append(f"Path: `{info.get('path')}` exists={info.get('exists')} size={info.get('size_bytes', 0)}")
        tail = info.get("tail") or []
        if tail:
            lines.append("```text")
            lines.extend(str(line) for line in tail)
            lines.append("```")
        else:
            lines.append("(no tail)")
    lines.append("")
    return "\n".join(lines)


def write_snapshot_artifact(snapshot: dict[str, Any], output: str | None = None) -> Path:
    home = Path(snapshot.get("hermes_home") or get_hermes_home())
    if output:
        path = Path(output).expanduser()
    else:
        path = home / "ops" / "status" / "latest.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(snapshot), encoding="utf-8")
    return path


def cmd_ops(args: argparse.Namespace) -> int:
    subcommand = getattr(args, "ops_command", None) or "snapshot"
    if subcommand != "snapshot":
        raise SystemExit(f"unknown ops subcommand: {subcommand}")
    snapshot = collect_snapshot(
        board=getattr(args, "board", None),
        limit=max(1, int(getattr(args, "limit", 10) or 10)),
        tail_lines=max(0, int(getattr(args, "tail", 20) or 0)),
    )
    if getattr(args, "json", False):
        print(json.dumps(snapshot, indent=2, sort_keys=True))
        return 0
    artifact = write_snapshot_artifact(snapshot, getattr(args, "output", None))
    print(render_markdown(snapshot))
    print(f"Artifact written: {artifact}")
    return 0


def register_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "ops",
        help="Write a read-only ops status artifact without gateway push spam",
        description=(
            "Collect a local, redacted control-plane snapshot for final-push-only "
            "operations. The command reads config, cron, kanban, and logs, then "
            "prints/writes an artifact. It never sends or edits gateway messages."
        ),
    )
    ops_sub = parser.add_subparsers(dest="ops_command")
    snapshot = ops_sub.add_parser(
        "snapshot",
        help="Collect the current read-only ops snapshot (default)",
    )
    snapshot.add_argument("--board", help="Kanban board slug to inspect")
    snapshot.add_argument("--limit", type=int, default=10, help="Max cron jobs/tasks to show")
    snapshot.add_argument("--tail", type=int, default=20, help="Log tail lines per file")
    snapshot.add_argument("--output", help="Markdown artifact path (default: ~/.hermes/ops/status/latest.md)")
    snapshot.add_argument("--json", action="store_true", help="Print JSON and do not write markdown")
    snapshot.set_defaults(func=cmd_ops)
    parser.set_defaults(func=cmd_ops)
