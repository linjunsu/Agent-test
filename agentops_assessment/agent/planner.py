from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from agentops_assessment.agent.fake_llm import FakeLLM


@dataclass(frozen=True)
class PlanStep:
    id: str
    tool_name: str
    description: str
    input_template: dict[str, Any] = field(default_factory=dict)


class Planner:
    def __init__(self, llm: FakeLLM | None = None) -> None:
        self.llm = llm or FakeLLM()

    def create_plan(self, prompt: str, context: dict[str, Any] | None = None) -> list[PlanStep]:
        self.llm.complete(prompt)
        sku = infer_sku(prompt)
        should_create_approval = infer_approval_write_intent(prompt)
        steps = [
            PlanStep(
                id="get_inventory",
                tool_name="erp.get_inventory",
                description="读取 ERP 库存数据。",
                input_template={"sku": sku},
            ),
            PlanStep(
                id="get_sales",
                tool_name="bi.get_sales",
                description="读取 BI 销售和预测数据。",
                input_template={"sku": sku},
            ),
            PlanStep(
                id="search_knowledge",
                tool_name="knowledge.search",
                description="检索库存异常处理规则。",
                input_template={"query": prompt, "top_k": 3},
            ),
            PlanStep(
                id="get_supplier_risk",
                tool_name="supplier.get_risk",
                description="查询供应商风险。",
                input_template={"supplier_id": "{{inventory.supplier_id}}"},
            ),
        ]
        if should_create_approval:
            steps.append(
                PlanStep(
                    id="create_approval_draft",
                    tool_name="oa.create_approval_draft",
                    description="创建 OA 补货审批草稿。",
                    input_template={"approval_type": "inventory_replenishment"},
                )
            )
        return steps


SKU_PATTERN = re.compile(r"\bSKU-[A-Za-z0-9_-]+\b", re.IGNORECASE)

ANALYSIS_ONLY_MARKERS = (
    "只分析",
    "仅分析",
    "不创建",
    "不要创建",
    "不要发起",
    "无需创建",
    "不提交",
    "不生成审批草稿",
    "不创建 oa",
    "不创建OA",
    "只返回文本",
)

APPROVAL_WRITE_MARKERS = (
    "创建审批草稿",
    "创建 oa 审批草稿",
    "创建OA审批草稿",
    "创建 OA",
    "创建OA",
    "发起OA",
    "提交审批",
    "提交审批单",
    "建立审批申请",
    "创建审批单",
    "生成审批草稿",
    "创建补货审批",
    "生成补货审批",
    "补货审批建议",
)


def infer_sku(prompt: str) -> str | None:
    match = SKU_PATTERN.search(prompt)
    return match.group(0) if match else None


def infer_approval_write_intent(prompt: str) -> bool:
    lowered = prompt.lower()
    if any(marker.lower() in lowered for marker in ANALYSIS_ONLY_MARKERS):
        return False
    if "建议文本" in prompt:
        return False
    return any(marker.lower() in lowered for marker in APPROVAL_WRITE_MARKERS)
