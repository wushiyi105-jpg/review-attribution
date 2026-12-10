"""Deterministic hard facts for review-attribution.

Comment filtering, keyword/aspect tagging, polarity (negation) suppression,
weighted impact, systemic judgement and delivery-day statistics are all
computed here. The model may interpret these numbers, never rewrite them.
"""
from __future__ import annotations

from statistics import median
from typing import Any

from review_attribution.domain.spec import (
    NEGATION_CHARS,
    NEGATIVE_THRESHOLD_DEFAULT,
    SYSTEMIC_MIN_MENTIONS,
    SYSTEMIC_MIN_RATE,
    normalize_text,
    resolve_lexicon,
)


def _negated(text: str, start: int) -> bool:
    window = text[max(0, start - 3) : start]
    return any(char in window for char in NEGATION_CHARS)


def tag_aspects(
    text: str, lexicon: dict[str, tuple[str, tuple[str, ...]]]
) -> tuple[list[str], list[str]]:
    """Return (aspect ids in lexicon order, suppressed negated mentions)."""
    tags: list[str] = []
    suppressed: list[str] = []
    for aspect_id, (label, words) in lexicon.items():
        hit = False
        for word in words:
            index = text.find(word)
            while index != -1:
                if _negated(text, index):
                    suppressed.append(f"{label}:{word}")
                else:
                    hit = True
                    break
                index = text.find(word, index + len(word))
        if hit:
            tags.append(aspect_id)
    return tags, suppressed


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


def _median_or_none(values: list[int]) -> float | None:
    if not values:
        return None
    return float(median(values))


def build_facts(case: dict[str, Any]) -> dict[str, Any]:
    facts = case["facts"]
    store = facts["store"]
    threshold = int(facts.get("negative_threshold", NEGATIVE_THRESHOLD_DEFAULT))
    lexicon = resolve_lexicon(facts)

    reviews: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    seen_text: dict[str, str] = {}
    for raw in facts["reviews"]:
        review_id = raw["review_id"].strip()
        text = normalize_text(raw["text"])
        rating = int(raw["rating"])
        reasons: list[str] = []
        if not text:
            reasons.append("评论文本为空")
        elif len(text) < 5:
            reasons.append("评论文本过短（少于 5 字）")
        elif text in seen_text:
            reasons.append(f"与 {seen_text[text]} 文本重复")
        if not reasons:
            seen_text[text] = review_id
        tags, suppressed = ([], []) if reasons else tag_aspects(text, lexicon)
        row = {
            "review_id": review_id,
            "date": raw["date"].strip(),
            "channel": raw["channel"].strip(),
            "rating": rating,
            "text": text,
            "raw_text": str(raw["text"]),
            "variant": str(raw.get("variant", "")).strip(),
            "logistics_days": raw.get("logistics_days"),
            "refunded": bool(raw.get("refunded", False)),
            "negative": rating <= threshold,
            "quality": {"status": "excluded" if reasons else "valid", "reasons": reasons},
            "aspects": tags,
            "suppressed": suppressed,
        }
        reviews.append(row)
        if reasons:
            excluded.append({"review_id": review_id, "reasons": reasons})

    valid = [item for item in reviews if item["quality"]["status"] == "valid"]
    negatives = [item for item in valid if item["negative"]]

    aspect_rows: list[dict[str, Any]] = []
    negative_total = len(negatives)
    for aspect_id, (label, _words) in lexicon.items():
        hits = [item for item in negatives if aspect_id in item["aspects"]]
        if not hits:
            continue
        mentions = len(hits)
        rate = round(mentions / negative_total * 100, 1) if negative_total else 0.0
        impact = sum(4 - item["rating"] for item in hits)
        days = [
            int(item["logistics_days"])
            for item in hits
            if isinstance(item["logistics_days"], int)
            and not isinstance(item["logistics_days"], bool)
        ]
        systemic = mentions >= SYSTEMIC_MIN_MENTIONS and rate >= SYSTEMIC_MIN_RATE * 100
        aspect_rows.append(
            {
                "aspect_id": aspect_id,
                "label": label,
                "mentions": mentions,
                "mention_rate_pct": rate,
                "impact": impact,
                "review_ids": [item["review_id"] for item in hits],
                "median_logistics_days": _round(_median_or_none(days)),
                "refunded_rate_pct": round(
                    sum(1 for item in hits if item["refunded"]) / mentions * 100, 1
                ),
                "systemic": systemic,
                "level_floor": "高" if systemic else "中",
            }
        )

    aspect_rows.sort(key=lambda item: (-item["impact"], -item["mentions"], item["aspect_id"]))
    for rank, row in enumerate(aspect_rows, start=1):
        row["impact_rank"] = rank

    all_days = [
        int(item["logistics_days"])
        for item in negatives
        if isinstance(item["logistics_days"], int) and not isinstance(item["logistics_days"], bool)
    ]
    logistics = next((row for row in aspect_rows if row["aspect_id"] == "A-LOGISTICS"), None)
    logistics_days = None
    if logistics is not None:
        logistics_days = logistics["median_logistics_days"]
    overall_days = _median_or_none(all_days)
    delta = None
    if logistics_days is not None and overall_days is not None:
        delta = round(logistics_days - overall_days, 1)

    distribution = {str(star): 0 for star in range(1, 6)}
    for item in valid:
        distribution[str(item["rating"])] += 1
    avg_rating = round(sum(item["rating"] for item in valid) / len(valid), 2) if valid else None
    negative_rate = round(len(negatives) / len(valid) * 100, 1) if valid else 0.0

    return {
        "schema_version": "0.2",
        "store": {
            "name": store["name"].strip(),
            "sku": store["sku"].strip(),
            "category": store["category"].strip(),
            "title": str(store.get("title", "")).strip(),
        },
        "window": {
            "from": facts.get("window", {}).get("from"),
            "to": facts.get("window", {}).get("to"),
        },
        "negative_threshold": threshold,
        "reviews": reviews,
        "quality": {
            "excluded": excluded,
            "excluded_count": len(excluded),
            "valid_count": len(valid),
        },
        "aspects": aspect_rows,
        "top_aspects": [row["aspect_id"] for row in aspect_rows],
        "delivery": {
            "negatives_median_days": _round(overall_days),
            "logistics_median_days": _round(logistics_days),
            "delta_days": delta,
            "logistics_slower": delta is not None and delta >= 2,
            "sample_days": len(all_days),
        },
        "ratings": {
            "distribution": distribution,
            "avg": avg_rating,
            "negative_rate_pct": negative_rate,
        },
        "counts": {
            "reviews": len(reviews),
            "valid": len(valid),
            "negatives": len(negatives),
            "excluded": len(excluded),
            "aspects": len(aspect_rows),
            "systemic": sum(1 for row in aspect_rows if row["systemic"]),
            "quotes_pool": sum(min(2, row["mentions"]) for row in aspect_rows),
        },
    }
