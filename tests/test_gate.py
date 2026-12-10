"""Seven gate families: each rule has a red case that must be rejected."""
from __future__ import annotations

import copy
from typing import Any

import pytest

from review_attribution.domain.facts import build_facts
from review_attribution.domain.gate import GateRejected, check_output, require_pass
from tests.fixture_model import build_output


def baseline(sample_case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    facts = build_facts(sample_case)
    return facts, build_output(facts)


def failure_names(report: dict[str, Any]) -> str:
    return " | ".join(report["failures"])


def test_baseline_passes_all_gates(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    report = check_output(output, facts)
    assert report["passed"] is True, failure_names(report)
    assert len(report["checks"]) >= 11
    require_pass(report)


def test_short_summary_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["summary"] = "差评太多。"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G1" in failure_names(report)


def test_missing_attribution_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["attributions"] = output["attributions"][:-1]
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G2" in failure_names(report)


def test_invented_aspect_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["attributions"][0]["aspect_id"] = "A-INVENTED"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G2" in failure_names(report)


def test_sporadic_issue_cannot_be_high(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    seal = next(item for item in output["attributions"] if item["aspect_id"] == "A-SEAL")
    seal["level"] = "高"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G3" in failure_names(report)


def test_systemic_issue_must_be_high(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["attributions"][0]["level"] = "中"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G3" in failure_names(report)


def test_quote_must_be_verbatim(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["quotes"][0]["text"] = "快递特别慢，用了半个月才送到我手上。"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G6" in failure_names(report)


def test_quote_from_positive_review_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["quotes"][0]["review_id"] = "R-009"
    output["quotes"][0]["text"] = "很好用，密封不错，推荐。"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G6" in failure_names(report)


def test_quote_aspect_mismatch_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["quotes"][0]["aspect_id"] = "A-SPEC"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G6" in failure_names(report)


def test_fabricated_number_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["attributions"][0]["root_cause"] += "同类问题本周期共 97 条。"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G4" in failure_names(report)


def test_systemic_action_must_be_p0(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    logistics = next(item for item in output["actions"] if item["aspect_id"] == "A-LOGISTICS")
    logistics["priority"] = "P1"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G5" in failure_names(report)


def test_every_aspect_needs_action(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["actions"] = [
        item for item in output["actions"] if item["aspect_id"] != "A-SPEC"
    ]
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G5" in failure_names(report)


def test_invalid_owner_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["actions"][0]["owner"] = "市场部"
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G1" in failure_names(report)


def test_forbidden_wording_rejected(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output["actions"][0]["task"] = (
        "针对物流时效，安排客服联系客户删差评，并给出补偿券换取追评，三天内完成全部回访。"
    )
    report = check_output(output, facts)
    assert report["passed"] is False
    assert "G7" in failure_names(report)


def test_rejected_report_is_raised(sample_case: dict[str, Any]) -> None:
    facts, output = baseline(sample_case)
    output = copy.deepcopy(output)
    output["summary"] = "太短。"
    report = check_output(output, facts)
    with pytest.raises(GateRejected) as excinfo:
        require_pass(report)
    assert excinfo.value.report["passed"] is False
