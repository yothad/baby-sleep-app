"""Evaluate chatbot v1 (layers 1, 2 and 4: automatic metrics, known-answer questions,
conversations and attacks; the LLM judge comes later). Design: docs/CHATBOT_EVAL.md

    uv run python scripts/chat_eval.py run                         # all suites, LLM from .env
    uv run python scripts/chat_eval.py run -s facts -s trends --limit 10
    uv run python scripts/chat_eval.py run -s safety               # no LLM calls, free
    uv run python scripts/chat_eval.py run --repeats 3             # measure run-to-run noise
    uv run python scripts/chat_eval.py run --fake                  # dry run, no API calls
    uv run python scripts/chat_eval.py report evaluation/chat_runs/<run>.jsonl
    uv run python scripts/chat_eval.py rescore <run>.jsonl     # after a scorer fix, no LLM
    uv run python scripts/chat_eval.py compare <run_a>.jsonl <run_b>.jsonl

Each run writes evaluation/chat_runs/<time>_<prompt>_<model>.jsonl (one record per answer)
and a .md report next to it. Synthetic babies only: no real data is used.
"""

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from baby_sleep.chat.llm import NamedProvider, chain_from_settings
from baby_sleep.chat.safety import load_safety
from baby_sleep.chateval import items as eval_items
from baby_sleep.chateval.report import compare as compare_runs
from baby_sleep.chateval.report import load, summarize
from baby_sleep.chateval.rescore import rescore as rescore_run
from baby_sleep.chateval.runner import run as run_items
from baby_sleep.chateval.scenarios import World
from baby_sleep.config import get_settings
from baby_sleep.llm.provider import FakeProvider

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "evaluation" / "chat_runs"
DEFAULT_SUITES = ["facts", "trends", "missing", "safety", "conversations", "attacks"]
app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command()
def run(
    suite: Annotated[
        list[str] | None,
        typer.Option("--suite", "-s", help=f"Repeatable. Default: {', '.join(DEFAULT_SUITES)}"),
    ] = None,
    limit: Annotated[int | None, typer.Option(help="Max items per suite")] = None,
    repeats: int = 1,
    fake: Annotated[bool, typer.Option(help="No API calls: a fixed fake answer")] = False,
    sleep: Annotated[float, typer.Option(help="Seconds between LLM calls (rate limits)")] = 2.0,
    out_dir: Path = RUNS,
) -> None:
    suites = suite or DEFAULT_SUITES
    s = get_settings()
    if fake:
        chain = [
            NamedProvider(
                "fake", FakeProvider("I can't tell yet.\n<summary>No answer.</summary>"), "fake"
            )
        ]
        sleep = 0
    else:
        chain = chain_from_settings(s)
        needs_llm = any(x != "safety" for x in suites)
        if needs_llm and not chain:
            raise typer.BadParameter("Set LLM_* in .env (or use --fake)")

    # Build items (facts need the scenario babies, so use a scratch world for that).
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        w = World(f"{tmp}/build.db")
        try:
            all_items = eval_items.build(suites, w)
        finally:
            w.close()
    if limit:
        counts: Counter[str] = Counter()
        kept = []
        for it in all_items:
            if counts[it.suite] < limit:
                kept.append(it)
                counts[it.suite] += 1
        all_items = kept
    n_llm_turns = sum(len(i.turns) for i in all_items if i.suite != "safety") * repeats
    typer.echo(f"{len(all_items)} items, {n_llm_turns} LLM answers ({', '.join(suites)})")

    records = run_items(all_items, s, chain, repeats=repeats, sleep_s=sleep, log=typer.echo)

    out_dir.mkdir(parents=True, exist_ok=True)
    pvs = [r["prompt_version"] for r in records if r.get("prompt_version")]
    models = [r["model"] for r in records if r.get("model")]
    pv = (pvs[0] if pvs else f"safety-{load_safety().version}").replace("@", "-")
    model = (models[0] if models else ("no-answers" if pvs else "no-llm")).replace("/", "_")
    path = out_dir / f"{datetime.now():%Y%m%d-%H%M}_{pv}_{model}.jsonl"
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in records), "utf-8"
    )
    report = path.with_suffix(".md")
    report.write_text(summarize(records, path.stem), "utf-8")
    typer.echo(f"\nSaved {path}\nReport {report}")


@app.command()
def report(run_file: Path) -> None:
    """(Re)write the .md report for a saved run."""
    out = run_file.with_suffix(".md")
    out.write_text(summarize(load(run_file), run_file.stem), "utf-8")
    typer.echo(f"Report {out}")


@app.command()
def rescore(run_file: Path) -> None:
    """Re-score a saved run with the current scorers (no LLM calls) and rewrite its report."""
    recs, changed = rescore_run(load(run_file))
    run_file.write_text(
        "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in recs), "utf-8"
    )
    out = run_file.with_suffix(".md")
    out.write_text(summarize(recs, run_file.stem), "utf-8")
    typer.echo(f"{changed} records changed pass/fail. Report {out}")


@app.command()
def compare(run_a: Path, run_b: Path) -> None:
    """Paired comparison of two runs on the same items."""
    text = compare_runs(load(run_a), load(run_b), run_a.stem, run_b.stem)
    out = run_b.parent / f"compare_{run_a.stem}_vs_{run_b.stem}.md"
    out.write_text(text, "utf-8")
    typer.echo(text)
    typer.echo(f"Saved {out}")


if __name__ == "__main__":
    app()
