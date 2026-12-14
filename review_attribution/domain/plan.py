"""Model-driven tool-or-final planning for review-attribution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from review_attribution.domain.gate import GateRejected, check_output
from review_attribution.domain.tools import (
    TOOL_STEP_LIMIT,
    TOOL_VERSION,
    ToolError,
    ToolRegistry,
)

ActionCallback = Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]]

TRACE_TOOL_KEYS = {
    "step",
    "action",
    "tool",
    "args",
    "reason",
    "ok",
    "observation",
    "observation_sha256",
    "error",
}
TRACE_FINAL_KEYS = {"step", "action", "output", "reason", "ok", "error"}


class PlanError(ValueError):
    """The plan violates the tool-or-final protocol."""


class PlanStepLimitError(PlanError):
    """The planner exceeded the allowed number of decisions."""


def _digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _step_record(
    index: int,
    action: str,
    payload: dict[str, Any],
    *,
    ok: bool,
    observation: dict[str, Any] | None = None,
    error: str = "",
    observation_sha256: str = "",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "step": index,
        "action": action,
        "reason": payload.get("reason", ""),
        "ok": ok,
        "error": error,
    }
    if action == "tool":
        record.update(
            {
                "tool": payload.get("tool"),
                "args": payload.get("args", {}),
                "observation": observation,
                "observation_sha256": observation_sha256,
            }
        )
    else:
        record["output"] = payload.get("output")
    return record


def _decision(step: Any, index: int) -> dict[str, Any]:
    if not isinstance(step, dict):
        raise PlanError(f"step {index} must be an object")
    action = step.get("action")
    if action not in {"tool", "final"}:
        raise PlanError(f"step {index} action must be tool or final")
    expected = (
        {"action", "tool", "args", "reason"}
        if action == "tool"
        else {"action", "output", "reason"}
    )
    extra = [key for key in step if key not in expected]
    missing = [key for key in expected if key not in step]
    if missing or extra:
        raise PlanError(f"step {index} {action} keys must be exactly {sorted(expected)}")
    if not isinstance(step["reason"], str) or not step["reason"].strip():
        raise PlanError(f"step {index} reason must be a non-empty string")
    return step


def validate_output(facts: dict[str, Any], output: Any) -> dict[str, Any]:
    if not isinstance(output, dict):
        raise PlanError("final output must be an object")
    report = check_output(output, facts)
    if not report["passed"]:
        raise GateRejected(report)
    return output


def run_plan(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    decide: ActionCallback,
    *,
    max_steps: int = TOOL_STEP_LIMIT,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    registry = ToolRegistry(facts, source_refs)
    trace: list[dict[str, Any]] = []
    tool_calls = 0
    for index in range(1, max_steps + 1):
        try:
            step = decide({"step": index, "tools": registry.describe(), "trace": trace}, trace)
        except PlanStepLimitError:
            raise
        except Exception as exc:
            raise PlanError(f"model decision failed at step {index}: {exc}") from exc
        step = _decision(step, index)
        if step["action"] == "tool":
            try:
                result = registry.call(step["tool"], step["args"])
            except ToolError as exc:
                error = f"{type(exc).__name__}: {exc}"
                trace.append(_step_record(index, "tool", step, ok=False, error=error))
                continue
            tool_calls += 1
            trace.append(
                _step_record(
                    index,
                    "tool",
                    step,
                    ok=True,
                    observation=result["observation"],
                    observation_sha256=result["observation_sha256"],
                )
            )
            continue
        if tool_calls == 0:
            message = "final requires tool observation"
            trace.append(_step_record(index, "final", step, ok=False, error=message))
            raise PlanError("final before any successful tool call")
        try:
            checked = validate_output(facts, step["output"])
        except (GateRejected, PlanError) as exc:
            trace.append(
                _step_record(index, "final", step, ok=False, error=f"{type(exc).__name__}: {exc}")
            )
            raise
        trace.append(_step_record(index, "final", step, ok=True))
        return checked, trace
    raise PlanStepLimitError(f"plan exceeded {max_steps} steps without final")


def _replay_tool_step(
    item: dict[str, Any],
    registry: ToolRegistry,
) -> None:
    try:
        result = registry.call(item.get("tool"), item.get("args"))
    except ToolError as exc:
        expected = f"{type(exc).__name__}: {exc}"
        if item.get("ok") is not False:
            raise PlanError(
                f"successful tool step {item.get('step')} no longer succeeds: {expected}"
            ) from exc
        if item.get("error") != expected:
            raise PlanError(
                f"failed tool error mismatch at step {item.get('step')}"
            ) from exc
        if item.get("observation") is not None or item.get("observation_sha256") != "":
            raise PlanError(
                f"failed tool step {item.get('step')} carries observation"
            ) from exc
        return
    if item.get("ok") is not True:
        raise PlanError(f"failed tool step {item.get('step')} no longer fails")
    if item.get("error") != "":
        raise PlanError(f"successful tool step {item.get('step')} carries an error")
    if result["observation_sha256"] != item.get("observation_sha256"):
        raise PlanError(f"tool observation digest mismatch at step {item.get('step')}")
    if result["observation"] != item.get("observation"):
        raise PlanError(f"tool observation content mismatch at step {item.get('step')}")


def validate_plan(
    trace: Any,
    output: Any,
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Validate trace shape, every observation, failure and final binding."""
    if not isinstance(trace, list) or not trace:
        raise PlanError("plan trace must be a non-empty array")
    if len(trace) > TOOL_STEP_LIMIT:
        raise PlanError(f"plan trace exceeds {TOOL_STEP_LIMIT} steps")
    checked_output = validate_output(facts, output)
    registry = ToolRegistry(facts, source_refs)
    succeeded = 0
    final_seen = False
    for index, item in enumerate(trace, start=1):
        if not isinstance(item, dict):
            raise PlanError(f"step {index} must be an object")
        action = item.get("action")
        if action not in {"tool", "final"}:
            raise PlanError(f"step {index} action must be tool or final")
        expected = TRACE_TOOL_KEYS if action == "tool" else TRACE_FINAL_KEYS
        if set(item) != expected:
            raise PlanError(f"step {index} {action} trace keys must be exactly {sorted(expected)}")
        if item.get("step") != index:
            raise PlanError(f"step {index} number must be {index}")
        if not isinstance(item.get("reason"), str) or not item["reason"].strip():
            raise PlanError(f"step {index} reason must be a non-empty string")
        if final_seen:
            raise PlanError("no step may follow the final step")
        if action == "tool":
            if not isinstance(item.get("tool"), str) or not item["tool"].strip():
                raise PlanError(f"step {index} tool must be a non-empty string")
            if not isinstance(item.get("args"), dict):
                raise PlanError(f"step {index} args must be an object")
            if not isinstance(item.get("ok"), bool):
                raise PlanError(f"step {index} ok must be boolean")
            _replay_tool_step(item, registry)
            if item["ok"]:
                succeeded += 1
            continue
        final_seen = True
        if item.get("ok") is not True:
            raise PlanError(f"step {index} final must be successful")
        if item.get("error") != "":
            raise PlanError(f"step {index} final carries an error")
        if item.get("output") != checked_output:
            raise PlanError("final output must equal the confirmed model output")
        if succeeded == 0:
            raise PlanError("plan must contain at least one successful tool call")

    last = trace[-1]
    if last.get("action") != "final":
        raise PlanError("plan must end with a successful final step")
    if succeeded == 0:
        raise PlanError("plan must contain at least one successful tool call")
    return checked_output


def replay_tools(
    facts: dict[str, Any],
    source_refs: list[dict[str, Any]],
    trace: list[dict[str, Any]],
) -> None:
    """Replay every tool step, requiring failures to reproduce the same error."""
    registry = ToolRegistry(facts, source_refs)
    for item in trace:
        if not isinstance(item, dict) or item.get("action") != "tool":
            continue
        _replay_tool_step(item, registry)


def plan_summary(trace: list[dict[str, Any]]) -> dict[str, Any]:
    tools = [item["tool"] for item in trace if item.get("action") == "tool" and item.get("ok")]
    return {
        "tool_version": TOOL_VERSION,
        "step_limit": TOOL_STEP_LIMIT,
        "step_count": len(trace),
        "tool_calls": len(tools),
        "tools": tools,
    }


def explain_trace(trace: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in trace:
        if item.get("action") == "tool":
            status = "成功" if item.get("ok") else "失败"
            lines.append(
                f"第 {item['step']} 步：查 {item['tool']}（{status}）；"
                f"原因：{item.get('reason', '')}"
            )
        else:
            lines.append(f"第 {item['step']} 步：给出原因树")
    return "\n".join(lines)


def dump_trace(trace: list[dict[str, Any]]) -> str:
    return json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(",", ":"))