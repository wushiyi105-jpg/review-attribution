"""RA-R1 hardening: rebuild from case, strict trace and immutable edit provenance."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from review_attribution.domain.engine import apply_edits, confirm_review, run_agent_review
from review_attribution.domain.facts import build_facts
from review_attribution.domain.model import ModelConfig
from tests.fixture_model import build_output


def config() -> ModelConfig:
    return ModelConfig(base_url="http://127.0.0.1:9/v1", model="synthetic", api_key="", timeout=1)


def make_agent(case: dict[str, Any], *, failure: bool = False) -> dict[str, Any]:
    facts = build_facts(case)
    output = build_output(facts)

    def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if state["step"] == 1:
            if failure:
                return {
                    "action": "tool",
                    "tool": "aspect_detail",
                    "args": {"aspect_id": "A-NOT-EXIST"},
                    "reason": "先触发一次明确的工具失败",
                }
            return {
                "action": "tool",
                "tool": "review_overview",
                "args": {},
                "reason": "先核对总览",
            }
        if failure and state["step"] == 2:
            return {
                "action": "tool",
                "tool": "review_overview",
                "args": {},
                "reason": "失败后改用总览恢复",
            }
        return {"action": "final", "output": output, "reason": "证据已足够"}

    return run_agent_review(case, decide=decide, config=config())


def test_confirm_rebuilds_case_facts_and_trace(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    confirmed = confirm_review(review)
    assert confirmed["status"] == "confirmed"
    assert confirm_review(confirmed)["confirmed_at"] == confirmed["confirmed_at"]


def test_confirm_rejects_missing_case(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review.pop("case")
    with pytest.raises(ValueError, match="原始 case"):
        confirm_review(review)


def test_confirm_rejects_changed_case_facts(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["case"]["facts"]["negative_threshold"] = 2
    with pytest.raises(ValueError, match="硬事实|输入摘要"):
        confirm_review(review)


def test_confirm_rejects_changed_hard_facts(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["hard_facts"]["counts"]["negatives"] = 99
    with pytest.raises(ValueError, match="硬事实"):
        confirm_review(review)


def test_confirm_rejects_missing_plan_in_stage_c(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["plan"] = None
    with pytest.raises(ValueError, match="必须有计划"):
        confirm_review(review)


def test_confirm_rejects_plan_final_not_bound_to_original(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["plan"][-1]["output"]["summary"] = "被替换的收口" + "字" * 100
    with pytest.raises(ValueError):
        confirm_review(review)


def test_confirm_rejects_changed_original_output(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["original_output"]["summary"] = "被改过的原稿" + "啊" * 100
    with pytest.raises(ValueError, match="原模型稿摘要"):
        confirm_review(review)


def test_confirm_rejects_unlogged_edit(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["model_output"]["actions"][0]["task"] += "（绕过日志）"
    with pytest.raises(ValueError, match="摘要|当前稿"):
        confirm_review(review)


def test_confirm_rejects_tampered_edit_log(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    actions = copy.deepcopy(review["model_output"]["actions"])
    actions[0]["task"] += "（合法编辑）"
    edited = apply_edits(review, actions=actions)
    edited["edit_log"][0]["before"][0]["task"] = "被改过的 before"
    with pytest.raises(ValueError, match="before"):
        confirm_review(edited)


def test_legal_edit_keeps_original_and_confirm_succeeds(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    original = copy.deepcopy(review["original_output"])
    actions = copy.deepcopy(review["model_output"]["actions"])
    actions[0]["task"] += "（合法编辑）"
    edited = apply_edits(review, actions=actions)
    assert edited["edited"] is True
    assert edited["original_output"] == original
    assert edited["model_output_sha256"] == review["original_output_sha256"]
    assert edited["edited_output_sha256"] != edited["original_output_sha256"]
    assert len(edited["edit_log"]) == 1
    assert edited["review_id"] != review["review_id"]
    confirmed = confirm_review(edited)
    assert confirmed["status"] == "confirmed"
    assert confirmed["original_output"] == original


def test_confirmed_content_cannot_change(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    confirmed = confirm_review(review)
    confirmed["model_output"]["actions"][0]["task"] += "（确认后篡改）"
    with pytest.raises(ValueError):
        confirm_review(confirmed)


def test_failed_tool_must_reproduce_same_error(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case, failure=True)
    assert review["plan"][0]["ok"] is False
    review["plan"][0]["error"] = "ToolArgumentError: different"
    with pytest.raises(ValueError, match="error mismatch"):
        confirm_review(review)


def test_markdown_is_verified(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    review["reason_tree_markdown"] = review["reason_tree_markdown"].replace(
        "差评原因树与改进清单", "被改过的卡片"
    )
    with pytest.raises(ValueError, match="Markdown"):
        confirm_review(review)


def test_edited_review_roundtrips_through_json(sample_case: dict[str, Any]) -> None:
    review = make_agent(sample_case)
    actions = copy.deepcopy(review["model_output"]["actions"])
    actions[0]["task"] += "（序列化编辑）"
    edited = apply_edits(review, actions=actions)
    restored = json.loads(json.dumps(edited, ensure_ascii=False))
    assert confirm_review(restored)["status"] == "confirmed"