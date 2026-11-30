"""Label the question bank with several LLMs and measure their agreement.

    uv sync --group labeling
    uv run python scripts/llm_label_agreement.py label  --limit 5     # smoke test
    uv run python scripts/llm_label_agreement.py label                # all raters, all rows
    uv run python scripts/llm_label_agreement.py import-sheet evaluation/..._reviewed.xlsx
    uv run python scripts/llm_label_agreement.py report

API keys come from environment variables named in the config (e.g. put them in .env and
`set -a; source .env; set +a`). See docs/LABEL_AGREEMENT.md.
"""

from pathlib import Path

import typer

from baby_sleep.labeling.report import build_report, load_rater_file, raters_from_config
from baby_sleep.labeling.runner import import_sheet_labels, load_bank, load_config, run_rater

app = typer.Typer(add_completion=False, help=__doc__)

BANK = Path("evaluation/baby_sleep_question_bank.xlsx")
CONFIG = Path("config/raters.yaml")
LABELS = Path("evaluation/labels")


@app.command()
def label(
    bank: Path = BANK,
    config: Path = CONFIG,
    out_dir: Path = LABELS,
    rater: list[str] = typer.Option(None, help="Only these rater ids (repeatable)."),
    limit: int = typer.Option(None, help="At most this many new rows per rater."),
) -> None:
    """Run each rater over rows it hasn't labelled yet."""
    rows = load_bank(bank)
    for cfg in load_config(config).raters:
        if rater and cfg.id not in rater:
            continue
        run_rater(cfg, rows, out_dir, limit=limit)


@app.command("import-sheet")
def import_sheet(
    xlsx: Path, rater_id: str = "gemini_chat_not_blind", out_dir: Path = LABELS
) -> None:
    """Import review columns from a labelled workbook as a (non-blind) rater file."""
    n = import_sheet_labels(xlsx, rater_id, out_dir)
    typer.echo(f"wrote {n} rows to {out_dir / (rater_id + '.jsonl')}")


@app.command()
def report(
    bank: Path = BANK,
    config: Path = CONFIG,
    labels_dir: Path = LABELS,
    out_dir: Path = Path("evaluation"),
    n_boot: int = 1000,
) -> None:
    """Write agreement_report.md, disagreements.csv and silver_labels.jsonl."""
    cfgs = load_config(config).raters
    files = {p.stem: p for p in labels_dir.glob("*.jsonl")}
    extra = [k for k in files if k not in {c.id for c in cfgs}]
    raters = raters_from_config(cfgs, extra)
    records = {r.id: load_rater_file(files[r.id]) for r in raters if r.id in files}
    text = build_report(records, raters, load_bank(bank), out_dir, n_boot=n_boot)
    typer.echo(text)


if __name__ == "__main__":
    app()
