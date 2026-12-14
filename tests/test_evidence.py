"""RA-R3: archive real artifacts, dual legal outputs, edits, recovery and live BYOK."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from review_attribution.domain.engine import (
    apply_edits,
    confirm_review,
    run_agent_review,
    run_review,
)
from review_attribution.domain.facts import build_facts
from review_attribution.domain.model import HttpTransport, ModelConfig
from review_attribution.iface.web import app as web_app
from tests.fixture_model import build_output


def write_json(root: Path, name: str, payload: Any) -> None:
    path = root / name
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def raw_manifest(root: Path, names: list[str]) -> dict[str, Any]:
    files = {}
    for name in names:
        data = (root / name).read_bytes()
        files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return {"files": files, "mismatches": 0}


def verify_manifest(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for name, expected in manifest["files"].items():
        data = (root / name).read_bytes()
        actual = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if actual != expected:
            mismatches.append({"file": name, "expected": expected, "actual": actual})
    return mismatches


def clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)


def test_archive_actual_agent_artifacts_and_manifest(
    sample_case: dict[str, Any],
    model_server: Any,
    server_factory: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_root = os.environ.get("REVIEW_ATTRIBUTION_EVIDENCE_DIR")
    if not raw_root:
        pytest.skip("REVIEW_ATTRIBUTION_EVIDENCE_DIR not set")
    root = Path(raw_root)
    root.mkdir(parents=True, exist_ok=True)
    facts = build_facts(sample_case)
    output_a = build_output(facts)
    output_b = build_output(facts, variant=1)

    write_json(root, "case.json", sample_case)
    clear_env(monkeypatch)
    config = ModelConfig(
        base_url=model_server.base_url, model="base-model", api_key="base-key", timeout=5.0
    )
    model_server.queue([output_a, output_b])
    review_a = run_review(
        sample_case,
        config=config,
        transport=HttpTransport(5.0),
    )
    review_b = run_review(
        sample_case,
        config=config,
        transport=HttpTransport(5.0),
    )
    assert review_a["final_sha256"] != review_b["final_sha256"]
    write_json(root, "base-a-review.json", review_a)
    write_json(root, "base-b-review.json", review_b)

    model_server.queue(
        [
            {
                "action": "tool",
                "tool": "review_overview",
                "args": {},
                "reason": "先确认差评率与维度",
            },
            {
                "action": "tool",
                "tool": "aspect_detail",
                "args": {"aspect_id": "A-LOGISTICS"},
                "reason": "核对物流是否系统性",
            },
            {
                "action": "tool",
                "tool": "quote_pool",
                "args": {"aspect_id": "A-LOGISTICS"},
                "reason": "取原话做逐字引用",
            },
            {"action": "final", "output": output_a, "reason": "证据已足够"},
        ]
    )
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "agent-model")
    monkeypatch.setenv("LLM_API_KEY", "agent-key")
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "agent.db"))
    client = TestClient(web_app)
    response = client.post("/agent/reviews", json=sample_case)
    assert response.status_code == 200, response.text
    agent_id = response.json()["review_id"]
    agent_review = client.get(f"/reviews/{agent_id}").json()
    assert agent_review["stage"] == "C"
    assert agent_review["plan_summary"]["tool_calls"] == 3
    write_json(root, "agent-review.json", agent_review)
    (root / "agent-review.md").write_text(
        agent_review["reason_tree_markdown"] + "\n", encoding="utf-8"
    )
    write_json(root, "agent-http-exchanges.json", model_server.exchanges[-4:])
    write_json(root, "agent-plan.json", agent_review["plan"])
    assert model_server.authorizations[-1] == "Bearer agent-key"
    confirmed_agent = confirm_review(agent_review)
    assert confirmed_agent["status"] == "confirmed"
    write_json(root, "confirm-review.json", confirmed_agent)
    (root / "confirm-review.md").write_text(
        confirmed_agent["reason_tree_markdown"] + "\n", encoding="utf-8"
    )

    actions = copy.deepcopy(agent_review["model_output"]["actions"])
    actions[0]["task"] += "（证据编辑）"
    edited = apply_edits(agent_review, actions=actions)
    assert edited["edited"] is True
    assert edited["original_output"] == agent_review["original_output"]
    write_json(root, "edit-before.json", agent_review["model_output"])
    write_json(root, "edit-after.json", edited["model_output"])
    write_json(root, "edit-log.json", edited["edit_log"])
    write_json(root, "edit-review.json", edited)
    assert edited["edited_output_sha256"] != edited["original_output_sha256"]

    def failure_decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
        if state["step"] == 1:
            return {
                "action": "tool",
                "tool": "aspect_detail",
                "args": {"aspect_id": "A-NOT-EXIST"},
                "reason": "先触发明确的工具失败",
            }
        if state["step"] == 2:
            return {
                "action": "tool",
                "tool": "review_overview",
                "args": {},
                "reason": "失败后用总览恢复",
            }
        return {"action": "final", "output": output_a, "reason": "恢复后证据足够"}

    recovered = run_agent_review(
        sample_case,
        decide=failure_decide,
        config=ModelConfig(
            base_url="http://127.0.0.1:9/v1",
            model="synthetic-failure",
            api_key="",
            timeout=1,
        ),
    )
    assert recovered["plan"][0]["ok"] is False
    write_json(root, "failure-recovery.json", recovered)

    server_a = server_factory()
    server_b = server_factory()
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "live.db"))
    clear_env(monkeypatch)
    live = TestClient(web_app)
    server_a.answer(output_a)
    saved_a = live.post(
        "/api/settings",
        json={"base_url": server_a.base_url, "model": "model-a", "api_key": "key-a"},
    )
    assert saved_a.status_code == 200
    assert live.post("/reviews", json=sample_case).status_code == 200
    assert server_a.authorizations[-1] == "Bearer key-a"
    assert server_a.bodies[-1]["model"] == "model-a"

    server_b.answer(output_b)
    saved_b = live.post(
        "/api/settings",
        json={"base_url": server_b.base_url, "model": "model-b", "api_key": "key-b"},
    )
    assert saved_b.status_code == 200
    assert live.post("/reviews", json=sample_case).status_code == 200
    assert server_b.authorizations[-1] == "Bearer key-b"
    assert server_b.bodies[-1]["model"] == "model-b"
    a_requests = server_a.requests

    cleared = live.post("/api/settings/clear-key")
    assert cleared.status_code == 200
    server_b.answer(output_a)
    assert live.post("/reviews", json=sample_case).status_code == 200
    assert server_b.authorizations[-1] == ""
    assert server_b.bodies[-1]["model"] == "model-b"

    monkeypatch.setenv("LLM_API_KEY", "env-key")
    server_b.answer(output_a)
    assert live.post("/reviews", json=sample_case).status_code == 200
    assert server_b.authorizations[-1] == "Bearer env-key"

    monkeypatch.setenv("LLM_BASE_URL", server_a.base_url)
    monkeypatch.setenv("LLM_MODEL", "env-model")
    server_a.answer(output_a)
    assert live.post("/reviews", json=sample_case).status_code == 200
    assert server_a.requests == a_requests + 1
    assert server_a.authorizations[-1] == "Bearer env-key"
    assert server_a.bodies[-1]["model"] == "env-model"

    live_evidence = {
        "saved_a": {
            "base_url": saved_a.json()["base_url"],
            "model": saved_a.json()["model"],
        },
        "saved_b": {
            "base_url": saved_b.json()["base_url"],
            "model": saved_b.json()["model"],
        },
        "a_bearer": "Bearer key-a",
        "b_bearer": "Bearer key-b",
        "after_clear_auth": "",
        "env_key_auth": "Bearer env-key",
        "env_base_used_server_a": server_a.requests == a_requests + 1,
        "env_model": "env-model",
        "a_requests": server_a.requests,
        "b_requests": server_b.requests,
        "synthetic": True,
    }
    write_json(root, "live-byok.json", live_evidence)

    files = [
        "case.json",
        "base-a-review.json",
        "base-b-review.json",
        "agent-review.json",
        "agent-review.md",
        "confirm-review.json",
        "confirm-review.md",
        "agent-http-exchanges.json",
        "agent-plan.json",
        "edit-before.json",
        "edit-after.json",
        "edit-log.json",
        "edit-review.json",
        "failure-recovery.json",
        "live-byok.json",
    ]
    manifest = raw_manifest(root, files)
    write_json(root, "manifest.json", manifest)
    mismatches = verify_manifest(root, manifest)
    assert mismatches == []
    write_json(root, "manifest-verification.json", {"mismatches": mismatches, "files": len(files)})

    tamper = root / "tamper.json"
    tamper.write_bytes((root / "case.json").read_bytes())
    original = manifest["files"]["case.json"]
    tamper.write_bytes(tamper.read_bytes()[:-1] + bytes([tamper.read_bytes()[-1] ^ 1]))
    tamper_manifest = {"files": {"tamper.json": original}}
    tamper_mismatches = verify_manifest(root, tamper_manifest)
    assert len(tamper_mismatches) == 1
    write_json(root, "manifest-tamper-check.json", {"mismatches": tamper_mismatches})
    tamper.unlink()