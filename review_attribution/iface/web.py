"""FastAPI entry point for review-attribution."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from review_attribution import __version__
from review_attribution.domain import store
from review_attribution.domain.engine import (
    CaseValidationError,
    GateRejected,
    apply_edits,
    confirm_review,
    run_review,
)
from review_attribution.domain.model import ModelError

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PATH = ROOT / "examples" / "review-attribution-case.json"

app = FastAPI(title="差评归因", version=__version__)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[1] / "templates"))


def db_path() -> Path:
    return Path(os.environ.get("REVIEW_ATTRIBUTION_DB") or "build/review-attribution.sqlite3")


def _load(review_id: str) -> dict[str, Any]:
    conn = store.connect(db_path())
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        raise HTTPException(status_code=404, detail="复核不存在")
    return review


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "差评归因",
            "difference": "B 端商家侧，非 C 端看评价",
            "model_task": "对真实评论做语义归因、选择代表引用并提出改进任务",
            "artifact": "差评原因树与改进清单",
            "stage": "B · 模型真实参与，七类门禁",
        },
    )


@app.post("/intake")
def intake(case: dict[str, Any]) -> dict[str, Any]:
    from review_attribution.domain.engine import build_draft

    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/reviews")
def create_review(case: dict[str, Any]) -> dict[str, Any]:
    try:
        review = run_review(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ModelError, GateRejected) as exc:
        raise HTTPException(status_code=502, detail=f"模型失败或门禁未通过：{exc}") from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    return review


@app.get("/reviews")
def list_reviews() -> list[dict[str, Any]]:
    conn = store.connect(db_path())
    try:
        return store.list_reviews(conn)
    finally:
        conn.close()


@app.get("/reviews/{review_id}")
def get_review(review_id: str) -> dict[str, Any]:
    return _load(review_id)


@app.get("/reviews/{review_id}/card", response_class=PlainTextResponse)
def get_card(review_id: str) -> str:
    return _load(review_id)["reason_tree_markdown"]


@app.post("/reviews/{review_id}/edits")
def edit_review(review_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    review = _load(review_id)
    try:
        edited = apply_edits(review, actions=payload.get("actions"))
    except (GateRejected, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, edited)
    finally:
        conn.close()
    return edited


@app.post("/reviews/{review_id}/confirm")
def confirm(review_id: str) -> dict[str, Any]:
    review = _load(review_id)
    try:
        confirmed = confirm_review(review)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    conn = store.connect(db_path())
    try:
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    return confirmed


@app.get("/sample")
def sample() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
