"""Compare the token use of two nightly agent cycles: old rules vs new rules (#291).

Reads the two CSVs next to this script (token counts only, no transcript text):

- ``night_totals.csv``: one row per night, from the Claude Code running totals
  (main session and every subagent together), exact.
- ``messages.csv``: one row per API message, with the agent role and task that
  sent it. Only input-side counts (input, cache read, cache write) are complete
  per message; output tokens per message are not recorded in the run log.

Prints the tables used in the report and writes two PNG charts.

Run: ``uv run --with matplotlib python compare.py`` from this folder.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
NIGHTS = ("old_15-16_dec", "new_16-17_dec")
LABELS = {"old_15-16_dec": "Old rules (15-16 Dec)", "new_16-17_dec": "New rules (16-17 Dec)"}
# Categorical slots 1 and 2 of the shared chart palette, fixed order.
COLOURS = {"old_15-16_dec": "#257de0", "new_16-17_dec": "#f47230"}
ROLE_ORDER = ("orchestrator", "spec", "developer", "qa", "security-privacy", "reviewer")

# Which PR each task label belongs to, and the stage of the PR's life.
# Why a hand-made map: task labels are free text written by the orchestrator.
TASK_PR_STAGE: dict[str, tuple[str, str]] = {
    "Build #284 agent rules review": ("#287", "build"),
    "Review PR #287 rules docs": ("#287", "review 1"),
    "PR #287 round 2 fixes": ("#287", "round 2"),
    "Re-review PR #287 round 2": ("#287", "round 2"),
    "Build #13 input validation": ("#289", "build"),
    "Review PR #289 email clash": ("#289", "review 1"),
    "PR #289 round 2 fixes": ("#289", "round 2"),
    "Re-review PR #289 round 2": ("#289", "round 2"),
    "Fix #118 flaky chat test": ("#288", "build"),
    "Review PR #288 flaky test": ("#288", "review 1"),
    "QA and review PR #290 docs": ("#290", "review 1"),
    "Build #270 setup docs": ("#298", "build"),
    "Review PR #298": ("#298", "review 1"),
    "PR #298 round 2": ("#298", "round 2"),
    "Re-review PR #298 round 2": ("#298", "round 2"),
    "Build #155 concurrent saves": ("#300", "build"),
    "Review PR #300": ("#300", "review 1"),
    "PR #300 round 2": ("#300", "round 2"),
    "Re-review PR #300 round 2": ("#300", "round 2"),
}


def read_csv(name: str) -> list[dict[str, str]]:
    """Read one of the CSVs next to this script."""
    with open(HERE / name, newline="") as f:
        return list(csv.DictReader(f))


def input_side(row: dict[str, str]) -> int:
    """Tokens the model read for one message: input + cache read + cache write."""
    return int(row["input_tokens"]) + int(row["cache_read_tokens"]) + int(row["cache_write_tokens"])


def millions(n: float) -> str:
    """Format a token count in millions, one decimal place."""
    return f"{n / 1e6:.2f} M"


def night_table(totals: list[dict[str, str]]) -> None:
    """Print the exact per-night totals."""
    print("## Night totals (exact)")
    cols = [
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "thinking_tokens",
    ]
    for t in totals:
        all_tokens = sum(int(t[c]) for c in cols[:4])
        parts = ", ".join(f"{c}={int(t[c]):,}" for c in cols)
        print(f"{t['night']}: all={all_tokens:,} ({parts}), list cost ${t['list_cost_usd']}")


def by_key(messages: list[dict[str, str]], key: str) -> dict[tuple[str, str], int]:
    """Sum input-side tokens per (night, key)."""
    out: dict[tuple[str, str], int] = defaultdict(int)
    for m in messages:
        out[(m["night"], m[key])] += input_side(m)
    return out


def role_table(messages: list[dict[str, str]]) -> dict[tuple[str, str], int]:
    """Print input-side tokens and agent runs per role for both nights."""
    sums = by_key(messages, "role")
    runs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for m in messages:
        runs[(m["night"], m["role"])].add(m["agent_run"])
    print("\n## Input-side tokens per role")
    for role in ROLE_ORDER:
        cells = [
            f"{millions(sums.get((n, role), 0))} ({len(runs.get((n, role), set()))} runs)"
            for n in NIGHTS
        ]
        print(f"{role}: old {cells[0]} | new {cells[1]}")
    return sums


def pr_table(messages: list[dict[str, str]]) -> dict[tuple[str, str], int]:
    """Print input-side tokens per PR and stage; return (pr, stage) sums."""
    sums: dict[tuple[str, str], int] = defaultdict(int)
    for m in messages:
        if m["task"] in TASK_PR_STAGE:
            sums[TASK_PR_STAGE[m["task"]]] += input_side(m)
    print("\n## Input-side tokens per PR and stage")
    for pr in sorted({p for p, _ in sums}):
        row = {s: sums.get((pr, s), 0) for s in ("build", "review 1", "round 2")}
        cells = ", ".join(f"{s} {millions(v)}" for s, v in row.items())
        print(f"{pr}: {cells}, total {millions(sum(row.values()))}")
    shared = by_key(messages, "task")
    print("\n## Shared work (not one PR)")
    for (night, task), v in sorted(shared.items()):
        if task not in TASK_PR_STAGE:
            print(f"{night}: {task or '(orchestrator)'}: {millions(v)}")
    return sums


def charts(role_sums: dict[tuple[str, str], int], pr_sums: dict[tuple[str, str], int]) -> None:
    """Draw the per-role chart and the per-PR stage chart as PNGs."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {"font.size": 10, "axes.edgecolor": "#666666", "axes.labelcolor": "#191919"}
    )

    # 1. Per role, grouped horizontal bars.
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    height = 0.38
    for i, night in enumerate(NIGHTS):
        ys = [r + (i - 0.5) * (height + 0.02) for r in range(len(ROLE_ORDER))]
        vals = [role_sums.get((night, role), 0) / 1e6 for role in ROLE_ORDER]
        ax.barh(ys, vals, height=height, color=COLOURS[night], label=LABELS[night])
        for y, v in zip(ys, vals, strict=True):
            ax.text(
                v + 0.08, y, f"{v:.1f}" if v else "none", va="center", fontsize=8, color="#191919"
            )
    ax.set_yticks(range(len(ROLE_ORDER)), ROLE_ORDER)
    ax.invert_yaxis()
    ax.set_xlabel("Input-side tokens (millions)")
    ax.set_title("Tokens per agent role, one night each", loc="left", color="#191919")
    ax.grid(axis="x", color="#e5e5e5")
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="lower right")
    fig.tight_layout()
    fig.savefig(HERE / "tokens_by_role.png")
    plt.close(fig)

    # 2. Per PR, stacked by stage (categorical slots 1-3, fixed order).
    prs = ["#287", "#289", "#288", "#290", "#298", "#300"]
    stages = ("build", "review 1", "round 2")
    stage_colours = {"build": "#257de0", "review 1": "#f47230", "round 2": "#00b894"}
    fig, ax = plt.subplots(figsize=(7.5, 3.8), dpi=150)
    left = [0.0] * len(prs)
    for stage in stages:
        vals = [pr_sums.get((pr, stage), 0) / 1e6 for pr in prs]
        ax.barh(
            range(len(prs)),
            vals,
            left=left,
            height=0.6,
            color=stage_colours[stage],
            label=stage,
            edgecolor="white",
            linewidth=1.5,
        )
        left = [a + b for a, b in zip(left, vals, strict=True)]
    for y, total in enumerate(left):
        ax.text(total + 0.08, y, f"{total:.1f}", va="center", fontsize=8, color="#191919")
    names = [
        "#287 rules (old)",
        "#289 email clash (old)",
        "#288 flaky test (old)",
        "#290 docs (old)",
        "#298 setup docs (new)",
        "#300 double save (new)",
    ]
    ax.set_yticks(range(len(prs)), names)
    ax.invert_yaxis()
    ax.set_xlabel("Input-side tokens (millions)")
    ax.set_title(
        "Tokens per PR by stage (QA and orchestrator not included)", loc="left", color="#191919"
    )
    ax.grid(axis="x", color="#e5e5e5")
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=3)
    fig.tight_layout()
    fig.savefig(HERE / "tokens_by_pr_stage.png")
    plt.close(fig)


def main() -> None:
    """Print every table in the report and redraw the charts."""
    night_table(read_csv("night_totals.csv"))
    messages = read_csv("messages.csv")
    role_sums = role_table(messages)
    pr_sums = pr_table(messages)
    charts(role_sums, pr_sums)


if __name__ == "__main__":
    main()
