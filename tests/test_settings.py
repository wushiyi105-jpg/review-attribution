"""RA-R2: every surface resolves live effective configuration, never global env injection."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from review_attribution.domain import ai_settings
from review_attribution.domain.engine import run_review
from review_attribution.domain.facts import build_facts
from review_attribution.domain.model import HttpTransport, ModelConfig, resolve_config
from tests.fixture_model import build_output


def clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)


def test_saved_values_are_used_when_env_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    saved = ai_settings.save_settings("http://saved.example/v1", "saved-model", "saved-key")
    assert saved["base_url"] == "http://saved.example/v1"
    assert saved["saved"]["model"] == "saved-model"
    config = resolve_config()
    assert config.base_url == "http://saved.example/v1"
    assert config.model == "saved-model"
    assert config.api_key == "saved-key"
    assert config.timeout == 30.0
    assert saved["sources"]["base_url"] == "database"


def test_non_empty_env_wins_per_field_and_clear_does_not_touch_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    ai_settings.save_settings("http://saved.example/v1", "saved-model", "saved-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://env.example/v1/")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    config = resolve_config()
    assert config.base_url == "http://env.example/v1"
    assert config.model == "env-model"
    assert config.api_key == "env-key"
    view = ai_settings.settings_view()
    assert view["sources"]["base_url"] == "environment"
    assert view["sources"]["model"] == "environment"
    assert view["sources"]["api_key"] == "environment"
    assert view["saved"]["base_url"] == "http://saved.example/v1"
    ai_settings.clear_key()
    assert os.environ["LLM_API_KEY"] == "env-key"
    assert resolve_config().api_key == "env-key"
    assert ai_settings.settings_view()["saved"]["has_key"] is False


def test_clear_removes_saved_key_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    ai_settings.save_settings("http://saved.example/v1", "saved-model", "saved-key")
    ai_settings.clear_key()
    config = resolve_config()
    assert config.base_url == "http://saved.example/v1"
    assert config.model == "saved-model"
    assert config.api_key == ""
    assert ai_settings.settings_view()["saved"]["key_masked"] == ""


def test_timeout_is_float_and_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    ai_settings.save_settings("http://saved.example/v1", "saved-model")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "7")
    assert resolve_config().timeout == 7.0
    assert isinstance(resolve_config().timeout, float)


def test_probe_uses_live_saved_config(
    model_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    model_server.answer({"ok": True})
    ai_settings.save_settings(model_server.base_url, "probe-model", "probe-key")
    result = ai_settings.probe_saved()
    assert result["status"] == "ok"
    assert result["model"] == "probe-model"
    assert model_server.authorizations[-1] == "Bearer probe-key"
    assert model_server.bodies[-1]["model"] == "probe-model"


def test_apply_env_is_a_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    monkeypatch.setenv("REVIEW_ATTRIBUTION_DB", str(tmp_path / "settings.db"))
    ai_settings.save_settings("http://saved.example/v1", "saved-model", "saved-key")
    before = dict(os.environ)
    ai_settings.apply_env()
    assert dict(os.environ) == before


def test_run_review_uses_explicit_config_without_env(
    sample_case: dict[str, Any], model_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_env(monkeypatch)
    model_server.answer(build_output(build_facts(sample_case)))
    review = run_review(
        sample_case,
        config=ModelConfig(
            base_url=model_server.base_url,
            model="explicit",
            api_key="explicit-key",
            timeout=5.0,
        ),
        transport=HttpTransport(5.0),
    )
    assert review["status"] == "validated"
    assert model_server.bodies[-1]["model"] == "explicit"
    assert model_server.authorizations[-1] == "Bearer explicit-key"