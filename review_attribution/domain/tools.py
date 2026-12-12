"""Read-only evidence tools for review-attribution.

Every tool returns a deterministic observation plus its SHA-256. The planner may
inspect facts, comments, quote pools and sources; it can never mutate them.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

TOOL_VERSION = "1.0"
TOOL_STEP_LIMIT = 5


class ToolError(ValueError):
    """Unknown tool, bad arguments or unavailable object."""


class ToolNotFoundError(ToolError):
    """The requested tool is not registered."""


class ToolArgumentError(ToolError):
    """Arguments do not match the tool contract."""


def _sha(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_str(args: dict[str, Any], key: str) -> str:
    if key not in args:
        raise ToolArgumentError(f"missing argument: {key}")
    value = args[key]
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"argument {key} must be a non-empty string")
    return value.strip()


def _only(args: dict[str, Any], keys: tuple[str, ...]) -> None:
    extra = [key for key in args if key not in keys]
    if extra:
        raise ToolArgumentError(f"unexpected arguments: {sorted(extra)}")


class ToolRegistry:
    """Deterministic read-only view over hard facts and source references."""

    def __init__(self, facts: dict[str, Any], source_refs: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.source_refs = source_refs
        self._aspects = {row["aspect_id"]: row for row in facts["aspects"]}
        self._reviews = {item["review_id"]: item for item in facts["reviews"]}
        self._tools: dict[str, tuple[str, Callable[[dict[str, Any]], dict[str, Any]]]] = {
            "review_overview": (
                "总览：店铺、窗口、有效/差评/剔除数、均分、差评率、维度与系统性问题数",
                self._review_overview,
            ),
            "aspect_detail": (
                "按 A 编号读取维度：提及条数、占比、影响度、排序、系统性、等级下限、退款率",
                self._aspect_detail,
            ),
            "review_detail": (
                "按 R 编号读取单条评论：星级、日期、渠道、原文、命中维度、质量状态、物流天数",
                self._review_detail,
            ),
            "quote_pool": (
                "按 A 编号读取可引用差评池：最多 3 条原文，供逐字选择代表引用",
                self._quote_pool,
            ),
            "delivery_detail": (
                "读取配送统计：差评中位、物流类中位、差值、是否更慢与样本数",
                self._delivery_detail,
            ),
            "excluded_detail": (
                "读取清洗剔除清单：空文本、过短、重复及各自原因",
                self._excluded_detail,
            ),
            "source_lookup": (
                "按 S 序号读取来源名称、版本与备注",
                self._source_lookup,
            ),
        }

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {"name": name, "description": desc}
            for name, (desc, _) in sorted(self._tools.items())
        ]

    def call(self, name: Any, args: Any) -> dict[str, Any]:
        if not isinstance(name, str) or name not in self._tools:
            raise ToolNotFoundError(f"unknown tool: {name!r}")
        if not isinstance(args, dict):
            raise ToolArgumentError("arguments must be an object")
        _, handler = self._tools[name]
        observation = handler(args)
        return {
            "tool": name,
            "args": args,
            "observation": observation,
            "observation_sha256": _sha(observation),
        }

    def _review_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        facts = self.facts
        return {
            "store": facts["store"],
            "window": facts["window"],
            "negative_threshold": facts["negative_threshold"],
            "counts": facts["counts"],
            "ratings": facts["ratings"],
            "delivery": facts["delivery"],
            "aspect_order": [
                {
                    "aspect_id": row["aspect_id"],
                    "label": row["label"],
                    "mentions": row["mentions"],
                    "impact": row["impact"],
                    "systemic": row["systemic"],
                }
                for row in facts["aspects"]
            ],
        }

    def _aspect_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        aspect_id = _require_str(args, "aspect_id")
        _only(args, ("aspect_id",))
        row = self._aspects.get(aspect_id)
        if row is None:
            raise ToolArgumentError(f"unknown aspect: {aspect_id}")
        return dict(row)

    def _review_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        review_id = _require_str(args, "review_id")
        _only(args, ("review_id",))
        item = self._reviews.get(review_id)
        if item is None:
            raise ToolArgumentError(f"unknown review: {review_id}")
        return {
            "review_id": item["review_id"],
            "rating": item["rating"],
            "date": item["date"],
            "channel": item["channel"],
            "variant": item["variant"],
            "text": item["raw_text"],
            "aspects": item["aspects"],
            "negative": item["negative"],
            "quality": item["quality"],
            "logistics_days": item["logistics_days"],
            "refunded": item["refunded"],
        }

    def _quote_pool(self, args: dict[str, Any]) -> dict[str, Any]:
        aspect_id = _require_str(args, "aspect_id")
        _only(args, ("aspect_id",))
        row = self._aspects.get(aspect_id)
        if row is None:
            raise ToolArgumentError(f"unknown aspect: {aspect_id}")
        pool = []
        for review_id in row["review_ids"][:3]:
            item = self._reviews[review_id]
            pool.append(
                {
                    "review_id": review_id,
                    "rating": item["rating"],
                    "text": item["raw_text"],
                }
            )
        return {
            "aspect_id": aspect_id,
            "label": row["label"],
            "mentions": row["mentions"],
            "pool": pool,
        }

    def _delivery_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        return dict(self.facts["delivery"])

    def _excluded_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        _only(args, ())
        return {
            "excluded_count": self.facts["quality"]["excluded_count"],
            "excluded": self.facts["quality"]["excluded"],
        }

    def _source_lookup(self, args: dict[str, Any]) -> dict[str, Any]:
        source_id = _require_str(args, "source_id")
        _only(args, ("source_id",))
        if not source_id.startswith("S") or not source_id[1:].isdigit():
            raise ToolArgumentError("source_id must look like S1")
        position = int(source_id[1:]) - 1
        if position < 0 or position >= len(self.source_refs):
            raise ToolArgumentError(f"unknown source: {source_id}")
        return {"source_id": source_id, **self.source_refs[position]}
