from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import datetime

from agentops_assessment.backend import database
from agentops_assessment.backend.safety import sanitize_value


def build_dashboard(conn: sqlite3.Connection) -> dict:
    task_count = conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"]
    run_count = conn.execute("SELECT COUNT(*) AS c FROM runs").fetchone()["c"]
    failed_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'failed'"
    ).fetchone()["c"]
    completed_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'completed'"
    ).fetchone()["c"]
    token_cost = conn.execute("SELECT COALESCE(SUM(token_cost), 0) AS c FROM runs").fetchone()[
        "c"
    ]
    events = conn.execute("SELECT tool_name FROM run_events WHERE tool_name IS NOT NULL").fetchall()
    tool_counts = Counter(row["tool_name"] for row in events)
    event_payloads = conn.execute(
        "SELECT tool_name, payload_json FROM run_events WHERE tool_name IS NOT NULL"
    ).fetchall()
    retry_counts: Counter[str] = Counter()
    for row in event_payloads:
        payload = database.decode_json(row["payload_json"], {})
        attempts = int(payload.get("attempts", 1) or 1)
        if attempts > 1:
            retry_counts[row["tool_name"]] += attempts - 1
    queued_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'queued'"
    ).fetchone()["c"]
    running_count = conn.execute(
        "SELECT COUNT(*) AS c FROM runs WHERE status = 'running'"
    ).fetchone()["c"]
    permission_denied_count = conn.execute(
        "SELECT COUNT(*) AS c FROM audit_logs WHERE decision = 'deny'"
    ).fetchone()["c"]
    recent_failure_rows = conn.execute(
        """
        SELECT id, task_id, error, finished_at, created_at
        FROM runs
        WHERE status = 'failed'
        ORDER BY COALESCE(finished_at, created_at) DESC
        LIMIT 5
        """
    ).fetchall()

    return {
        "task_count": task_count,
        "run_count": run_count,
        "completed_count": completed_count,
        "failed_count": failed_count,
        "failure_rate": failed_count / run_count if run_count else 0,
        "token_cost": token_cost,
        "average_run_seconds": _average_run_seconds(conn),
        "tool_call_counts": dict(tool_counts),
        "recent_failures": [
            sanitize_value(
                {
                    "run_id": row["id"],
                    "task_id": row["task_id"],
                    "error": row["error"],
                    "finished_at": row["finished_at"],
                }
            )
            for row in recent_failure_rows
        ],
        "queued_count": queued_count,
        "running_count": running_count,
        "permission_denied_count": permission_denied_count,
        "tool_retry_counts": dict(retry_counts),
        "generated_at": database.now_iso(),
    }


def _average_run_seconds(conn: sqlite3.Connection) -> float:
    rows = conn.execute(
        """
        SELECT started_at, finished_at
        FROM runs
        WHERE started_at IS NOT NULL AND finished_at IS NOT NULL
        """
    ).fetchall()
    if not rows:
        return 0
    durations = []
    for row in rows:
        started_at = datetime.fromisoformat(row["started_at"])
        finished_at = datetime.fromisoformat(row["finished_at"])
        durations.append(max(0.0, (finished_at - started_at).total_seconds()))
    return sum(durations) / len(durations) if durations else 0
