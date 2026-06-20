import argparse
import json
import sqlite3
from pathlib import Path

from hermes_cli.ops_control_plane import (
    collect_snapshot,
    register_parser,
    render_markdown,
    write_snapshot_artifact,
)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_collect_snapshot_is_read_only_redacted_and_final_push_safe(tmp_path):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "display:\n"
        "  platforms:\n"
        "    telegram:\n"
        "      tool_progress: off\n"
        "      busy_ack_detail: false\n",
        encoding="utf-8",
    )
    _write_json(
        home / "cron" / "jobs.json",
        {
            "jobs": [
                {
                    "id": "job1",
                    "name": "ceomm_health",
                    "enabled": True,
                    "state": "enabled",
                    "schedule_display": "*/30 * * * *",
                    "last_status": "ok",
                    "deliver": "telegram:123456789",
                    "last_error": "password=plainsecretvalue1234567890",
                }
            ]
        },
    )
    logs = home / "logs"
    logs.mkdir()
    (logs / "gateway.log").write_text(
        "ok\npassword=plainsecretvalue1234567890",
        encoding="utf-8",
    )

    db_path = home / "kanban.db"
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE tasks (id TEXT, title TEXT, status TEXT, assignee TEXT, priority INTEGER, "
        "updated_at INTEGER, created_at INTEGER, started_at INTEGER, completed_at INTEGER)"
    )
    con.execute(
        "INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("t_1", "Visible task", "running", "default", 90, 1, 1, None, None),
    )
    con.commit()
    con.close()

    snapshot = collect_snapshot(hermes_home=home, limit=5, tail_lines=5)

    assert snapshot["visibility"]["final_push_safe"] is True
    assert snapshot["cron"]["counts"] == {"enabled": 1}
    assert snapshot["kanban"]["counts"] == {"running": 1}
    rendered = render_markdown(snapshot)
    assert "ceomm_health" in rendered
    assert "Visible task" in rendered
    assert "plainsecretvalue" not in rendered
    assert "[REDACTED" in rendered


def test_write_snapshot_artifact_defaults_under_hermes_home(tmp_path):
    home = tmp_path / "hermes"
    home.mkdir()
    snapshot = collect_snapshot(hermes_home=home, limit=1, tail_lines=0)

    path = write_snapshot_artifact(snapshot)

    assert path == home / "ops" / "status" / "latest.md"
    assert path.exists()
    assert "Hermes Ops Control Plane Snapshot" in path.read_text(encoding="utf-8")


def test_ops_parser_supports_snapshot_defaults():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command")
    register_parser(subparsers)

    args = parser.parse_args([
        "ops",
        "snapshot",
        "--board",
        "hydra-infra",
        "--limit",
        "3",
        "--tail",
        "0",
        "--json",
    ])

    assert args.command == "ops"
    assert args.ops_command == "snapshot"
    assert args.board == "hydra-infra"
    assert args.limit == 3
    assert args.tail == 0
    assert args.json is True
    assert callable(args.func)
