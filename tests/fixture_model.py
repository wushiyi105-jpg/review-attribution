"""Build a gate-compliant model answer from hard facts (synthetic fixtures only)."""
from __future__ import annotations

from typing import Any

OWNER = {
    "A-LOGISTICS": "物流",
    "A-PACKAGING": "仓储",
    "A-SEAL": "质检",
    "A-QUALITY": "质检",
    "A-SMELL": "采购",
    "A-SPEC": "运营",
    "A-SERVICE": "客服",
    "A-VALUE": "运营",
}


def _review_map(facts: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["review_id"]: item for item in facts["reviews"]}


def _root_cause(row: dict[str, Any]) -> str:
    if row["systemic"]:
        return (
            f"「{row['label']}」在 {row['mentions']} 条差评里被点名，占全部差评的 "
            f"{row['mention_rate_pct']}%，问题沿同一环节重复出现，属于流程性失守，"
            "不是单次意外，需要按环节定责而不是逐单补偿。"
        )
    return (
        f"「{row['label']}」只在 {row['mentions']} 条差评里被点名，占全部差评的 "
        f"{row['mention_rate_pct']}%，目前更像单次履约波动，但仍需确认是否与批次或个别承运人相关，"
        "避免同类问题扩散。"
    )


def _evidence(row: dict[str, Any]) -> str:
    return (
        f"相关差评的原话集中在{row['label']}本身，评论内容与词典命中结果一致，"
        f"在 {row['mentions']} 条里都能看到具体场景，可作为本轮整改的直接依据。"
    )


def build_output(facts: dict[str, Any], variant: int = 0) -> dict[str, Any]:
    reviews = _review_map(facts)
    attributions = []
    quotes = []
    actions = []
    for row in facts["aspects"]:
        level = "高" if row["systemic"] else "中"
        attributions.append(
            {
                "aspect_id": row["aspect_id"],
                "level": level,
                "root_cause": _root_cause(row),
                "evidence_note": _evidence(row),
            }
        )
        for review_id in row["review_ids"][:2]:
            review = reviews[review_id]
            quotes.append(
                {
                    "aspect_id": row["aspect_id"],
                    "review_id": review_id,
                    "text": review["raw_text"],
                    "why": (
                        f"{review_id} 直接描述了{row['label']}的表现，"
                        "与上面的根因判断相互印证，不是主观推断。"
                    ),
                }
            )
        owner = OWNER.get(row["aspect_id"], "运营")
        priority = "P0" if row["systemic"] else "P1"
        actions.append(
            {
                "aspect_id": row["aspect_id"],
                "owner": owner,
                "priority": priority,
                "task": (
                    f"针对{row['label']}，由{owner}牵头在三个工作日内完成专项复盘，"
                    "明确责任岗位、整改节点与复检方式，并把结论同步到店铺周会跟踪。"
                ),
                "success_check": (
                    f"下个统计周期{row['label']}相关差评条数低于本周期 {row['mentions']} 条，"
                    "且同一维度不再出现连续三条以上差评。"
                ),
            }
        )
    counts = facts["counts"]
    ratings = facts["ratings"]
    delivery = facts["delivery"]
    summary = (
        f"本周期有效评论 {counts['valid']} 条，差评 {counts['negatives']} 条，"
        f"差评率 {ratings['negative_rate_pct']}%。"
        f"可归因维度 {counts['aspects']} 个，其中系统性问题 {counts['systemic']} 个，"
        "集中在物流时效与包装破损两条链路。"
        f"物流类差评配送中位 {delivery['logistics_median_days']} 天，"
        f"比差评整体中位高 {delivery['delta_days']} 天，说明时效问题确实落在履约端；"
        "包装与密封问题则指向出货防护和来料检验。"
        "建议先处理系统性问题，再按周复盘偶发维度，避免用补偿掩盖流程缺陷。"
    )
    result = {
        "summary": summary,
        "attributions": attributions,
        "quotes": quotes,
        "actions": actions,
    }
    if variant:
        result["summary"] = "复核版本：" + summary
        result["attributions"][0]["root_cause"] += " 复核时把同一根因放回履约链路中交叉验证。"
        result["actions"][0]["task"] += "（第二轮复核）"
    return result
