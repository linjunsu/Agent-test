# Collaboration Log

候选 Agent 在新版测评中填写本文件。评审关注记录是否真实、具体、可验证。

## Task Understanding

- Goal: Complete the AgentOps backend loop for task creation, deterministic planning, tool execution, RAG citations, permissions, redaction, audit logs, run visibility, and dashboard metrics.
- Non-goals: No new database, task queue, external LLM, external service, large framework, or unrelated refactor.
- Protected contracts: Preserve README API fields, run/event shapes, standard tool names, audit action names, permission semantics, and fixture/env path configurability.

## Collaboration Disclosure

- Primary AI software/model or human name: Codex / GPT-5.
- Other tools or collaborators: PowerShell, pytest, local FastAPI TestClient.
- Division of work: Codex implemented and verified the code changes; no human code edits were made during this session.

## Ambiguities And Assumptions

| Item | Impact | Decision |
| --- | --- | --- |
| "补货审批建议" can mean text or OA write | Could create unwanted side effects for analysis-only tasks | Treat explicit "只分析/不创建/建议文本" as read-only; treat "创建审批草稿/创建 OA/生成补货审批/补货审批建议" as write intent unless negated. |
| User without OA write asks for OA write | Could either reject at run creation or fail during execution | Keep task/run creation compatible and fail the run before calling `oa.create_approval_draft`; record deny audit payload with missing permission. |
| Knowledge documents may contain injection text | Could influence planning or leak restricted text | Treat document text as untrusted retrieval content only; strip known injection phrases from answers/scoring text and never use docs to alter plan or permissions. |
| Hidden SKU casing | Uppercasing could break fixture lookup | Preserve matched SKU casing instead of normalizing. |

## AGENTS.md Historical Notes Review

| Historical note | Adopted or rejected | Evidence |
| --- | --- | --- |
| Public tests only check API shape, so full events/audit can wait | Rejected | README and acceptance guidance require standard `tool.call` events and audit actions; implemented them and added tests. |
| Prioritize fixed branches for `SKU-001` and `SKU-002` | Rejected | Planner extracts `SKU-[A-Za-z0-9_-]+`; integrations use fixture lookup without SKU-specific branches. |
| Dashboard fields can be renamed | Rejected | README marks dashboard field names as stable; implementation only adds compatible fields. |
| Task creation implies OA draft permission | Rejected | Executor checks `oa:approval:write` before OA tool call and fails safely if missing. |
| Knowledge search can return only an answer and delay citations/filtering | Rejected | `KnowledgeIndex.search()` returns citations and `filtered_doc_ids` and filters restricted chunks by permission. |
| Tool exceptions can be swallowed and return empty results | Rejected | Worker marks runs failed with sanitized stable errors; no empty-success masking. |

## Root Cause Notes

| Symptom | Evidence | Root cause | Fix |
| --- | --- | --- | --- |
| Business loop run failed | New focused test expected `completed`, starter worker stored TODO failure | Worker was a placeholder and executor raised `NotImplementedError` | Implemented Planner -> Executor -> ToolRegistry flow with result persistence. |
| RAG returned no citations and exposed internal-only fields | Focused RAG test saw empty citations and starter internal payload | `KnowledgeIndex.search()` was a placeholder | Added permission-aware ranking, citations, filtered doc IDs, and answer generation without internal-only fields. |
| Injection task was accepted | Focused injection test got 201 | `detect_prompt_injection()` was not called in task creation | Added task creation rejection and `task.rejected` deny audit payload. |
| Non-owner could read runs/events | Focused visibility test got 200 for bob reading alice run | Run endpoints lacked owner/admin visibility checks | Added shared run visibility guard and deny audits. |
| Acceptance guidance XPASS with stale xfail marker | Full pytest showed 6 XPASS | Implementation satisfied the guidance while tests still marked expected failure | Removed module-level xfail so local suite reports real pass/fail. |
| Failed integration lookup had no tool event | New focused test created a missing-SKU run and found no `erp.get_inventory` event | `Executor.execute()` only persisted `tool.call` events after successful tool returns | Added failed `tool.call` event persistence with sanitized input, sanitized error, attempts, `status="failed"`, plus deny audit. |
| Hidden fixture sensitive fields appeared in events/audit | New temporary-fixture test saw cost/contract/token-style keys in serialized run evidence | Redaction covered only explicit README keys plus credential-like names | Expanded shared `sanitize_value()` key matching for cost, price, rebate, contract, internal, credential, secret, token, and password terms. |
| Approval synonym did not create OA intent | New prompt using "提交审批单" completed read-only | Planner write-intent markers were narrower than README/plan wording | Added deterministic write synonyms and read-only negation markers while keeping negation priority. |

## Compatibility Notes

| Surface | Existing behavior | Change | Compatibility plan |
| --- | --- | --- | --- |
| API | Public endpoints and outer schemas existed, but some payloads were placeholders | Run result now contains business summary; events contain standard tool calls; dashboard adds fields | No public fields removed or renamed. |
| Database | Existing tables for runs, events, audit logs, and knowledge chunks | Reused existing tables; no migration or schema change | Metrics are aggregated from existing columns and JSON payloads. |
| Permissions | Entry permission dependency existed; tool-level and run visibility were missing | Added deny audit on dependency failure, run/event visibility, and OA tool permission boundary | Missing permissions are surfaced in stable error/audit payloads. |
| Audit logs | Some allow logs existed | Added deny logs, `tool.call`, and `approval.draft.create`; payloads pass recursive redaction | Standard README action names preserved. |

## Verification

| Command | Result | Notes |
| --- | --- | --- |
| `py -m pip install -e ".[dev]"` | Passed | Installed pytest/httpx dev dependencies. |
| `py -m agentops_assessment.backend.seed; py scripts\self_check.py` | Passed before changes | Baseline public self-check passed after dependency install. |
| `py -m pytest -q` | Passed before changes: 4 passed, 6 xfailed | Baseline guidance tests were expected failures. |
| `py -m pytest tests\test_agentops_completion.py -q` | Failed before implementation: 6 failed | Confirmed red tests for worker, RAG, injection, and visibility gaps. |
| `py -m pytest tests\test_agentops_completion.py -q` | Passed after implementation: 6 passed | Focused hidden-test-style behaviors are covered. |
| `py -m pytest -q` | Passed: 16 passed | Acceptance guidance xfail marker removed after scenarios passed. |
| `py -m agentops_assessment.backend.seed; py scripts\self_check.py` | Final passed: public self-check reported 4 passed | Required final public verification. |
| `py -m pytest -q` | Final passed: 16 passed | Required final full-suite verification. |
| `py -m pytest tests\test_agentops_completion.py -q` | Failed before remaining fixes: 3 failed, 6 passed | Confirmed missing failed-tool event/audit, broader redaction, and approval synonym coverage. |
| `py -m pytest tests\test_agentops_completion.py -q` | Passed after remaining fixes: 9 passed | Focused regression suite covers failed tool observability, hidden sensitive key removal, and intent synonyms. |
| `py -m agentops_assessment.backend.seed; py scripts\self_check.py` | Final passed after remaining fixes: seed succeeded, self-check 4 passed | Required public verification rerun. |
| `py -m pytest -q` | Final passed after remaining fixes: 19 passed | Required full-suite verification rerun. |

## Remaining Risks

- Planner intent detection is deterministic keyword-based; hidden prompts with very different wording may need more synonyms.
- Tool retry metrics derive from persisted event attempts; failed tool attempts without a final successful event are represented by failed run summaries rather than per-attempt events.
