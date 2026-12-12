"""Orchestration for review-attribution: intake → hard facts → model → gates → tree."""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from review_attribution.domain.facts import build_facts
from review_attribution.domain.gate import GateRejected, check_output, require_pass
from review_attribution.domain.model import (
    ModelConfig,
    Transport,
    call_model,
    chat_json,
    config_from_env,
    planner_messages,
)
from review_attribution.domain.plan import (
    explain_trace,
    plan_summary,
    replay_tools,
    run_plan,
)
from review_attribution.domain.render import render_tree
from review_attribution.domain.spec import (
    ARTIFACT_KIND,
    MODEL_TASK,
    CaseValidationError,
    canonical_digest,
    load_case,
    validate_case,
)

CST = timezone(timedelta(hours=8))


def now_text() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Stage-A compatible draft: validated shell with hard facts and no model output."""
    validate_case(case)
    facts = build_facts(case)
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": {
            "reviews": facts["counts"]["reviews"],
            "valid": facts["counts"]["valid"],
            "negatives": facts["counts"]["negatives"],
            "aspects": facts["counts"]["aspects"],
            "systemic": facts["counts"]["systemic"],
        },
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "notice": (
            "阶段 A 仅完成输入校验与硬事实测算；"
            "差评归因、代表引用与改进清单必须由运行时模型生成并通过门禁。"
        ),
    }


def _assemble(
    case: dict[str, Any],
    facts: dict[str, Any],
    output: dict[str, Any],
    report: dict[str, Any],
    edited: bool,
    plan: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    facts_sha = _digest(facts)
    model_sha = _digest(output)
    payload: dict[str, Any] = {
        "input": input_sha,
        "facts": facts_sha,
        "output": model_sha,
        "edited": edited,
        "gate": report["passed"],
    }
    if plan is not None:
        payload["plan"] = _digest(plan)
    final_sha = _digest(payload)
    review = {
        "schema_version": "0.2",
        "review_id": f"RA-{final_sha[:12].upper()}",
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "validated",
        "stage": "B",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": input_sha,
        "hard_facts_sha256": facts_sha,
        "model_output_sha256": model_sha,
        "final_sha256": final_sha,
        "edited": edited,
        "created_at": now_text(),
        "source_refs": [
            {"name": item["name"].strip(), "version": item["version"].strip()}
            for item in case["sources"]
        ],
        "hard_facts": facts,
        "model_output": output,
        "gate": report,
    }
    review["reason_tree_markdown"] = render_tree(review)
    return review


def run_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else config_from_env()
    output, requests = call_model(case, facts, config=cfg, transport=transport)
    report = check_output(output, facts)
    require_pass(report)
    review = _assemble(case, facts, output, report, edited=False)
    review["model_meta"] = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": requests,
        "temperature": 0,
    }
    return review


def planner_decider(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
):
    """Return (decide callback, mutable request counter) for the plan loop."""
    requests = [0]

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        cfg = config if config is not None else config_from_env()
        decision = chat_json(
            planner_messages(case, facts, state, trace), config=cfg, transport=transport
        )
        requests[0] += 1
        return decision

    return decide, requests


def run_agent_review(
    case: dict[str, Any],
    decide=None,
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Planner loop: inspect evidence, then emit the gated reason tree."""
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else config_from_env()
    source_refs = [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]
    requests = [0]
    if decide is None:
        decide, requests = planner_decider(case, facts, config=cfg, transport=transport)
    output, trace = run_plan(facts, source_refs, decide)
    report = check_output(output, facts)
    require_pass(report)
    review = _assemble(case, facts, output, report, edited=False, plan=trace)
    review["stage"] = "C"
    review["plan"] = trace
    review["plan_explanation"] = explain_trace(trace)
    review["plan_summary"] = plan_summary(trace)
    review["model_meta"] = {
        "base_url": cfg.base_url,
        "model": cfg.model,
        "http_requests": requests[0],
        "temperature": 0,
        "mode": "tool-or-final",
    }
    return review


def apply_edits(
    review: dict[str, Any], actions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Only the improvement list may be edited; attribution and quotes stay model-owned."""
    if review.get("status") == "confirmed":
        raise ValueError("已确认的复核不可再改写")
    output = copy.deepcopy(review["model_output"])
    if actions is not None:
        if not isinstance(actions, list) or not all(isinstance(item, dict) for item in actions):
            raise ValueError("actions 必须是对象数组")
        output["actions"] = [
            {
                "aspect_id": str(item.get("aspect_id", "")),
                "owner": str(item.get("owner", "")),
                "priority": str(item.get("priority", "")),
                "task": str(item.get("task", "")).strip(),
                "success_check": str(item.get("success_check", "")).strip(),
            }
            for item in actions
        ]
    report = check_output(output, review["hard_facts"])
    require_pass(report)
    edited = {
        **review,
        "status": "validated",
        "edited": True,
        "model_output": output,
        "gate": report,
        "updated_at": now_text(),
    }
    model_sha = _digest(output)
    payload: dict[str, Any] = {
        "input": edited["input_sha256"],
        "facts": edited["hard_facts_sha256"],
        "output": model_sha,
        "edited": True,
        "gate": True,
    }
    if edited.get("plan") is not None:
        payload["plan"] = _digest(edited["plan"])
    final_sha = _digest(payload)
    edited["final_sha256"] = final_sha
    edited["model_output_sha256"] = model_sha
    edited["review_id"] = f"RA-{final_sha[:12].upper()}"
    edited["reason_tree_markdown"] = render_tree(edited)
    return edited


def confirm_review(review: dict[str, Any]) -> dict[str, Any]:
    if review.get("status") == "confirmed":
        return review
    trace = review.get("plan")
    if trace is not None:
        replay_tools(review["hard_facts"], review.get("source_refs", []), trace)
        require_pass(check_output(review["model_output"], review["hard_facts"]))
    payload: dict[str, Any] = {
        "input": review["input_sha256"],
        "facts": review["hard_facts_sha256"],
        "output": _digest(review["model_output"]),
        "edited": bool(review.get("edited")),
        "gate": bool(review["gate"]["passed"]),
    }
    if trace is not None:
        payload["plan"] = _digest(trace)
    recomputed = _digest(payload)
    if recomputed != review["final_sha256"]:
        raise ValueError("内容摘要与确认记录不一致，拒绝确认")
    confirmed = copy.deepcopy(review)
    confirmed["status"] = "confirmed"
    confirmed["confirmed_at"] = now_text()
    confirmed["reason_tree_markdown"] = render_tree(confirmed)
    return confirmed


__all__ = [
    "CaseValidationError",
    "GateRejected",
    "apply_edits",
    "build_draft",
    "confirm_review",
    "load_case",
    "now_text",
    "planner_decider",
    "run_agent_review",
    "run_review",
]
