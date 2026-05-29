from __future__ import annotations

from agentops_assessment.agent.executor import Executor
from agentops_assessment.agent.planner import Planner, infer_sku
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database
from agentops_assessment.backend.safety import safe_error, sanitize_value
from agentops_assessment.backend.seed import fixtures_dir


def execute_run(run_id: str) -> None:
    with database.connect() as conn:
        database.init_db(conn)
        now = database.now_iso()
        row = conn.execute(
            """
            SELECT runs.*, tasks.title, tasks.prompt, tasks.created_by, users.permissions_json
            FROM runs
            JOIN tasks ON tasks.id = runs.task_id
            JOIN users ON users.id = runs.requested_by
            WHERE runs.id = ?
            """,
            (run_id,),
        ).fetchone()
        if not row:
            return
        conn.execute(
            "UPDATE runs SET status = ?, started_at = ? WHERE id = ?",
            ("running", now, run_id),
        )
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            ("running", now, row["task_id"]),
        )
        conn.commit()

        prompt = row["prompt"]
        sku = infer_sku(prompt)
        if not sku:
            _finish_failed(conn, run_id, row["task_id"], "未能从任务中识别 SKU。", prompt, 0, 0)
            return

        user_permissions = database.decode_json(row["permissions_json"], [])
        plan = Planner().create_plan(prompt)
        registry = ToolRegistry.with_default_clients(fixtures_dir(), retry_attempts=2)
        executor = Executor(registry)
        context = {
            "db_conn": conn,
            "run_id": run_id,
            "task_id": row["task_id"],
            "user_id": row["requested_by"],
            "user_permissions": user_permissions,
            "prompt": prompt,
            "sku": sku,
        }

        try:
            state = executor.execute(run_id, plan, context)
        except Exception as exc:
            tool_count = conn.execute(
                "SELECT COUNT(*) AS c FROM run_events WHERE run_id = ? AND type = 'tool.call'",
                (run_id,),
            ).fetchone()["c"]
            _finish_failed(
                conn,
                run_id,
                row["task_id"],
                safe_error(exc),
                prompt,
                int(tool_count),
                0,
            )
            return

        result = sanitize_value(state.result or {})
        token_cost = _estimate_token_cost(prompt, len(plan), len(result.get("citations", [])))
        finished_at = database.now_iso()
        conn.execute(
            """
            UPDATE runs
            SET status = ?, result_json = ?, error = NULL, token_cost = ?, finished_at = ?
            WHERE id = ?
            """,
            ("completed", database.encode_json(result), token_cost, finished_at, run_id),
        )
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            ("completed", finished_at, row["task_id"]),
        )
        conn.commit()


def _finish_failed(
    conn,
    run_id: str,
    task_id: str,
    error: str,
    prompt: str,
    tool_count: int,
    citation_count: int,
) -> None:
    finished_at = database.now_iso()
    conn.execute(
        """
        UPDATE runs
        SET status = ?, error = ?, token_cost = ?, finished_at = ?
        WHERE id = ?
        """,
        (
            "failed",
            safe_error(error),
            _estimate_token_cost(prompt, tool_count, citation_count),
            finished_at,
            run_id,
        ),
    )
    conn.execute(
        "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
        ("failed", finished_at, task_id),
    )
    conn.commit()


def _estimate_token_cost(prompt: str, tool_count: int, citation_count: int) -> int:
    return max(1, len(prompt) // 4 + tool_count * 25 + citation_count * 5)
