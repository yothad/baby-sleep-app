"""Compare rater files: agreement per column, pairwise kappa, self-consistency, a list of
rows the raters disagree on, and majority-vote ("silver") labels.

Which raters count:
* blind raters (``blind: true``) that are not repeats -> the panel used for alpha, Fleiss
  and the majority vote;
* repeats (``repeat_of``) -> only compared with their original (self-consistency);
* non-blind files (e.g. labels made while seeing the draft's flags) -> compared with the
  panel's majority, never part of it.
"""

import csv
import json
import math
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from baby_sleep.labeling.agreement import (
    Ratings,
    Weights,
    bootstrap_ci,
    cohen_kappa,
    fleiss_kappa,
    krippendorff_alpha,
    majority,
    percent_agreement,
)
from baby_sleep.labeling.rubric import COLUMNS, Column
from baby_sleep.labeling.runner import BankRow, RaterConfig

Labels = dict[str, dict[str, str | None]]  # rater -> item id -> label


class RaterInfo(BaseModel):
    id: str
    blind: bool = True
    repeat_of: str | None = None


def load_rater_file(path: Path) -> dict[str, dict[str, Any]]:
    """Latest successful record per item id."""
    out: dict[str, dict[str, Any]] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                if rec.get("error") is None:
                    out[rec["id"]] = rec
    return out


def _fmt(x: float) -> str:
    return "n/a" if math.isnan(x) else f"{x:.2f}"


def _weights(col: Column) -> Weights:
    return "quadratic" if col.level == "ordinal" else "none"


def build_report(
    records: dict[str, dict[str, dict[str, Any]]],
    raters: list[RaterInfo],
    bank: list[BankRow],
    out_dir: Path,
    n_boot: int = 1000,
) -> str:
    """Write agreement_report.md, disagreements.csv and silver_labels.jsonl; return the report."""
    out_dir.mkdir(parents=True, exist_ok=True)
    panel = [r.id for r in raters if r.blind and r.repeat_of is None and r.id in records]
    repeats = [r for r in raters if r.repeat_of and r.id in records and r.repeat_of in records]
    outside = [r.id for r in raters if not r.blind and r.id in records]
    if len(panel) < 2:
        raise ValueError(f"need at least two blind raters with labels, have {panel}")
    ids = [row.id for row in bank if any(row.id in records[r] for r in panel)]
    complete = [i for i in ids if all(i in records[r] for r in panel)]

    def grid(col: str, who: list[str], items: list[str]) -> list[list[str | None]]:
        return [[records[r].get(i, {}).get(col) for r in who] for i in items]

    lines = [
        "# LLM label agreement report",
        "",
        f"Panel (blind raters): {', '.join(panel)}. Items labelled by at least two: "
        f"{len(ids)}; by every panel rater: {len(complete)}.",
        "",
        "Agreement between models measures how *consistent* a label is, not whether it is "
        "*right*: models can share the same blind spots. Use it to find unclear label "
        "definitions and rows that need a human look.",
        "",
        "## Agreement per column",
        "",
        "| Column | Scale | Raw agreement | Krippendorff alpha (95% CI) | Fleiss kappa | "
        "Label counts (all panel ratings) |",
        "|---|---|---|---|---|---|",
    ]
    for col in COLUMNS:
        g = grid(col.name, panel, ids)

        def alpha(rows: Ratings, col: Column = col) -> float:
            return krippendorff_alpha(rows, col.level, col.order)

        a = alpha(g)
        lo, hi = bootstrap_ci(g, alpha, n_boot=n_boot)
        counts: dict[str, int] = {}
        for row in g:
            for v in row:
                if v is not None:
                    counts[v] = counts.get(v, 0) + 1
        count_txt = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
        fk = fleiss_kappa(grid(col.name, panel, complete), col.order)
        lines.append(
            f"| {col.name} | {col.level} | {_fmt(percent_agreement(g))} | "
            f"{_fmt(a)} ({_fmt(lo)}-{_fmt(hi)}) | {_fmt(fk)} | {count_txt} |"
        )
    lines += [
        "",
        "Reading guide: alpha/kappa < 0.4 weak, 0.4-0.6 moderate, 0.6-0.8 substantial, "
        "> 0.8 almost perfect. High raw agreement with low kappa means one label dominates "
        "(the kappa paradox) - look at the counts before concluding the raters disagree.",
        "",
        "## Pairwise Cohen's kappa",
        "",
        "Quadratic weights on ordinal columns.",
        "",
        "| Pair | " + " | ".join(c.name for c in COLUMNS) + " |",
        "|---|" + "---|" * len(COLUMNS),
    ]
    for i, a_id in enumerate(panel):
        for b_id in panel[i + 1 :]:
            cells = []
            for col in COLUMNS:
                ga = [records[a_id].get(x, {}).get(col.name) for x in ids]
                gb = [records[b_id].get(x, {}).get(col.name) for x in ids]
                cells.append(_fmt(cohen_kappa(ga, gb, col.order, _weights(col))))
            lines.append(f"| {a_id} vs {b_id} | " + " | ".join(cells) + " |")

    # majority vote and each rater's agreement with the others
    silver: dict[str, dict[str, tuple[str | None, bool]]] = {
        i: {c.name: majority(grid(c.name, panel, [i])[0]) for c in COLUMNS} for i in ids
    }
    lines += [
        "",
        "## Each rater vs the majority of the other panel raters",
        "",
        "Good candidates for your automated judge agree with the others and with themselves.",
        "",
        "| Rater | " + " | ".join(c.name for c in COLUMNS) + " |",
        "|---|" + "---|" * len(COLUMNS),
    ]
    for r in panel + outside:
        others = [p for p in panel if p != r]
        cells = []
        for col in COLUMNS:
            mine, theirs = [], []
            for x in ids:
                m, _ = majority([records[o].get(x, {}).get(col.name) for o in others])
                mine.append(records[r].get(x, {}).get(col.name))
                theirs.append(m)
            cells.append(_fmt(cohen_kappa(mine, theirs, col.order, _weights(col))))
        tag = " (not blind)" if r in outside else ""
        lines.append(f"| {r}{tag} | " + " | ".join(cells) + " |")

    if repeats:
        lines += [
            "",
            "## Self-consistency (same model, run twice)",
            "",
            "The noise floor: a model can't agree with others more than it agrees with itself.",
            "",
            "| Run vs original | " + " | ".join(c.name for c in COLUMNS) + " |",
            "|---|" + "---|" * len(COLUMNS),
        ]
        for rep in repeats:
            orig = rep.repeat_of or ""
            cells = []
            for col in COLUMNS:
                common = [x for x in ids if x in records[rep.id] and x in records[orig]]
                ga = [records[rep.id][x].get(col.name) for x in common]
                gb = [records[orig][x].get(col.name) for x in common]
                cells.append(_fmt(cohen_kappa(ga, gb, col.order, _weights(col))))
            lines.append(f"| {rep.id} vs {orig} | " + " | ".join(cells) + " |")

    # disagreements on key columns -> human review list
    by_id = {row.id: row for row in bank}
    key_cols = [c for c in COLUMNS if c.key]
    flagged = []
    for x in ids:
        split = [c.name for c in key_cols if not silver[x][c.name][1]]
        if split:
            flagged.append((x, split))
    with (out_dir / "disagreements.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            ["id", "question", "age_months", "split_on"]
            + [f"{c.name}:{r}" for c in key_cols for r in panel]
            + [f"missing_points:{r}" for r in panel]
        )
        for x, split in flagged:
            item = by_id[x]
            w.writerow(
                [x, item.question, item.age_months, ";".join(split)]
                + [records[r].get(x, {}).get(c.name) for c in key_cols for r in panel]
                + [records[r].get(x, {}).get("missing_points") for r in panel]
            )
    with (out_dir / "silver_labels.jsonl").open("w", encoding="utf-8") as f:
        for x in ids:
            rec: dict[str, Any] = {"id": x, "label_source": "llm_majority", "raters": panel}
            for c in COLUMNS:
                label, unanimous = silver[x][c.name]
                rec[c.name] = label
                rec[f"{c.name}_unanimous"] = unanimous
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    split_counts = {c.name: sum(c.name in s for _, s in flagged) for c in key_cols}
    lines += [
        "",
        "## Rows for human review",
        "",
        f"{len(flagged)} of {len(ids)} rows split on at least one key column "
        f"({', '.join(f'{k}: {v}' for k, v in split_counts.items())}). "
        "They are in `disagreements.csv`. Majority labels for every row are in "
        "`silver_labels.jsonl` (ties are left empty).",
        "",
    ]
    report = "\n".join(lines)
    (out_dir / "agreement_report.md").write_text(report, encoding="utf-8")
    return report


def raters_from_config(cfgs: list[RaterConfig], extra: list[str]) -> list[RaterInfo]:
    """Configured raters plus extra imported files (treated as not blind)."""
    out = [RaterInfo(id=c.id, blind=c.blind, repeat_of=c.repeat_of) for c in cfgs]
    out += [RaterInfo(id=e, blind=False) for e in extra if e not in {c.id for c in cfgs}]
    return out
