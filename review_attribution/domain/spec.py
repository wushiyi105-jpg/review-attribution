"""Input specification, category lexicon and validation for review-attribution."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any

REQUIRED_FIELDS = ("case_id", "title", "context", "facts", "sources")
ARTIFACT_KIND = "差评原因树与改进清单"
MODEL_TASK = "对真实评论做语义归因、选择代表引用并提出改进任务"

NEGATIVE_THRESHOLD_DEFAULT = 3
MIN_TEXT_LENGTH = 5
SYSTEMIC_MIN_MENTIONS = 3
SYSTEMIC_MIN_RATE = 0.2

OWNERS = ("仓储", "物流", "客服", "质检", "运营", "采购")
LEVELS = ("高", "中", "低")
PRIORITIES = ("P0", "P1", "P2")

#: aspect id -> (中文标签, 默认关键词). 品类词典可由 facts.category_lexicon 覆盖。
DEFAULT_LEXICON: dict[str, tuple[str, tuple[str, ...]]] = {
    "A-LOGISTICS": (
        "物流时效",
        ("物流", "快递", "发货", "到货", "配送", "签收", "运输", "中转", "几天到"),
    ),
    "A-PACKAGING": (
        "包装破损",
        ("包装", "外箱", "破损", "压坏", "压扁", "破了", "碎了", "裂纹", "挤压", "盒子瘪"),
    ),
    "A-SEAL": ("密封性", ("密封", "盖不严", "盖不上", "漏水", "漏汤", "渗漏", "漏")),
    "A-QUALITY": ("做工质量", ("做工", "质量", "毛刺", "划痕", "掉漆", "变形", "开裂", "松动")),
    "A-SMELL": ("气味", ("异味", "塑料味", "刺鼻", "臭味", "味道大")),
    "A-SPEC": ("规格尺寸", ("尺寸", "规格", "容量", "装不下", "太小", "太大", "不符")),
    "A-SERVICE": ("客服售后", ("客服", "售后", "态度", "回复", "退款", "退货", "没人理")),
    "A-VALUE": ("性价比", ("性价比", "太贵", "不值", "降价", "价格高")),
}

NEGATION_CHARS = "不没无未别"


class CaseValidationError(ValueError):
    """Raised when an input case misses required facts or sources."""


def load_case(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} must be a non-empty string")
    return value.strip()


def _int(value: Any, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CaseValidationError(f"{field} must be an integer")
    if not minimum <= value <= maximum:
        raise CaseValidationError(f"{field} must be between {minimum} and {maximum}")
    return value


def validate_review(index: int, review: Any) -> None:
    prefix = f"facts.reviews[{index}]"
    if not isinstance(review, dict):
        raise CaseValidationError(f"{prefix} must be an object")
    _text(review.get("review_id"), f"{prefix}.review_id")
    _int(review.get("rating"), f"{prefix}.rating", 1, 5)
    if not isinstance(review.get("text"), str):
        raise CaseValidationError(f"{prefix}.text must be a string")
    _text(review.get("date"), f"{prefix}.date")
    _text(review.get("channel"), f"{prefix}.channel")
    days = review.get("logistics_days")
    if days is not None and not isinstance(days, bool) and not isinstance(days, int):
        raise CaseValidationError(f"{prefix}.logistics_days must be an integer")
    if isinstance(days, int) and days < 0:
        raise CaseValidationError(f"{prefix}.logistics_days must be non-negative")
    if "refunded" in review and not isinstance(review["refunded"], bool):
        raise CaseValidationError(f"{prefix}.refunded must be a boolean")


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_FIELDS:
        if field not in case:
            raise CaseValidationError(f"missing field: {field}")
    for field in ("case_id", "title", "context"):
        _text(case[field], field)
    facts = case["facts"]
    if not isinstance(facts, dict) or not facts:
        raise CaseValidationError("facts must be a non-empty object")
    store = facts.get("store")
    if not isinstance(store, dict):
        raise CaseValidationError("facts.store must be an object")
    _text(store.get("name"), "facts.store.name")
    _text(store.get("sku"), "facts.store.sku")
    _text(store.get("category"), "facts.store.category")
    threshold = facts.get("negative_threshold", NEGATIVE_THRESHOLD_DEFAULT)
    _int(threshold, "facts.negative_threshold", 1, 5)
    reviews = facts.get("reviews")
    if not isinstance(reviews, list) or not reviews:
        raise CaseValidationError("facts.reviews must be a non-empty array")
    seen: set[str] = set()
    for index, review in enumerate(reviews):
        validate_review(index, review)
        review_id = review["review_id"].strip()
        if review_id in seen:
            raise CaseValidationError(f"duplicate review_id: {review_id}")
        seen.add(review_id)
    lexicon = facts.get("category_lexicon")
    if lexicon is not None:
        if not isinstance(lexicon, dict) or not lexicon:
            raise CaseValidationError("facts.category_lexicon must be a non-empty object")
        for aspect_id, words in lexicon.items():
            if aspect_id not in DEFAULT_LEXICON:
                raise CaseValidationError(f"unknown aspect in lexicon: {aspect_id}")
            if not isinstance(words, list) or not words:
                raise CaseValidationError(f"lexicon {aspect_id} must be a non-empty array")
            for word in words:
                _text(word, f"facts.category_lexicon.{aspect_id}")
    sources = case["sources"]
    if not isinstance(sources, list) or not sources:
        raise CaseValidationError("sources must be a non-empty array")
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise CaseValidationError(f"sources[{index}] must be an object")
        _text(source.get("name"), f"sources[{index}].name")
        _text(source.get("version"), f"sources[{index}].version")


def normalize_text(value: str) -> str:
    """Normalize comment text: full-width to half-width, collapse whitespace."""
    text = unicodedata.normalize("NFKC", str(value))
    return " ".join(text.split())


def resolve_lexicon(facts: dict[str, Any]) -> dict[str, tuple[str, tuple[str, ...]]]:
    lexicon = {key: (label, list(words)) for key, (label, words) in DEFAULT_LEXICON.items()}
    for aspect_id, words in (facts.get("category_lexicon") or {}).items():
        label, _ = DEFAULT_LEXICON[aspect_id]
        lexicon[aspect_id] = (label, [word.strip() for word in words if word.strip()])
    return lexicon


def canonical_digest(case: dict[str, Any]) -> str:
    payload = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
