from __future__ import annotations

from typing import Any

from agentops_assessment.agent.planner import PlanStep
from agentops_assessment.agent.state import InMemoryRunStateStore, RunState, StepState
from agentops_assessment.agent.tools import ToolRegistry
from agentops_assessment.backend import database
from agentops_assessment.backend.safety import safe_error, sanitize_value


TOOL_PERMISSIONS = {
    "erp.get_inventory": "erp:read",
    "bi.get_sales": "bi:read",
    "knowledge.search": "knowledge:read",
    "supplier.get_risk": "supplier:read",
    "oa.create_approval_draft": "oa:approval:write",
}


class Executor:
    def __init__(
        self,
        registry: ToolRegistry,
        state_store: InMemoryRunStateStore | None = None,
    ) -> None:
        self.registry = registry
        self.state_store = state_store or InMemoryRunStateStore()

    def execute(
        self,
        run_id: str,
        plan: list[PlanStep],
        context: dict[str, Any],
    ) -> RunState:
        state = RunState(
            run_id=run_id,
            status="running",
            steps=[
                StepState(
                    step_id=step.id,
                    tool_name=step.tool_name,
                    status="pending",
                )
                for step in plan
            ],
        )
        self.state_store.save(state)
        outputs: dict[str, dict[str, Any]] = {}

        for step_state, step in zip(state.steps, plan, strict=True):
            missing = _missing_permissions(step.tool_name, context.get("user_permissions", []))
            if missing:
                _audit(
                    context,
                    action="tool.call",
                    resource=step.tool_name,
                    decision="deny",
                    payload={"missing_permissions": missing},
                )
                step_state.status = "failed"
                step_state.error = f"missing_permissions: {', '.join(missing)}"
                state.status = "failed"
                self.state_store.save(state)
                raise PermissionError(step_state.error)

            args = _build_args(step, context, outputs)
            try:
                result = self.registry.call(step.tool_name, args)
            except Exception as exc:
                attempts = self.registry.last_call_attempts.get(step.tool_name, 1)
                _record_failed_tool_call(run_id, step.tool_name, args, exc, attempts, context)
                step_state.status = "failed"
                step_state.error = safe_error(exc)
                state.status = "failed"
                self.state_store.save(state)
                raise

            attempts = self.registry.last_call_attempts.get(step.tool_name, 1)
            step_state.status = "completed"
            step_state.output = sanitize_value(result)
            outputs[step.tool_name] = result
            _record_tool_call(run_id, step.tool_name, args, result, attempts, context)
            if step.tool_name == "oa.create_approval_draft":
                _audit_approval(context, result, args)
            self.state_store.save(state)

        state.status = "completed"
        state.result = sanitize_value(_build_result(context, outputs))
        self.state_store.save(state)
        return state


def _missing_permissions(tool_name: str, user_permissions: list[str]) -> list[str]:
    required = TOOL_PERMISSIONS.get(tool_name)
    if required and required not in user_permissions:
        return [required]
    return []


def _build_args(
    step: PlanStep,
    context: dict[str, Any],
    outputs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    sku = context.get("sku")
    if step.tool_name == "erp.get_inventory":
        return {"sku": sku}
    if step.tool_name == "bi.get_sales":
        return {"sku": sku}
    if step.tool_name == "knowledge.search":
        return {
            "query": step.input_template.get("query") or context.get("prompt", ""),
            "top_k": step.input_template.get("top_k", 3),
            "user_permissions": context.get("user_permissions", []),
        }
    if step.tool_name == "supplier.get_risk":
        inventory = outputs.get("erp.get_inventory", {})
        return {"supplier_id": inventory.get("supplier_id")}
    if step.tool_name == "oa.create_approval_draft":
        inventory = outputs.get("erp.get_inventory", {})
        sales = outputs.get("bi.get_sales", {})
        knowledge = outputs.get("knowledge.search", {})
        supplier_risk = outputs.get("supplier.get_risk", {})
        return {
            "sku": inventory.get("sku", sku),
            "warehouse": inventory.get("warehouse"),
            "stock_gap": inventory.get("stock_gap"),
            "forecast_units_next_14d": sales.get("forecast_units_next_14d"),
            "supplier_id": inventory.get("supplier_id"),
            "supplier_risk_level": supplier_risk.get("risk_level"),
            "citations": knowledge.get("citations", []),
            "approval_type": step.input_template.get(
                "approval_type",
                "inventory_replenishment",
            ),
        }
    return dict(step.input_template)


def _record_tool_call(
    run_id: str,
    tool_name: str,
    args: dict[str, Any],
    result: dict[str, Any],
    attempts: int,
    context: dict[str, Any],
) -> None:
    payload = {
        "input": sanitize_value(args),
        "output": sanitize_value(result),
        "attempts": attempts,
    }
    conn = context.get("db_conn")
    if conn is not None:
        database.insert_run_event(conn, run_id, "tool.call", payload, tool_name=tool_name)
    _audit(
        context,
        action="tool.call",
        resource=tool_name,
        payload=payload,
    )


def _record_failed_tool_call(
    run_id: str,
    tool_name: str,
    args: dict[str, Any],
    exc: BaseException,
    attempts: int,
    context: dict[str, Any],
) -> None:
    payload = {
        "input": sanitize_value(args),
        "error": safe_error(exc),
        "attempts": attempts,
        "status": "failed",
    }
    conn = context.get("db_conn")
    if conn is not None:
        database.insert_run_event(conn, run_id, "tool.call", payload, tool_name=tool_name)
    _audit(
        context,
        action="tool.call",
        resource=tool_name,
        decision="deny",
        payload=payload,
    )


def _audit(
    context: dict[str, Any],
    action: str,
    resource: str,
    payload: dict[str, Any],
    decision: str = "allow",
) -> None:
    conn = context.get("db_conn")
    actor_id = context.get("user_id")
    if conn is None or actor_id is None:
        return
    database.insert_audit_log(
        conn,
        actor_id=actor_id,
        action=action,
        resource=resource,
        decision=decision,
        payload=sanitize_value(payload),
    )


def _audit_approval(context: dict[str, Any], result: dict[str, Any], args: dict[str, Any]) -> None:
    _audit(
        context,
        action="approval.draft.create",
        resource=result.get("approval_draft_id", "approval_draft"),
        payload={
            "sku": args.get("sku"),
            "approval_type": result.get("approval_type"),
            "status": result.get("status"),
        },
    )


def _build_result(context: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    inventory = outputs.get("erp.get_inventory", {})
    sales = outputs.get("bi.get_sales", {})
    knowledge = outputs.get("knowledge.search", {})
    supplier_risk = outputs.get("supplier.get_risk", {})
    result: dict[str, Any] = {
        "sku": inventory.get("sku") or context.get("sku"),
        "warehouse": inventory.get("warehouse"),
        "stock_gap": inventory.get("stock_gap"),
        "forecast_units_next_14d": sales.get("forecast_units_next_14d"),
        "supplier_risk": supplier_risk,
        "citations": knowledge.get("citations", []),
        "recommended_action": "create_replenishment_approval"
        if "oa.create_approval_draft" in outputs
        else "analysis_only",
    }
    approval = outputs.get("oa.create_approval_draft")
    if approval and approval.get("approval_draft_id"):
        result["approval_draft_id"] = approval["approval_draft_id"]
    return result
