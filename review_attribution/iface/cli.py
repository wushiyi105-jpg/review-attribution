"""Typer command line for review-attribution."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from review_attribution import __version__
from review_attribution.domain import ai_settings, store
from review_attribution.domain.engine import (
    CaseValidationError,
    GateRejected,
    apply_edits,
    build_draft,
    confirm_review,
    load_case,
    run_agent_review,
    run_review,
)
from review_attribution.domain.model import ModelError
from review_attribution.domain.plan import PlanError

app = typer.Typer(help="差评归因：B 端商家侧，把差评归成原因并给出改进清单")
console = Console()


def default_db() -> Path:
    return Path(os.environ.get("REVIEW_ATTRIBUTION_DB") or "build/review-attribution.sqlite3")


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write a model-pending draft with hard facts."""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = draft["hard_fact_summary"]
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print(
        f"有效评论 {summary['valid']} 条，差评 {summary['negatives']} 条，"
        f"维度 {summary['aspects']} 个（系统性 {summary['systemic']} 个）"
    )
    console.print("状态：model_pending（阶段 A，尚未调用模型）")


@app.command()
def run(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """Call the runtime model, run seven gate families and persist the reason tree."""
    try:
        case = load_case(input_path)
        review = run_review(case)
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except (ModelError, GateRejected) as exc:
        console.print(f"[red]模型失败或门禁未通过：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(db or default_db())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = review["hard_facts"]["counts"]
    console.print(f"[green]复核 {review['review_id']} 已生成[/green]")
    console.print(
        f"有效评论 {counts['valid']} 条｜差评 {counts['negatives']} 条｜"
        f"维度 {counts['aspects']} 个｜门禁 {len(review['gate']['checks'])} 项全过"
    )


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """Run the tool-or-final planner, gates and persist the reason tree."""
    try:
        case = load_case(input_path)
        review = run_agent_review(case)
    except CaseValidationError as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except (ModelError, GateRejected, PlanError) as exc:
        console.print(f"[red]模型、门禁或规划失败：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(db or default_db())
    try:
        store.save_review(conn, review)
    finally:
        conn.close()
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = review["plan_summary"]
    console.print(f"[green]复核 {review['review_id']} 已生成（规划模式）[/green]")
    console.print(
        f"步骤 {summary['step_count']}｜工具 {summary['tool_calls']}｜"
        f"门禁 {len(review['gate']['checks'])} 项全过"
    )


def _load(db: Path, review_id: str) -> dict:
    conn = store.connect(db)
    try:
        review = store.get_review(conn, review_id)
    finally:
        conn.close()
    if review is None:
        console.print(f"[red]未找到复核：{review_id}[/red]")
        raise typer.Exit(1)
    return review


@app.command()
def show(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Print the stored reason tree."""
    review = _load(db or default_db(), review_id)
    console.print(review["reason_tree_markdown"])


@app.command()
def export(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Export the markdown reason tree."""
    review = _load(db or default_db(), review_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(review["reason_tree_markdown"] + "\n", encoding="utf-8")
    console.print(f"[green]已导出：{out}[/green]")


@app.command()
def revise(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    actions_file: Annotated[Path, typer.Option("--actions", exists=True, dir_okay=False)],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Replace the improvement list (gate is re-run) and store a new version."""
    review = _load(db or default_db(), review_id)
    payload = json.loads(actions_file.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("actions")
    try:
        edited = apply_edits(review, actions=payload)
    except (GateRejected, ValueError) as exc:
        console.print(f"[red]改写未通过门禁：{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(db or default_db())
    try:
        store.save_review(conn, edited)
    finally:
        conn.close()
    console.print(f"[green]已生成新版本：{edited['review_id']}[/green]")


@app.command()
def confirm(
    review_id: Annotated[str, typer.Option("--review", "-r")],
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
) -> None:
    """Confirm a stored reason tree after digest verification."""
    target = db or default_db()
    review = _load(target, review_id)
    try:
        confirmed = confirm_review(review)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(3) from exc
    conn = store.connect(target)
    try:
        store.save_review(conn, confirmed)
    finally:
        conn.close()
    console.print(f"[green]已确认：{confirmed['review_id']}[/green]")


@app.command()
def history(
    db: Annotated[Path | None, typer.Option("--db", dir_okay=False)] = None,
    limit: Annotated[int, typer.Option("--limit")] = 20,
) -> None:
    """List stored reason trees."""
    conn = store.connect(db or default_db())
    try:
        items = store.list_reviews(conn, limit=limit)
    finally:
        conn.close()
    table = Table("复核编号", "状态", "差评", "维度", "系统性")
    for item in items:
        table.add_row(
            item["review_id"],
            item["status"],
            str(item["negatives"]),
            str(item["aspects"]),
            str(item["systemic"]),
        )
    console.print(table)


@app.command("settings-show")
def settings_show() -> None:
    """Show effective model settings with a masked key."""
    view = ai_settings.settings_view()
    console.print(json.dumps(view, ensure_ascii=False, indent=2))


@app.command("settings-set")
def settings_set(
    base_url: Annotated[str, typer.Option("--base-url")],
    model: Annotated[str, typer.Option("--model")],
    api_key: Annotated[str | None, typer.Option("--api-key")] = None,
) -> None:
    """Save BYOK settings into the single-row SQLite store."""
    try:
        view = ai_settings.save_settings(base_url, model, api_key)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    console.print(f"[green]已保存[/green] key={view['key_masked']} source={view['source']}")


@app.command("settings-clear")
def settings_clear() -> None:
    """Delete the stored API key (URL and model remain)."""
    view = ai_settings.clear_key()
    console.print(f"[green]密钥已清除[/green] has_key={view['has_key']}")


@app.command("settings-probe")
def settings_probe() -> None:
    """Probe the saved model endpoint with one request."""
    try:
        result = ai_settings.probe_saved()
    except ModelError as exc:
        console.print(f"[red]探测失败：{exc}[/red]")
        raise typer.Exit(3) from exc
    console.print(f"[green]探测成功[/green] {result}")


@app.command()
def doctor() -> None:
    """Report package, sample and model configuration availability."""
    root = Path(__file__).resolve().parents[2]
    sample = root / "examples" / "review-attribution-case.json"
    view = ai_settings.settings_view()
    console.print(f"package=review_attribution version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    configured = bool(view["base_url"]) and bool(view["model"])
    console.print(f"model_config={'ok' if configured else 'missing'} source={view['source']}")
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
