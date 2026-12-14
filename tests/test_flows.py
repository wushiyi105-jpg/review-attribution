"""End-to-end flows: model run, persistence, edit, confirm, CLI and web."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from review_attribution.domain import store
from review_attribution.domain.engine import apply_edits, confirm_review, run_review
from review_attribution.domain.facts import build_facts
from review_attribution.domain.gate import GateRejected
from review_attribution.domain.model import HttpTransport, ModelConfig
from review_attribution.iface.cli import app as cli_app
from review_attribution.iface.web import app as web_app
from tests.fixture_model import build_output

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "review-attribution-case.json"
runner = CliRunner()


def config(server: Any) -> ModelConfig:
    return ModelConfig(base_url=server.base_url, model="synthetic-model", api_key="", timeout=5.0)


def make_review(sample_case: dict[str, Any], server: Any) -> dict[str, Any]:
    server.answer(build_output(build_facts(sample_case)))
    return run_review(sample_case, config=config(server), transport=HttpTransport(5.0))


def test_run_review_produces_validated_tree(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    review = make_review(sample_case, model_server)
    assert review["status"] == "validated"
    assert review["gate"]["passed"] is True
    assert review["review_id"].startswith("RA-")
    assert review["model_output"]["attributions"]
    assert "差评原因树与改进清单" in review["reason_tree_markdown"]
    text = review["reason_tree_markdown"]
    assert "## 三、原因树" in text
    assert review["hard_facts"]["counts"]["negatives"] == 9
    assert len(review["input_sha256"]) == 64
    evidence_path = os.environ.get("REVIEW_ATTRIBUTION_SYNTHETIC_EVIDENCE")
    if evidence_path:
        evidence = {
            "artifact_kind": review["artifact_kind"],
            "counts": review["hard_facts"]["counts"],
            "final_sha256": review["final_sha256"],
            "gate_checks": len(review["gate"]["checks"]),
            "gate_passed": review["gate"]["passed"],
            "hard_facts_sha256": review["hard_facts_sha256"],
            "http_requests": 1,
            "input_sha256": review["input_sha256"],
            "model_output_sha256": review["model_output_sha256"],
            "model_run_status": review["status"],
            "quotes": len(review["model_output"]["quotes"]),
            "review_id": review["review_id"],
            "synthetic": True,
            "top_aspects": review["hard_facts"]["top_aspects"],
        }
        target = Path(evidence_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def test_run_review_rejects_invalid_model_answer(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    facts = build_facts(sample_case)
    broken = build_output(facts)
    broken["quotes"][0]["text"] = "编造的一条差评原话，根本不在评论里。"
    model_server.answer(broken)
    with pytest.raises(GateRejected):
        run_review(sample_case, config=config(model_server), transport=HttpTransport(5.0))


def test_store_upsert_keeps_latest_version(
    sample_case: dict[str, Any], model_server: Any, tmp_path: Path
) -> None:
    review = make_review(sample_case, model_server)
    conn = store.connect(tmp_path / "reviews.db")
    try:
        store.save_review(conn, review)
        actions = [
            {
                "aspect_id": item["aspect_id"],
                "owner": "物流" if item["aspect_id"] == "A-LOGISTICS" else item["owner"],
                "priority": item["priority"],
                "task": item["task"] + "（改版）",
                "success_check": item["success_check"],
            }
            for item in review["model_output"]["actions"]
        ]
        edited = apply_edits(review, actions=actions)
        assert edited["review_id"] != review["review_id"]
        store.save_review(conn, edited)
        assert store.count_reviews(conn) == 1
        assert store.get_review(conn, edited["review_id"]) is not None
        assert store.get_review(conn, review["review_id"]) is None
        assert store.get_by_input(conn, review["input_sha256"]) is not None
    finally:
        conn.close()


def test_edit_reruns_gates(sample_case: dict[str, Any], model_server: Any) -> None:
    review = make_review(sample_case, model_server)
    with pytest.raises(GateRejected):
        apply_edits(
            review,
            actions=[{"aspect_id": "A-SPEC", "owner": "运营", "priority": "P1",
                      "task": "改", "success_check": "短"}],
        )
    successful = [
        {
            "aspect_id": item["aspect_id"],
            "owner": item["owner"],
            "priority": item["priority"],
            "task": item["task"] + "（已排期到本周五）",
            "success_check": item["success_check"],
        }
        for item in review["model_output"]["actions"]
    ]
    edited = apply_edits(review, actions=successful)
    assert edited["edited"] is True
    assert edited["final_sha256"] != review["final_sha256"]
    assert edited["gate"]["passed"] is True


def test_confirm_checks_digest(sample_case: dict[str, Any], model_server: Any) -> None:
    review = make_review(sample_case, model_server)
    confirmed = confirm_review(review)
    assert confirmed["status"] == "confirmed"
    tampered = dict(review)
    tampered["model_output"] = json.loads(json.dumps(review["model_output"]))
    tampered["model_output"]["summary"] = "被改过的内容" + "啊" * 90
    with pytest.raises(ValueError):
        confirm_review(tampered)


def test_web_flow_with_synthetic_model(
    sample_case: dict[str, Any], model_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "web.db"))
    model_server.answer(build_output(build_facts(sample_case)))
    client = TestClient(web_app)
    assert client.get("/healthz").json()["status"] == "ok"
    response = client.post("/reviews", json=sample_case)
    assert response.status_code == 200, response.text
    review_id = response.json()["review_id"]
    card = client.get(f"/reviews/{review_id}/card")
    assert card.status_code == 200
    assert "差评原因树与改进清单" in card.text
    detail = client.get(f"/reviews/{review_id}").json()
    actions = detail["model_output"]["actions"]
    edited = client.post(f"/reviews/{review_id}/edits", json={"actions": actions})
    assert edited.status_code == 200, edited.text
    new_id = edited.json()["review_id"]
    assert client.get(f"/reviews/{new_id}").status_code == 200
    confirmed = client.post(f"/reviews/{new_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    listed = client.get("/reviews").json()
    assert len(listed) == 1
    assert client.get("/sample").json()["case_id"] == sample_case["case_id"]


def test_web_reports_missing_model_config(
    sample_case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "web.db"))
    client = TestClient(web_app)
    response = client.post("/reviews", json=sample_case)
    assert response.status_code == 502
    assert "模型失败" in response.json()["detail"]


def test_cli_run_without_model_exits_three(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    result = runner.invoke(
        cli_app, ["run", "--input", str(SAMPLE), "--db", str(tmp_path / "cli.db")]
    )
    assert result.exit_code == 3
    assert "模型失败" in result.output


def test_cli_roundtrip_with_synthetic_model(
    model_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sample_case: dict[str, Any]
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", model_server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-model")
    model_server.answer(build_output(build_facts(sample_case)))
    db = tmp_path / "cli.db"
    payload = tmp_path / "review.json"
    result = runner.invoke(
        cli_app, ["run", "--input", str(SAMPLE), "--db", str(db), "--out", str(payload)]
    )
    assert result.exit_code == 0, result.output
    review = json.loads(payload.read_text(encoding="utf-8"))
    shown = runner.invoke(cli_app, ["show", "-r", review["review_id"], "--db", str(db)])
    assert shown.exit_code == 0
    assert "差评原因树与改进清单" in shown.output
    tree_path = tmp_path / "tree.md"
    exported = runner.invoke(
        cli_app, ["export", "-r", review["review_id"], "--db", str(db), "--out", str(tree_path)]
    )
    assert exported.exit_code == 0
    assert "改进清单" in tree_path.read_text(encoding="utf-8")
    confirmed = runner.invoke(cli_app, ["confirm", "-r", review["review_id"], "--db", str(db)])
    assert confirmed.exit_code == 0
    history = runner.invoke(cli_app, ["history", "--db", str(db)])
    assert history.exit_code == 0
    assert review["review_id"] in history.output
