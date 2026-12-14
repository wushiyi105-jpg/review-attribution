"""BYOK runtime model settings for review-attribution (single-row SQLite)."""

from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from review_attribution.domain.model import (
    ModelConfig,
    ModelError,
    ModelNotConfigured,
    probe_model,
)
from review_attribution.domain.store import db_path

ENV_FIELDS = {
    "base_url": "LLM_BASE_URL",
    "model": "LLM_MODEL",
    "api_key": "LLM_API_KEY",
    "timeout": "LLM_TIMEOUT_SECONDS",
}


def _secret() -> bytes:
    salt = os.getenv("REVIEW_ATTRIBUTION_SETTINGS_SECRET", "review-attribution-local-settings")
    return hashlib.sha256(salt.encode("utf-8")).digest()


def _xor(data: bytes) -> bytes:
    key = _secret()
    return bytes(byte ^ key[index % len(key)] for index, byte in enumerate(data))


def seal(value: str) -> str:
    nonce = uuid.uuid4().bytes
    return "v1:" + base64.urlsafe_b64encode(nonce + _xor(value.encode("utf-8"))).decode("ascii")


def unseal(token: str) -> str:
    if not token.startswith("v1:"):
        raise ValueError("unsupported sealed key format")
    raw = base64.urlsafe_b64decode(token[3:].encode("ascii"))
    if len(raw) < 17:
        raise ValueError("sealed key is truncated")
    return _xor(raw[16:]).decode("utf-8")


def mask_key(value: str) -> str:
    if not value:
        return ""
    return "••••" + (value[-4:] if len(value) >= 4 else value)


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or db_path()
        if self.path.parent != Path("."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    base_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    key_sealed TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute("INSERT OR IGNORE INTO ai_settings (id, updated_at) VALUES (1, '')")
            conn.commit()

    def _row(self) -> tuple[str, str, str, str]:
        with sqlite3.connect(self.path) as conn:
            row = conn.execute(
                "SELECT base_url, model, key_sealed, updated_at FROM ai_settings WHERE id = 1"
            ).fetchone()
        return row or ("", "", "", "")

    def saved_values(self) -> dict[str, str]:
        base_url, model, sealed, _ = self._row()
        try:
            key = unseal(sealed) if sealed else ""
        except ValueError:
            key = ""
        return {"base_url": base_url, "model": model, "api_key": key}

    def resolved(self) -> dict[str, Any]:
        saved = self.saved_values()
        values: dict[str, Any] = {}
        sources: dict[str, str] = {}
        for field, env_name in ENV_FIELDS.items():
            env_value = (os.getenv(env_name) or "").strip()
            if env_value:
                values[field] = env_value
                sources[field] = "environment"
            elif field == "timeout":
                values[field] = "30"
                sources[field] = "default"
            elif saved.get(field):
                values[field] = saved[field]
                sources[field] = "database"
            else:
                values[field] = ""
                sources[field] = "unset"
        return {"values": values, "sources": sources, "saved": saved}

    def save(self, base_url: str, model: str, api_key: str | None) -> dict[str, Any]:
        sealed = self._row()[2]
        if api_key is not None and api_key.strip():
            sealed = seal(api_key.strip())
        stamp = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE ai_settings SET base_url = ?, model = ?, key_sealed = ?, updated_at = ? "
                "WHERE id = 1",
                (base_url.strip(), model.strip(), sealed, stamp),
            )
            conn.commit()
        return self.view()

    def clear_key(self) -> dict[str, Any]:
        stamp = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "UPDATE ai_settings SET key_sealed = '', updated_at = ? WHERE id = 1",
                (stamp,),
            )
            conn.commit()
        return self.view()

    def view(self) -> dict[str, Any]:
        resolved = self.resolved()
        values = resolved["values"]
        saved = resolved["saved"]
        sources = resolved["sources"]
        try:
            timeout = float(values["timeout"] or 30)
        except (TypeError, ValueError):
            timeout = 30.0
        key = str(values["api_key"] or "")
        configured_sources = {sources["base_url"], sources["model"], sources["api_key"]}
        if configured_sources == {"environment"}:
            source = "environment"
        elif "environment" in configured_sources and (
            "database" in configured_sources or "unset" in configured_sources
        ):
            source = "mixed"
        elif "database" in configured_sources:
            source = "database"
        else:
            source = "unset"
        return {
            "base_url": str(values["base_url"] or ""),
            "model": str(values["model"] or ""),
            "key_masked": mask_key(key),
            "has_key": bool(key),
            "timeout": timeout,
            "updated_at": self._row()[3],
            "source": source,
            "sources": sources,
            "env_fields": list(ENV_FIELDS.values()),
            "saved": {
                "base_url": saved["base_url"],
                "model": saved["model"],
                "key_masked": mask_key(saved["api_key"]),
                "has_key": bool(saved["api_key"]),
            },
        }


def save_settings(base_url: str, model: str, api_key: str | None = None) -> dict[str, Any]:
    if not base_url.strip() or not model.strip():
        raise ValueError("base_url 与 model 均不能为空")
    return SettingsStore().save(base_url, model, api_key)


def clear_key() -> dict[str, Any]:
    return SettingsStore().clear_key()


def settings_view() -> dict[str, Any]:
    return SettingsStore().view()


def effective_config() -> ModelConfig:
    """Resolve live values on every call; environment non-empty fields win."""
    resolved = SettingsStore().resolved()
    values = resolved["values"]
    base_url = str(values.get("base_url") or "").strip().rstrip("/")
    model = str(values.get("model") or "").strip()
    if not base_url or not model:
        raise ModelNotConfigured("LLM_BASE_URL 与 LLM_MODEL 必须配置；未配置时不会生成正式结果")
    try:
        timeout = float(values.get("timeout") or 30)
    except (TypeError, ValueError):
        timeout = 30.0
    if timeout <= 0:
        timeout = 30.0
    return ModelConfig(
        base_url=base_url,
        model=model,
        api_key=str(values.get("api_key") or ""),
        timeout=timeout,
    )


def probe_saved() -> dict[str, Any]:
    config = effective_config()
    if not config.base_url:
        raise ModelNotConfigured("尚未保存模型地址")
    result = probe_model(config=config)
    if result.get("status") == "failed":
        raise ModelError(str(result.get("detail", "probe failed")))
    return result


def apply_env() -> None:
    """Compatibility shim: configuration is resolved live, never injected globally."""
    return None