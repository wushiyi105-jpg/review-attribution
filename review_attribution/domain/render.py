"""Markdown rendering of the negative-review reason tree and improvement list."""
from __future__ import annotations

from typing import Any


def render_tree(review: dict[str, Any]) -> str:
    facts = review["hard_facts"]
    output = review.get("model_output") or {}
    store = facts["store"]
    counts = facts["counts"]
    ratings = facts["ratings"]
    delivery = facts["delivery"]
    attribution = {
        item.get("aspect_id"): item
        for item in output.get("attributions", [])
        if isinstance(item, dict)
    }
    quotes_by_aspect: dict[str, list[dict[str, Any]]] = {}
    for item in output.get("quotes", []):
        if isinstance(item, dict):
            quotes_by_aspect.setdefault(item.get("aspect_id", ""), []).append(item)
    actions_by_aspect: dict[str, list[dict[str, Any]]] = {}
    for item in output.get("actions", []):
        if isinstance(item, dict):
            actions_by_aspect.setdefault(item.get("aspect_id", ""), []).append(item)

    lines: list[str] = []
    lines.append(f"# 差评原因树与改进清单 · {review.get('case_id', '')}")
    lines.append("")
    lines.append(
        f"店铺：{store['name']}｜商品：{store['title'] or store['sku']}"
        f"（{store['category']}）"
    )
    lines.append(
        f"统计口径：{facts['negative_threshold']} 星及以下为差评"
        f"（{facts['window']['from'] or '—'} 至 {facts['window']['to'] or '—'}）"
    )
    lines.append("")
    lines.append("## 一、总览")
    lines.append("")
    lines.append(
        f"- 评论 {counts['reviews']} 条，有效 {counts['valid']} 条，"
        f"差评 **{counts['negatives']} 条**（{ratings['negative_rate_pct']}%），"
        f"有效评论均分 {ratings['avg']}"
    )
    if counts["excluded"]:
        details = "；".join(
            f"{item['review_id']}（{'、'.join(item['reasons'])}）"
            for item in facts["quality"]["excluded"]
        )
        lines.append(f"- 清洗剔除 {counts['excluded']} 条：{details}")
    lines.append(
        f"- 可归因维度 {counts['aspects']} 个，其中系统性问题 {counts['systemic']} 个"
    )
    if delivery["delta_days"] is not None:
        lines.append(
            f"- 差评中位配送 {delivery['negatives_median_days']} 天；"
            f"物流类差评中位 {delivery['logistics_median_days']} 天，"
            f"相差 {delivery['delta_days']} 天"
        )
    lines.append("")
    if output.get("summary"):
        lines.append("## 二、结论")
        lines.append("")
        lines.append(output["summary"])
        lines.append("")
    lines.append("## 三、原因树")
    lines.append("")
    lines.append(f"- 差评 {counts['negatives']} 条")
    for row in facts["aspects"]:
        item = attribution.get(row["aspect_id"], {})
        flag = "系统性问题" if row["systemic"] else "偶发问题"
        lines.append(
            f"  - **{row['label']}**（{row['mentions']} 条，占差评 "
            f"{row['mention_rate_pct']}%，等级 {item.get('level', '—')}，{flag}）"
        )
        if item.get("root_cause"):
            lines.append(f"    - 根因：{item['root_cause']}")
        if item.get("evidence_note"):
            lines.append(f"    - 证据：{item['evidence_note']}")
        for quote in quotes_by_aspect.get(row["aspect_id"], []):
            lines.append(
                f"    - 原话（{quote.get('review_id')}）：“{quote.get('text')}”"
                f" —— {quote.get('why', '')}"
            )
    lines.append("")
    lines.append("## 四、改进清单")
    lines.append("")
    lines.append("| 优先级 | 维度 | 责任方 | 动作 | 验收口径 |")
    lines.append("| --- | --- | --- | --- | --- |")
    order = {row["aspect_id"]: row["impact_rank"] for row in facts["aspects"]}
    rows = sorted(
        [item for item in output.get("actions", []) if isinstance(item, dict)],
        key=lambda item: (item.get("priority", "P9"), order.get(item.get("aspect_id"), 99)),
    )
    for item in rows:
        label = next(
            (row["label"] for row in facts["aspects"] if row["aspect_id"] == item.get("aspect_id")),
            item.get("aspect_id", ""),
        )
        lines.append(
            f"| {item.get('priority', '')} | {label} | {item.get('owner', '')} "
            f"| {item.get('task', '')} | {item.get('success_check', '')} |"
        )
    lines.append("")
    lines.append("## 五、核对信息")
    lines.append("")
    lines.append(f"- 复核编号：{review.get('review_id', '')}｜状态：{review.get('status', '')}")
    lines.append(
        f"- 评论 {counts['reviews']} 条｜有效 {counts['valid']} 条｜差评 {counts['negatives']} 条"
        f"｜剔除 {counts['excluded']} 条｜维度 {counts['aspects']} 个"
    )
    lines.append(
        f"- 摘要：input {review['input_sha256'][:8]} / facts {review['hard_facts_sha256'][:8]} / "
        f"原模型稿 {review.get('original_output_sha256', '')[:8]} / "
        f"编辑终稿 {review.get('edited_output_sha256', '')[:8]} / "
        f"final {review['final_sha256'][:8]}"
    )
    lines.append(
        f"- 来源：原模型稿 {review.get('original_output_sha256', '')}"
        f"｜编辑终稿 {review.get('edited_output_sha256', '')}"
        f"｜编辑 {len(review.get('edit_log') or [])} 处"
    )
    lines.append("")
    lines.append("评论清洗、词典命中、极性抑制、影响度排序与系统性判定均由程序算定；模型只做归因、引用与改进任务。")
    return "\n".join(lines)
