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
    planner_messages,
    resolve_config,
)
from review_attribution.domain.plan import (
    explain_trace,
    plan_summary,
    run_plan,
    validate_plan,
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
DRAFT_KEYS = (
    "schema_version",
    "case_id",
    "title",
    "artifact_kind",
    "model_task",
    "input_sha256",
    "hard_fact_summary",
    "source_refs",
)


def now_text() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_refs(case: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"name": item["name"].strip(), "version": item["version"].strip()}
        for item in case["sources"]
    ]


def _fact_summary(facts: dict[str, Any]) -> dict[str, Any]:
    return {
        "reviews": facts["counts"]["reviews"],
        "valid": facts["counts"]["valid"],
        "negatives": facts["counts"]["negatives"],
        "aspects": facts["counts"]["aspects"],
        "systemic": facts["counts"]["systemic"],
    }


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Stage-A compatible draft: validated shell with hard facts and no model output."""
    validate_case(case)
    facts = build_facts(case)
    return {
        "schema_version": "0.2",
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "model_pending",
        "stage": "bootstrap",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": canonical_digest(case),
        "hard_fact_summary": _fact_summary(facts),
        "source_refs": _source_refs(case),
        "notice": (
            "阶段 A 仅完成输入校验与硬事实测算；"
            "差评归因、代表引用与改进清单必须由运行时模型生成并通过门禁。"
        ),
    }


def _final_payload(
    *,
    input_sha: str,
    facts_sha: str,
    original_output: dict[str, Any],
    current_output: dict[str, Any],
    edited: bool,
    gate_passed: bool,
    edit_log: list[dict[str, Any]],
    stage: str,
    plan: list[dict[str, Any]] | None,
    model_meta: dict[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "input": input_sha,
        "facts": facts_sha,
        "original": _digest(original_output),
        "output": _digest(current_output),
        "edited": edited,
        "gate": gate_passed,
        "edit_log": _digest(edit_log),
        "stage": stage,
        # The endpoint URL is runtime environment, not business content; its
        # integrity is covered separately by model_meta_sha256.
        "model_meta": _digest(
            {key: value for key, value in model_meta.items() if key != "base_url"}
        ),
    }
    if plan is not None:
        summary = plan_summary(plan)
        payload["plan"] = _digest(plan)
        payload["plan_summary"] = _digest(summary)
        payload["plan_explanation"] = _digest(explain_trace(plan))
    return payload


def _assemble(
    *,
    case: dict[str, Any],
    facts: dict[str, Any],
    original_output: dict[str, Any],
    current_output: dict[str, Any],
    report: dict[str, Any],
    stage: str,
    edited: bool,
    edit_log: list[dict[str, Any]],
    plan: list[dict[str, Any]] | None,
    model_meta: dict[str, Any],
    created_at: str | None = None,
) -> dict[str, Any]:
    input_sha = canonical_digest(case)
    facts_sha = _digest(facts)
    original_sha = _digest(original_output)
    current_sha = _digest(current_output)
    payload = _final_payload(
        input_sha=input_sha,
        facts_sha=facts_sha,
        original_output=original_output,
        current_output=current_output,
        edited=edited,
        gate_passed=bool(report["passed"]),
        edit_log=edit_log,
        stage=stage,
        plan=plan,
        model_meta=model_meta,
    )
    final_sha = _digest(payload)
    review: dict[str, Any] = {
        "schema_version": "0.2",
        "review_id": f"RA-{final_sha[:12].upper()}",
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "status": "validated",
        "stage": stage,
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": input_sha,
        "hard_facts_sha256": facts_sha,
        "hard_fact_summary": _fact_summary(facts),
        "original_output_sha256": original_sha,
        "model_output_sha256": original_sha,
        "edited_output_sha256": current_sha,
        "final_sha256": final_sha,
        "edited": edited,
        "edit_log": copy.deepcopy(edit_log),
        "created_at": created_at or now_text(),
        "updated_at": now_text(),
        "source_refs": _source_refs(case),
        "hard_facts": copy.deepcopy(facts),
        "original_output": copy.deepcopy(original_output),
        "model_output": copy.deepcopy(current_output),
        "gate": copy.deepcopy(report),
        "case": copy.deepcopy(case),
        "model_meta": copy.deepcopy(model_meta),
        "model_meta_sha256": _digest(model_meta),
    }
    if plan is not None:
        review["plan"] = copy.deepcopy(plan)
        review["plan_explanation"] = explain_trace(plan)
        review["plan_summary"] = plan_summary(plan)
    review["reason_tree_markdown"] = render_tree(review)
    return review


def run_review(
    case: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    validate_case(case)
    facts = build_facts(case)
    cfg = config if config is not None else resolve_config()
    output, requests = call_model(case, facts, config=cfg, transport=transport)
    report = check_output(output, facts)
    require_pass(report)
    return _assemble(
        case=case,
        facts=facts,
        original_output=output,
        current_output=output,
        report=report,
        stage="B",
        edited=False,
        edit_log=[],
        plan=None,
        model_meta={
            "base_url": cfg.base_url,
            "model": cfg.model,
            "http_requests": requests,
            "temperature": 0,
            "mode": "direct",
        },
    )


def planner_decider(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
):
    """Return (decide callback, mutable request counter) for the plan loop."""
    requests = [0]

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        cfg = config if config is not None else resolve_config()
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
    cfg = config if config is not None else resolve_config()
    source_refs = _source_refs(case)
    if decide is None:
        decide, _ = planner_decider(case, facts, config=cfg, transport=transport)
    output, trace = run_plan(facts, source_refs, decide)
    report = check_output(output, facts)
    require_pass(report)
    validate_plan(trace, output, facts, source_refs)
    return _assemble(
        case=case,
        facts=facts,
        original_output=output,
        current_output=output,
        report=report,
        stage="C",
        edited=False,
        edit_log=[],
        plan=trace,
        model_meta={
            "base_url": cfg.base_url,
            "model": cfg.model,
            "http_requests": len(trace),
            "temperature": 0,
            "mode": "tool-or-final",
        },
    )


def apply_edits(
    review: dict[str, Any], actions: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Only the improvement list may be edited; attribution and quotes stay model-owned."""
    if review.get("status") == "confirmed":
        raise ValueError("已确认的复核不可再改写")
    _verify_review(review)
    original = copy.deepcopy(review["original_output"])
    output = copy.deepcopy(review["model_output"])
    log = copy.deepcopy(review.get("edit_log") or [])
    before = copy.deepcopy(output.get("actions") or [])
    changed = False
    if actions is not None:
        if not isinstance(actions, list) or not all(isinstance(item, dict) for item in actions):
            raise ValueError("actions 必须是对象数组")
        after = [
            {
                "aspect_id": str(item.get("aspect_id", "")),
                "owner": str(item.get("owner", "")),
                "priority": str(item.get("priority", "")),
                "task": str(item.get("task", "")).strip(),
                "success_check": str(item.get("success_check", "")).strip(),
            }
            for item in actions
        ]
        output["actions"] = after
        if after != before:
            changed = True
            log.append({"field": "actions", "before": before, "after": after})
    if not changed and not review.get("edited"):
        return copy.deepcopy(review)
    report = check_output(output, review["hard_facts"])
    require_pass(report)
    return _assemble(
        case=review["case"],
        facts=review["hard_facts"],
        original_output=original,
        current_output=output,
        report=report,
        stage=review["stage"],
        edited=bool(review.get("edited")) or changed,
        edit_log=log,
        plan=review.get("plan"),
        model_meta=review["model_meta"],
        created_at=review.get("created_at"),
    )


def _verify_edit_log(
    original: dict[str, Any],
    current: dict[str, Any],
    log: list[dict[str, Any]],
) -> None:
    replayed = copy.deepcopy(original)
    for index, entry in enumerate(log):
        if not isinstance(entry, dict) or set(entry) != {"field", "before", "after"}:
            raise ValueError(f"edit_log[{index}] 键集或类型不符")
        if entry["field"] != "actions":
            raise ValueError(f"edit_log[{index}] 只允许编辑 actions")
        if not isinstance(entry["before"], list) or not isinstance(entry["after"], list):
            raise ValueError(f"edit_log[{index}] before/after 必须是数组")
        if replayed.get("actions") != entry["before"]:
            raise ValueError(f"edit_log[{index}] before 与重放当前稿不一致")
        replayed["actions"] = copy.deepcopy(entry["after"])
    if replayed != current:
        raise ValueError("按 edit_log 从原稿重放后与编辑终稿不一致")


def _verify_review(review: dict[str, Any]) -> None:
    """Recompute every persisted derivation; never trust labels alone."""
    if not isinstance(review, dict):
        raise ValueError("复核必须是对象")
    if review.get("status") not in {"validated", "confirmed"}:
        raise ValueError("复核状态非法")
    stage = review.get("stage")
    if stage not in {"B", "C"}:
        raise ValueError("阶段必须是 B 或 C")
    case = review.get("case")
    if not isinstance(case, dict):
        raise ValueError("复核缺少可信原始 case")
    validate_case(case)
    facts = build_facts(case)
    facts_sha = _digest(facts)
    if facts_sha != review.get("hard_facts_sha256"):
        raise ValueError("硬事实摘要与从 case 重建的结果不一致")
    if review.get("hard_facts") != facts:
        raise ValueError("硬事实正文与从 case 重建的结果不一致")
    if canonical_digest(case) != review.get("input_sha256"):
        raise ValueError("输入摘要与原始 case 不一致")

    draft = build_draft(case)
    for key in DRAFT_KEYS:
        if review.get(key) != draft.get(key):
            raise ValueError(f"复核字段与阶段 A 重建结果不一致：{key}")

    original = review.get("original_output")
    current = review.get("model_output")
    if not isinstance(original, dict) or not isinstance(current, dict):
        raise ValueError("复核缺少原模型稿或当前稿")
    original_sha = _digest(original)
    current_sha = _digest(current)
    if original_sha != review.get("original_output_sha256"):
        raise ValueError("原模型稿摘要不一致")
    if original_sha != review.get("model_output_sha256"):
        raise ValueError("model_output_sha256 必须保留原模型稿摘要")
    if current_sha != review.get("edited_output_sha256"):
        raise ValueError("编辑终稿摘要不一致")

    edited = review.get("edited")
    log = review.get("edit_log")
    if not isinstance(edited, bool) or not isinstance(log, list):
        raise ValueError("编辑标记或日志类型非法")
    if edited:
        if not log:
            raise ValueError("编辑终稿缺少 before/after 日志")
        _verify_edit_log(original, current, log)
    else:
        if log:
            raise ValueError("未编辑记录不应带编辑日志")
        if current != original:
            raise ValueError("未编辑记录的当前稿必须等于原模型稿")

    gate = check_output(current, facts)
    require_pass(gate)
    if review.get("gate") != gate:
        raise ValueError("门禁记录与重新计算结果不一致")

    trace = review.get("plan")
    if stage == "B":
        if trace is not None:
            raise ValueError("B 阶段不允许计划轨迹")
        if review.get("plan_summary") is not None or review.get("plan_explanation") is not None:
            raise ValueError("B 阶段不允许计划摘要或解释")
    else:
        if not isinstance(trace, list):
            raise ValueError("C 阶段必须有计划轨迹")
        validate_plan(trace, original, facts, review.get("source_refs") or [])
        if review.get("plan_summary") != plan_summary(trace):
            raise ValueError("计划摘要与轨迹重建结果不一致")
        if review.get("plan_explanation") != explain_trace(trace):
            raise ValueError("计划解释与轨迹重建结果不一致")

    meta = review.get("model_meta")
    if not isinstance(meta, dict):
        raise ValueError("缺少模型调用信息")
    if not isinstance(meta.get("base_url"), str) or not meta["base_url"].strip():
        raise ValueError("模型调用信息缺少 base_url")
    if not isinstance(meta.get("model"), str) or not meta["model"].strip():
        raise ValueError("模型调用信息缺少 model")
    if meta.get("temperature") != 0:
        raise ValueError("模型调用温度必须为 0")
    requests = meta.get("http_requests")
    if isinstance(requests, bool) or not isinstance(requests, int):
        raise ValueError("模型请求次数必须是整数")
    if stage == "B":
        if meta.get("mode") != "direct" or requests != 1:
            raise ValueError("B 阶段调用信息必须为 direct/1 次")
    else:
        if meta.get("mode") != "tool-or-final" or requests != len(trace):
            raise ValueError("C 阶段调用信息必须与轨迹步数一致")
    if _digest(meta) != review.get("model_meta_sha256"):
        raise ValueError("模型调用信息摘要不一致")

    payload = _final_payload(
        input_sha=review["input_sha256"],
        facts_sha=facts_sha,
        original_output=original,
        current_output=current,
        edited=edited,
        gate_passed=bool(gate["passed"]),
        edit_log=log,
        stage=stage,
        plan=trace if stage == "C" else None,
        model_meta=meta,
    )
    final_sha = _digest(payload)
    if final_sha != review.get("final_sha256"):
        raise ValueError("内容摘要与确认记录不一致，拒绝确认")
    if review.get("review_id") != f"RA-{final_sha[:12].upper()}":
        raise ValueError("复核编号与内容摘要不一致")
    expected_markdown = render_tree(review)
    if review.get("reason_tree_markdown") != expected_markdown:
        raise ValueError("Markdown 与当前复核内容不一致")
    if review.get("status") == "confirmed" and not review.get("confirmed_at"):
        raise ValueError("已确认记录缺少确认时间")


def confirm_review(review: dict[str, Any]) -> dict[str, Any]:
    _verify_review(review)
    if review.get("status") == "confirmed":
        return copy.deepcopy(review)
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