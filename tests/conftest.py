"""Shared fixtures: a local synthetic model server and the sample case."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "review-attribution-case.json"


class ModelState:
    """Mutable state of the synthetic model endpoint."""

    def __init__(self) -> None:
        self.content: str = "{}"
        self.status: int = 200
        self.delay: float = 0.0
        self.requests: int = 0
        self.last_body: dict[str, Any] | None = None
        self.base_url: str = ""
        self.answers: list[str] = []
        self.bodies: list[dict[str, Any] | None] = []
        self.authorizations: list[str] = []
        self.paths: list[str] = []
        self.exchanges: list[dict[str, Any]] = []

    def answer(self, payload: dict[str, Any] | str) -> None:
        if isinstance(payload, str):
            self.content = payload
        else:
            self.content = json.dumps(payload, ensure_ascii=False)

    def queue(self, payloads: list[dict[str, Any] | str]) -> None:
        self.answers = [
            item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
            for item in payloads
        ]

    def fail(self, status: int) -> None:
        self.status = status
        self.content = "{}"


def _handler(state: ModelState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                state.last_body = json.loads(raw)
            except ValueError:
                state.last_body = None
            state.bodies.append(state.last_body)
            state.authorizations.append(self.headers.get("Authorization", ""))
            state.paths.append(self.path)
            state.requests += 1
            if state.delay:
                time.sleep(state.delay)
            content = state.answers.pop(0) if state.answers else state.content
            state.exchanges.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "request": state.last_body,
                    "response": content,
                }
            )
            body = json.dumps(
                {"choices": [{"message": {"content": content}}]}, ensure_ascii=False
            ).encode("utf-8")
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            return None

    return Handler


@pytest.fixture
def model_server() -> ModelState:
    state = ModelState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def server_factory():
    """Create independent synthetic endpoints for live BYOK tests."""
    created: list[tuple[ModelState, ThreadingHTTPServer, threading.Thread]] = []

    def make() -> ModelState:
        state = ModelState()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        state.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        created.append((state, server, thread))
        return state

    try:
        yield make
    finally:
        for _, server, thread in created:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


@pytest.fixture
def sample_case() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
