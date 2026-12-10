"""Seven gate families that every model answer must pass for review-attribution."""
from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from review_attribution.domain.spec import LEVELS, OWNERS, PRIORITIES, normalize_text

SUMMARY_MIN, SUMMARY_MAX = 80, 500
DIGITS = re.compile(r"\d+(?:\.\d+)?")
REVIEW_TOKEN = re.compile(r"R-\d+")
FORBIDDEN = (
    "删差评",
    "返现",
    "刷单",
    "水军",
    "刷好评",
    "威胁",
    "骚扰",
    "人肉",
    "曝光个人信息",
    "百分百",
    "100%",
    "保证解决",
    "绝对满意",
)


class GateRejected(ValueError):
    """Raised when the model answer violates a gate; carries the full report."""

    def __init__(self, report: dict[str, Any]) -> None:
        super().__init__("; ".join(report["failures"]))
        self.report = report


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _walk_numbers(node: Any, bucket: set[Decimal]) -> None:
    if isinstance(node, bool):
        return
    if isinstance(node, (int, float)):
        bucket.add(Decimal(str(node)).normalize())
    elif isinstance(node, str):
        normalized = unicodedata.normalize("NFKC", node).replace(",", "")
        for token in DIGITS.findall(normalized):
            try:
                bucket.add(Decimal(token).normalize())
            except InvalidOperation:
                continue
    elif isinstance(node, dict):
        for key, value in node.items():
            _walk_numbers(key, bucket)
            _walk_numbers(value, bucket)
    elif isinstance(node, (list, tuple)):
        for item in node:
            _walk_numbers(item, bucket)


def numbers_in(text: str) -> list[Decimal]:
    normalized = unicodedata.normalize("NFKC", text).replace(",", "")
    values: list[Decimal] = []
    for token in DIGITS.findall(normalized):
        try:
            values.append(Decimal(token).normalize())
        except InvalidOperation:
            continue
    return values


def _report(checks: list[dict[str, Any]]) -> dict[str, Any]:
    failures = [
        f"{item['rule']} {item['name']}: {item['detail']}" for item in checks if not item["passed"]
    ]
    return {"passed": not failures, "checks": checks, "failures": failures}


def check_output(output: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def record(rule: str, name: str, passed: bool, detail: str) -> None:
        checks.append({"rule": rule, "name": name, "passed": passed, "detail": detail})

    aspects = {row["aspect_id"]: row for row in facts["aspects"]}
    top_aspects = list(facts["top_aspects"])
    reviews = {item["review_id"]: item for item in facts["reviews"]}

    summary = _text(output.get("summary")).strip()
    record(
        "G1",
        "summary 长度",
        SUMMARY_MIN <= len(summary) <= SUMMARY_MAX,
        f"summary 长度 {len(summary)}，要求 {SUMMARY_MIN}-{SUMMARY_MAX}",
    )

    attributions = output.get("attributions")
    quotes = output.get("quotes")
    actions = output.get("actions")
    record(
        "G1",
        "attributions 为非空数组",
        isinstance(attributions, list) and bool(attributions),
        f"attributions 类型 {type(attributions).__name__}",
    )
    record(
        "G1",
        "quotes 为非空数组",
        isinstance(quotes, list) and bool(quotes),
        f"quotes 类型 {type(quotes).__name__}",
    )
    record(
        "G1",
        "actions 为非空数组",
        isinstance(actions, list) and bool(actions),
        f"actions 类型 {type(actions).__name__}",
    )
    if not (
        isinstance(attributions, list)
        and isinstance(quotes, list)
        and isinstance(actions, list)
    ):
        return _report(checks)

    shape_errors: list[str] = []
    for index, item in enumerate(attributions):
        if not isinstance(item, dict):
            shape_errors.append(f"attributions[{index}] 不是对象")
            continue
        if set(item) != {"aspect_id", "level", "root_cause", "evidence_note"}:
            shape_errors.append(f"attributions[{index}] 键集不符：{sorted(item)}")
            continue
        if not 40 <= len(_text(item["root_cause"]).strip()) <= 260:
            shape_errors.append(f"{item['aspect_id']} root_cause 长度不在 40-260")
        if not 30 <= len(_text(item["evidence_note"]).strip()) <= 200:
            shape_errors.append(f"{item['aspect_id']} evidence_note 长度不在 30-200")
    record("G1", "attributions 键集与长度", not shape_errors, "; ".join(shape_errors) or "合规")

    quote_errors: list[str] = []
    for index, item in enumerate(quotes):
        if not isinstance(item, dict):
            quote_errors.append(f"quotes[{index}] 不是对象")
            continue
        if set(item) != {"aspect_id", "review_id", "text", "why"}:
            quote_errors.append(f"quotes[{index}] 键集不符：{sorted(item)}")
            continue
        if not 8 <= len(_text(item["text"]).strip()) <= 120:
            quote_errors.append(f"quotes[{index}] text 长度不在 8-120")
        if not 20 <= len(_text(item["why"]).strip()) <= 140:
            quote_errors.append(f"quotes[{index}] why 长度不在 20-140")
    record("G1", "quotes 键集与长度", not quote_errors, "; ".join(quote_errors) or "合规")

    action_errors: list[str] = []
    for index, item in enumerate(actions):
        if not isinstance(item, dict):
            action_errors.append(f"actions[{index}] 不是对象")
            continue
        if set(item) != {"aspect_id", "owner", "priority", "task", "success_check"}:
            action_errors.append(f"actions[{index}] 键集不符：{sorted(item)}")
            continue
        if item["owner"] not in OWNERS:
            action_errors.append(f"actions[{index}] 责任方非法：{item['owner']}")
        if item["priority"] not in PRIORITIES:
            action_errors.append(f"actions[{index}] 优先级非法：{item['priority']}")
        if not 20 <= len(_text(item["task"]).strip()) <= 200:
            action_errors.append(f"actions[{index}] task 长度不在 20-200")
        if not 15 <= len(_text(item["success_check"]).strip()) <= 160:
            action_errors.append(f"actions[{index}] success_check 长度不在 15-160")
    record("G1", "actions 键集与字段", not action_errors, "; ".join(action_errors) or "合规")
    if shape_errors or quote_errors or action_errors:
        return _report(checks)

    attributed = [item["aspect_id"] for item in attributions]
    coverage_errors: list[str] = []
    if sorted(attributed) != sorted(top_aspects) or len(set(attributed)) != len(attributed):
        coverage_errors.append(f"归因维度 {sorted(attributed)}；程序维度 {sorted(top_aspects)}")
    for item in attributions:
        if item["aspect_id"] in aspects and item["level"] not in LEVELS:
            coverage_errors.append(f"{item['aspect_id']} level 非法：{item['level']}")
    record(
        "G2",
        "归因维度一一对应",
        not coverage_errors,
        "; ".join(coverage_errors) or "维度完全对应",
    )

    quote_by_aspect: dict[str, int] = {}
    quote_ground_errors: list[str] = []
    for item in quotes:
        aspect_id = item["aspect_id"]
        review_id = item["review_id"]
        if aspect_id not in aspects:
            quote_ground_errors.append(f"引用维度不存在：{aspect_id}")
            continue
        quote_by_aspect[aspect_id] = quote_by_aspect.get(aspect_id, 0) + 1
        review = reviews.get(review_id)
        if review is None:
            quote_ground_errors.append(f"{aspect_id} 引用不存在的评论 {review_id}")
            continue
        if not review["negative"] or review["quality"]["status"] != "valid":
            quote_ground_errors.append(f"{review_id} 不是有效差评，不能作为差评引用")
            continue
        if aspect_id not in review["aspects"]:
            quote_ground_errors.append(f"{review_id} 并未命中 {aspect_id}，引用与维度不符")
            continue
        quote_text = normalize_text(item["text"]).strip()
        if quote_text not in normalize_text(review["text"]):
            quote_ground_errors.append(f"{review_id} 的引用不是原文逐字片段")
            continue
        review_numbers: set[Decimal] = set()
        _walk_numbers(review, review_numbers)
        foreign = [str(number) for number in numbers_in(quote_text) if number not in review_numbers]
        if foreign:
            quote_ground_errors.append(f"{review_id} 引用里出现不属于该评论的数字 {foreign}")
    record(
        "G6",
        "引用逐字且归属正确",
        not quote_ground_errors,
        "; ".join(quote_ground_errors) or "引用合规",
    )

    quote_cover_errors: list[str] = []
    for aspect_id in top_aspects:
        count = quote_by_aspect.get(aspect_id, 0)
        if not 1 <= count <= 2:
            quote_cover_errors.append(f"{aspect_id} 引用 {count} 条，要求 1-2 条")
    record(
        "G2",
        "每个维度均有代表引用",
        not quote_cover_errors,
        "; ".join(quote_cover_errors) or "引用覆盖完整",
    )

    level_errors: list[str] = []
    for item in attributions:
        row = aspects.get(item["aspect_id"])
        if row is None:
            continue
        level = item["level"]
        if row["systemic"] and level != "高":
            level_errors.append(
                f"{item['aspect_id']} 为系统性问题（{row['mentions']} 条），等级必须是高"
            )
        if not row["systemic"] and level == "高":
            level_errors.append(f"{item['aspect_id']} 仅 {row['mentions']} 条，非系统性却定级为高")
    record("G3", "等级服从系统性判定", not level_errors, "; ".join(level_errors) or "等级全部合规")

    action_aspects: dict[str, int] = {}
    action_rule_errors: list[str] = []
    for item in actions:
        aspect_id = item["aspect_id"]
        if aspect_id not in aspects:
            action_rule_errors.append(f"改进任务维度不存在：{aspect_id}")
            continue
        action_aspects[aspect_id] = action_aspects.get(aspect_id, 0) + 1
        row = aspects[aspect_id]
        if row["systemic"] and item["priority"] != "P0":
            action_rule_errors.append(f"{aspect_id} 为系统性问题，优先级必须是 P0")
        if not row["systemic"] and item["priority"] == "P0":
            action_rule_errors.append(f"{aspect_id} 非系统性却占用 P0")
    if not len(top_aspects) <= len(actions) <= 12:
        action_rule_errors.append(f"改进任务 {len(actions)} 条，要求 {len(top_aspects)}-12 条")
    record(
        "G5",
        "改进任务责任方与优先级",
        not action_rule_errors,
        "; ".join(action_rule_errors) or "任务合规",
    )

    action_cover_errors = [
        f"{aspect_id} 没有改进任务"
        for aspect_id in top_aspects
        if not action_aspects.get(aspect_id)
    ]
    record(
        "G5",
        "每个维度均有改进任务",
        not action_cover_errors,
        "; ".join(action_cover_errors) or "任务覆盖完整",
    )

    aggregate: set[Decimal] = set()
    _walk_numbers({key: value for key, value in facts.items() if key != "reviews"}, aggregate)
    texts: list[tuple[str, str]] = [("summary", summary)]
    for item in attributions:
        texts.append((f"{item['aspect_id']} root_cause", _text(item["root_cause"])))
        texts.append((f"{item['aspect_id']} evidence_note", _text(item["evidence_note"])))
    for index, item in enumerate(quotes):
        texts.append((f"quotes[{index}] why", _text(item["why"])))
    for index, item in enumerate(actions):
        texts.append((f"actions[{index}] task", _text(item["task"])))
        texts.append((f"actions[{index}] success_check", _text(item["success_check"])))

    number_errors: list[str] = []
    for label, text in texts:
        for number in numbers_in(text):
            if number not in aggregate:
                number_errors.append(f"{label} 出现无法回溯的数字 {number}")
                break
    record(
        "G4",
        "数字可回溯硬事实",
        not number_errors,
        "; ".join(number_errors) or "全部数字可回溯",
    )

    ref_errors: list[str] = []
    for label, text in texts:
        for token in REVIEW_TOKEN.findall(text):
            if token not in reviews:
                ref_errors.append(f"{label} 引用不存在的评论 {token}")
    record("G6", "文本引用可解析", not ref_errors, "; ".join(ref_errors) or "引用全部可解析")

    joined = " ".join(text for _, text in texts)
    hits = [phrase for phrase in FORBIDDEN if phrase in joined]
    record("G7", "禁止表述", not hits, f"命中禁用词：{hits}" if hits else "未出现禁用表述")

    return _report(checks)


def require_pass(report: dict[str, Any]) -> None:
    if not report["passed"]:
        raise GateRejected(report)


def payload_digest_source(output: dict[str, Any]) -> str:
    return json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
