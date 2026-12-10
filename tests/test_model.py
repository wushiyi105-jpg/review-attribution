"""Model client: configuration, transport failures and strict JSON parsing."""
from __future__ import annotations

import json
from typing import Any

import pytest

from review_attribution.domain.facts import build_facts
from review_attribution.domain.model import (
    HttpTransport,
    ModelConfig,
    ModelHTTPError,
    ModelNotConfigured,
    ModelOutputError,
    ModelTimeout,
    call_model,
    config_from_env,
    parse_output,
)
from tests.fixture_model import build_output


def test_missing_config_fails_loudly() -> None:
    with pytest.raises(ModelNotConfigured):
        config_from_env({})
    with pytest.raises(ModelNotConfigured):
        config_from_env({"LLM_BASE_URL": "http://x/v1"})


def test_env_config_reads_timeout() -> None:
    config = config_from_env(
        {"LLM_BASE_URL": "http://x/v1/", "LLM_MODEL": "m", "LLM_TIMEOUT_SECONDS": "7"}
    )
    assert config.base_url == "http://x/v1"
    assert config.timeout == 7.0


def test_parse_output_accepts_fenced_json() -> None:
    payload = {"summary": "x", "attributions": [], "quotes": [], "actions": []}
    text = "```json\n" + json.dumps(payload) + "\n```"
    assert parse_output(text) == payload


@pytest.mark.parametrize(
    "payload",
    [
        {"summary": "x", "attributions": [], "quotes": []},
        {"summary": "x", "attributions": [], "quotes": [], "actions": [], "extra": 1},
        {"summary": "x", "attributions": {}, "quotes": [], "actions": []},
    ],
)
def test_parse_output_rejects_wrong_shape(payload: dict[str, Any]) -> None:
    with pytest.raises(ModelOutputError):
        parse_output(json.dumps(payload))


def test_parse_output_rejects_non_json() -> None:
    with pytest.raises(ModelOutputError):
        parse_output("not json")


def test_timeout_is_explicit(model_server: Any) -> None:
    model_server.delay = 0.8
    transport = HttpTransport(0.15)
    with pytest.raises(ModelTimeout):
        transport.post(
            f"{model_server.base_url}/chat/completions",
            {"Content-Type": "application/json"},
            {"model": "m", "messages": []},
        )


def test_http_error_is_explicit(model_server: Any) -> None:
    model_server.fail(500)
    transport = HttpTransport(2.0)
    with pytest.raises(ModelHTTPError):
        transport.post(
            f"{model_server.base_url}/chat/completions",
            {"Content-Type": "application/json"},
            {"model": "m", "messages": []},
        )


def test_call_model_sends_facts_and_counts_requests(
    sample_case: dict[str, Any], model_server: Any
) -> None:
    facts = build_facts(sample_case)
    model_server.answer(build_output(facts))
    config = ModelConfig(
        base_url=model_server.base_url, model="synthetic-model", api_key="", timeout=5.0
    )
    output, requests = call_model(
        sample_case, facts, config=config, transport=HttpTransport(5.0)
    )
    assert requests == 1
    assert output["attributions"]
    body = model_server.last_body or {}
    assert body["model"] == "synthetic-model"
    assert body["temperature"] == 0
    system = body["messages"][0]["content"]
    user = body["messages"][1]["content"]
    assert "aspect_id" in system
    assert "R-001" in user
    assert "R-009" not in user  # positive reviews never reach the model as candidates
