"""Hard facts: cleaning, polarity, aspect statistics, delivery correlation."""
from __future__ import annotations

import copy
from typing import Any

from review_attribution.domain.facts import build_facts


def test_cleaning_and_counts(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert facts["counts"] == {
        "reviews": 15,
        "valid": 12,
        "negatives": 9,
        "excluded": 3,
        "aspects": 5,
        "systemic": 2,
        "quotes_pool": 9,
    }
    reasons = {item["review_id"]: item["reasons"] for item in facts["quality"]["excluded"]}
    assert reasons["R-013"] == ["评论文本为空"]
    assert reasons["R-014"] == ["评论文本过短（少于 5 字）"]
    assert reasons["R-015"] == ["与 R-004 文本重复"]


def test_negation_suppresses_false_positive(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    review = next(item for item in facts["reviews"] if item["review_id"] == "R-011")
    assert review["aspects"] == ["A-SERVICE"]
    assert any(item.startswith("包装破损") for item in review["suppressed"])


def test_aspect_ranking_and_systemic(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert facts["top_aspects"] == [
        "A-LOGISTICS",
        "A-PACKAGING",
        "A-SEAL",
        "A-SERVICE",
        "A-SPEC",
    ]
    logistics = facts["aspects"][0]
    assert logistics["mentions"] == 3
    assert logistics["mention_rate_pct"] == 33.3
    assert logistics["impact"] == 6
    assert logistics["systemic"] is True
    assert logistics["impact_rank"] == 1
    seal = next(item for item in facts["aspects"] if item["aspect_id"] == "A-SEAL")
    assert seal["mentions"] == 2
    assert seal["systemic"] is False
    assert seal["level_floor"] == "中"
    spec = next(item for item in facts["aspects"] if item["aspect_id"] == "A-SPEC")
    assert spec["mentions"] == 1


def test_delivery_correlation_and_ratings(sample_case: dict[str, Any]) -> None:
    facts = build_facts(sample_case)
    assert facts["delivery"]["negatives_median_days"] == 4.0
    assert facts["delivery"]["logistics_median_days"] == 7.0
    assert facts["delivery"]["delta_days"] == 3.0
    assert facts["delivery"]["logistics_slower"] is True
    assert facts["ratings"]["negative_rate_pct"] == 75.0
    assert facts["ratings"]["avg"] == 2.5
    assert facts["ratings"]["distribution"] == {"1": 4, "2": 3, "3": 2, "4": 1, "5": 2}


def test_category_lexicon_override_changes_tags(sample_case: dict[str, Any]) -> None:
    case = copy.deepcopy(sample_case)
    case["facts"]["category_lexicon"] = {"A-SERVICE": ["忽悠"]}
    facts = build_facts(case)
    assert "A-SERVICE" not in facts["top_aspects"]
    assert facts["counts"]["aspects"] == 4
