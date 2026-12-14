"""Runtime model client for review-attribution.

The model owns semantic attribution, quote selection and improvement tasks.
Missing configuration, timeouts, non-2xx responses and malformed output must
fail loudly: a reason tree can never be produced without a real answer.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

SUMMARY_MIN, SUMMARY_MAX = 80, 500

SYSTEM_PROMPT = """你是商家侧的差评归因分析师。程序已经完成了评论清洗、品类词典命中、极性抑制
（例如「没有破损」不计入破损）、加权影响度、系统性判定与配送天数统计。
你只做程序做不到的三件事：
1. 对程序已命中的每个原因维度做语义归因，说明根因与证据之间的关系；
2. 从该维度真实命中的差评里挑选代表原话，必须逐字引用；
3. 提出可落地的改进任务，写明责任方、优先级和验收口径。

硬性规则：
- 只能归因到输入中给出的维度（aspect_id），不得新增、合并或遗漏任何维度。
- 代表引用必须逐字来自所引评论原文，不得改写、拼接、补字或删字，且该评论必须真的命中该维度。
- 等级必须服从程序判定：系统性问题只能写「高」；非系统性问题不得写「高」。
- 只能使用输入中出现的数字，不得自己计算或编造评论条数、占比、天数、金额、百分比。
- 禁止建议删除差评、返现换好评、刷单、雇佣水军、威胁或骚扰顾客、曝光顾客个人信息。
- 改进任务必须针对具体维度，不能写「提升服务质量」这类无验收口径的空话。

只输出一个 JSON 对象，不要 Markdown 代码块，键固定为：
{
  "summary": "80-500 字综述：差评集中在哪、根因是什么、先改什么",
  "attributions": [
    {"aspect_id": "输入的维度编号", "level": "高|中|低",
     "root_cause": "40-260 字根因判断，须引用该维度的条数或占比事实",
     "evidence_note": "30-200 字证据说明：评论在说什么、与根因如何对应"}
  ],
  "quotes": [
    {"aspect_id": "维度编号", "review_id": "评论编号",
     "text": "逐字引用该评论原文片段，8-120 字", "why": "20-140 字说明这条引用证明了什么"}
  ],
  "actions": [
    {"aspect_id": "维度编号", "owner": "仓储|物流|客服|质检|运营|采购",
     "priority": "P0|P1|P2", "task": "20-200 字可执行动作",
     "success_check": "15-160 字验收口径，含可观察指标"}
  ]
}
attributions 必须恰好覆盖输入的全部维度；每个维度至少 1 条引用、最多 2 条；
每个维度至少 1 条改进任务；系统性问题必须是 P0。"""


PLANNER_SYSTEM = """你是商家侧差评归因的规划器。
必须遵循 tool-or-final 协议，每次只输出一个 JSON 对象。
允许两种动作，键集必须精确匹配：
1. 查证据：{"action":"tool","tool":"工具名","args":{...},"reason":"为什么现在查它"}
2. 收口：{"action":"final","output":{四个正式键},"reason":"为什么证据已足够"}

规则：
- 最多 5 步；final 之前必须至少成功调用一个工具，不能凭记忆直接收口。
- 工具只读，返回硬事实与评论原文；不得要求修改、删除或新增评论。
- final 的 output 必须与直接归因任务同一 schema，且只能基于工具实际返回的证据。
- 只输出 JSON，不要 Markdown 代码块，不要解释文本。

final output 固定四键：
{
  "summary": "80-500 字综述",
  "attributions": [{"aspect_id":"维度编号","level":"高|中|低",
    "root_cause":"40-260 字","evidence_note":"30-200 字"}],
  "quotes": [{"aspect_id":"维度编号","review_id":"R 编号",
    "text":"逐字原文 8-120 字","why":"20-140 字"}],
  "actions": [{"aspect_id":"维度编号","owner":"仓储|物流|客服|质检|运营|采购",
    "priority":"P0|P1|P2","task":"20-200 字","success_check":"15-160 字"}]
}
attributions 必须覆盖全部程序维度；每维度 1-2 条引用、至少 1 条任务；
系统性问题等级必须为高且优先级必须 P0。"""


class ModelError(RuntimeError):
    """Base class for explicit model failures."""


class ModelNotConfigured(ModelError):
    """Raised when base url / model name are absent."""


class ModelTimeout(ModelError):
    """Raised when the model call exceeds the configured timeout."""


class ModelHTTPError(ModelError):
    """Raised on non-2xx model responses."""


class ModelOutputError(ModelError):
    """Raised when the model answer is not the required JSON object."""


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str
    timeout: float


class Transport(Protocol):
    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        """Return the decoded JSON response body."""


def config_from_env(env: dict[str, str] | None = None) -> ModelConfig:
    source = os.environ if env is None else env
    base_url = (source.get("LLM_BASE_URL") or "").strip().rstrip("/")
    model = (source.get("LLM_MODEL") or "").strip()
    if not base_url or not model:
        raise ModelNotConfigured("LLM_BASE_URL 与 LLM_MODEL 必须配置；未配置时不会生成正式结果")
    timeout = float(source.get("LLM_TIMEOUT_SECONDS") or 30)
    return ModelConfig(
        base_url=base_url,
        model=model,
        api_key=source.get("LLM_API_KEY", ""),
        timeout=timeout,
    )


def resolve_config() -> ModelConfig:
    """Resolve the live effective configuration (env overrides saved values)."""
    from review_attribution.domain.ai_settings import effective_config

    return effective_config()


class HttpTransport:
    """httpx transport; one attempt, no silent retries."""

    def __init__(self, timeout: float) -> None:
        self._timeout = timeout

    def post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ModelTimeout(f"模型调用超时（{self._timeout}s）") from exc
        except httpx.HTTPError as exc:
            raise ModelHTTPError(f"模型调用失败：{exc}") from exc
        if response.status_code >= 400:
            raise ModelHTTPError(f"模型返回 HTTP {response.status_code}: {response.text[:200]}")
        try:
            return response.json()
        except ValueError as exc:
            raise ModelOutputError("模型响应不是 JSON") from exc


def model_facts(facts: dict[str, Any]) -> dict[str, Any]:
    """Facts visible to the model: no positive-review noise, quotes pool kept."""
    return {
        "store": facts["store"],
        "window": facts["window"],
        "negative_threshold": facts["negative_threshold"],
        "counts": facts["counts"],
        "ratings": facts["ratings"],
        "delivery": facts["delivery"],
        "aspects": facts["aspects"],
        "reviews": [
            {
                "review_id": item["review_id"],
                "rating": item["rating"],
                "date": item["date"],
                "channel": item["channel"],
                "text": item["raw_text"],
                "aspects": item["aspects"],
            }
            for item in facts["reviews"]
            if item["quality"]["status"] == "valid" and item["negative"]
        ],
    }


def build_payload(case: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    user_payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "facts": model_facts(facts),
    }
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": "以下为唯一事实来源，请按系统提示输出 JSON：\n"
                + json.dumps(user_payload, ensure_ascii=False, sort_keys=True),
            },
        ]
    }


def _extract_content(response: dict[str, Any]) -> str:
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelOutputError("模型响应缺少 choices[0].message.content") from exc
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("模型返回了空内容")
    return content.strip()


def _strip_fence(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_output(text: str) -> dict[str, Any]:
    body = _strip_fence(text)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    expected = {"summary", "attributions", "quotes", "actions"}
    missing = expected - set(data)
    extra = set(data) - expected
    if missing:
        raise ModelOutputError(f"模型输出缺少键：{sorted(missing)}")
    if extra:
        raise ModelOutputError(f"模型输出包含未知键：{sorted(extra)}")
    if not isinstance(data["summary"], str):
        raise ModelOutputError("summary 必须是字符串")
    for key in ("attributions", "quotes", "actions"):
        if not isinstance(data[key], list):
            raise ModelOutputError(f"{key} 必须是数组")
    return data


def call_model(
    case: dict[str, Any],
    facts: dict[str, Any],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> tuple[dict[str, Any], int]:
    """Return (parsed_output, http_requests)."""
    cfg = config if config is not None else resolve_config()
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(
        f"{cfg.base_url}/chat/completions",
        headers,
        {
            "model": cfg.model,
            "temperature": 0,
            "messages": build_payload(case, facts)["messages"],
        },
    )
    return parse_output(_extract_content(body)), 1


def _json_object(text: str) -> dict[str, Any]:
    body = _strip_fence(text)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"模型输出不是合法 JSON：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("模型输出必须是 JSON 对象")
    return data


def chat_json(
    messages: list[dict[str, str]],
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """One model decision; no hidden retries."""
    cfg = config if config is not None else resolve_config()
    client = transport or HttpTransport(cfg.timeout)
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = client.post(
        f"{cfg.base_url}/chat/completions",
        headers,
        {"model": cfg.model, "temperature": 0, "messages": messages},
    )
    return _json_object(_extract_content(body))


def planner_messages(
    case: dict[str, Any],
    facts: dict[str, Any],
    state: dict[str, Any],
    trace: list[dict[str, Any]],
) -> list[dict[str, str]]:
    history = [
        {
            "step": item.get("step"),
            "action": item.get("action"),
            "tool": item.get("tool"),
            "args": item.get("args"),
            "reason": item.get("reason"),
            "ok": item.get("ok"),
            "observation": item.get("observation"),
            "observation_sha256": item.get("observation_sha256"),
            "error": item.get("error"),
        }
        for item in trace
        if item.get("action") == "tool"
    ]
    payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "step": state["step"],
        "tools": state["tools"],
        "facts": model_facts(facts),
        "previous_steps": history,
    }
    return [
        {"role": "system", "content": PLANNER_SYSTEM},
        {
            "role": "user",
            "content": (
                "以下为唯一证据。请决定下一步：查一个工具，或证据足够时输出 final。\n"
                + json.dumps(payload, ensure_ascii=False, sort_keys=True)
            ),
        },
    ]


def probe_model(
    config: ModelConfig | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    cfg = config if config is not None else resolve_config()
    data = chat_json(
        [{"role": "user", "content": "只输出一个 JSON 对象：{\"ok\": true}"}],
        config=cfg,
        transport=transport,
    )
    if data.get("ok") is not True:
        raise ModelOutputError("探测响应缺少 ok=true")
    return {"status": "ok", "model": cfg.model, "base_url": cfg.base_url}

