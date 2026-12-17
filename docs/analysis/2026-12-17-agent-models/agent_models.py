"""Which model and reasoning effort should each agent use (#190)?

Reads counts only (no transcript text, prompts or family data):

- ``../2026-12-17-token-usage-new-vs-old-rules/messages.csv`` and
  ``night_totals.csv`` (merged in #302): tokens per API message with the agent
  role, and the exact totals of two nightly cycles (15-16 and 16-17 Dec 2026).
- ``review_rounds.csv`` and ``qa_issues_by_day.csv`` next to this script: review
  rounds per merged PR and QA-found issues per day, counted from GitHub.
  ``--fetch`` rebuilds them with ``gh api`` (read-only REST calls).

Prints every table of the report and writes two PNG charts.

Run from this folder:
    uv run --with matplotlib python agent_models.py            # tables and charts
    uv run --with matplotlib python agent_models.py --fetch    # also re-read GitHub
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
TOKENS = HERE.parent / "2026-12-17-token-usage-new-vs-old-rules"
REPO = "yothad/baby-sleep-app"
NIGHTS = ("old_15-16_dec", "new_16-17_dec")
NIGHT_LABEL = {"old_15-16_dec": "15-16 Dec", "new_16-17_dec": "16-17 Dec"}
ROLES = ("orchestrator", "developer", "qa", "reviewer", "spec", "security-privacy")
# Categorical slots of the shared chart palette, as in the #302 analysis.
BLUE, ORANGE, GREY = "#257de0", "#f47230", "#8a8f98"


@dataclass(frozen=True)
class Price:
    """List price in USD per million tokens (platform.claude.com pricing page, 17 Dec 2026)."""

    input: float
    write_5m: float
    write_1h: float
    read: float
    output: float


PRICES = {
    "opus": Price(4.0, 5.0, 8.0, 0.20, 20.0),  # Claude Opus 5.5
    "sonnet": Price(2.0, 2.5, 4.0, 0.10, 10.0),  # Claude Sonnet 5.5
    "fable": Price(8.0, 10.0, 16.0, 0.20, 40.0),  # Claude Fable 5.2
}
BASE = "opus"  # the model both nights ran on; price_check() shows why

# The combinations compared in the report: role -> model. A role not listed stays on BASE.
SCENARIOS: dict[str, dict[str, str]] = {
    "A. Starting idea, 'strongest' = Fable 5.2": {
        "developer": "fable",
        "reviewer": "fable",
        "security-privacy": "fable",
        "spec": "sonnet",
        "qa": "sonnet",
    },
    "B. Recommended: Opus 5.5 kept for developer/reviewer/security; Sonnet 5.5 for spec, QA": {
        "spec": "sonnet",
        "qa": "sonnet",
    },
    "C. B plus the orchestrator on Sonnet 5.5 (only after the test)": {
        "spec": "sonnet",
        "qa": "sonnet",
        "orchestrator": "sonnet",
    },
}


@dataclass
class Usage:
    """Token counts of one role (or one agent run) in one night."""

    messages: int = 0
    input: int = 0
    read: int = 0
    write: int = 0
    biggest_prompt: int = 0

    @property
    def input_side(self) -> int:
        """Everything the model read: input + cache read + cache write."""
        return self.input + self.read + self.write

    def add(self, row: dict[str, str]) -> None:
        """Add one API message."""
        i, r, w = (int(row[c]) for c in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
        self.messages += 1
        self.input += i
        self.read += r
        self.write += w
        self.biggest_prompt = max(self.biggest_prompt, i + r + w)


def read_csv(path: Path) -> list[dict[str, str]]:
    """Read a CSV file into a list of rows."""
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def m(n: float) -> str:
    """Format a token count in millions."""
    return f"{n / 1e6:.2f} M"


def pct(x: float) -> str:
    """Format a share as a percentage with one decimal."""
    return f"{100 * x:.1f}%"


def task_kind(role: str, task: str) -> str:
    """Name the kind of run from the orchestrator's task label (free text, so by keyword)."""
    t = task.lower()
    if role == "qa":
        return "QA nightly pass" if "nightly" in t else "QA re-test of PRs"
    if role == "developer":
        return "developer round 2" if "round 2" in t else "developer build"
    if role == "reviewer":
        return "reviewer re-review" if "re-review" in t else "reviewer first review"
    return role


def input_cost(u: Usage, model: str, *, one_hour_writes: bool) -> float:
    """List price in USD of the input side of ``u`` on ``model``."""
    p = PRICES[model]
    write = p.write_1h if one_hour_writes else p.write_5m
    return (u.input * p.input + u.read * p.read + u.write * write) / 1e6


def load() -> tuple[dict[str, dict[str, str]], dict[tuple[str, str], Usage], list[dict[str, str]]]:
    """Return the night totals, the usage per (night, role) and the raw messages."""
    totals = {t["night"]: t for t in read_csv(TOKENS / "night_totals.csv")}
    messages = read_csv(TOKENS / "messages.csv")
    by_role: dict[tuple[str, str], Usage] = defaultdict(Usage)
    for row in messages:
        by_role[(row["night"], row["role"])].add(row)
    return totals, by_role, messages


def price_check(totals: dict[str, dict[str, str]], by_role: dict[tuple[str, str], Usage]) -> None:
    """Show which price list reproduces the list cost the run log recorded.

    Why: the CSVs don't name the model. The logged cost does, if one price list
    reproduces it to the cent on both nights.
    """
    print("## 1. Which model did the two nights run on? Logged list cost vs each price list")
    for night in NIGHTS:
        t = totals[night]
        whole = Usage(
            input=int(t["input_tokens"]),
            read=int(t["cache_read_tokens"]),
            write=int(t["cache_write_tokens"]),
        )
        orch = by_role[(night, "orchestrator")]
        out = int(t["output_tokens"])
        print(f"{NIGHT_LABEL[night]}: logged ${float(t['list_cost_usd']):.2f}")
        for model, p in PRICES.items():
            all_5m = input_cost(whole, model, one_hour_writes=False) + out * p.output / 1e6
            # The orchestrator's cache writes at the 1-hour price, the subagents' at 5 minutes.
            mixed = all_5m + orch.write * (p.write_1h - p.write_5m) / 1e6
            all_1h = all_5m + whole.write * (p.write_1h - p.write_5m) / 1e6
            print(
                f"  {model:6s} all writes 5 min ${all_5m:6.2f} | all 1 h ${all_1h:6.2f} | "
                f"orchestrator 1 h, agents 5 min ${mixed:6.2f}"
            )


def role_tables(
    totals: dict[str, dict[str, str]],
    by_role: dict[tuple[str, str], Usage],
    messages: list[dict[str, str]],
) -> None:
    """Print tokens per role and night, per run, and per kind of run."""
    print("\n## 2. Input-side tokens per role and night")
    runs: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in messages:
        runs[(row["night"], row["role"])].add(row["agent_run"])
    for night in NIGHTS:
        t = totals[night]
        night_in = sum(
            int(t[c]) for c in ("input_tokens", "cache_read_tokens", "cache_write_tokens")
        )
        print(f"{NIGHT_LABEL[night]} (night input side {night_in:,}):")
        placed = 0
        for role in ROLES:
            u = by_role.get((night, role))
            if u is None:
                print(f"  {role:17s} no run")
                continue
            n_runs = len(runs[(night, role)])
            placed += u.input_side
            print(
                f"  {role:17s} runs {n_runs} msgs {u.messages:3d} input {u.input:4d} "
                f"read {m(u.read)} write {m(u.write)} total {m(u.input_side)} "
                f"share {pct(u.input_side / night_in)} per run {m(u.input_side / n_runs)} "
                f"biggest prompt {u.biggest_prompt:,}"
            )
        print(
            f"  not placed in a role: {night_in - placed:,} ({pct((night_in - placed) / night_in)})"
        )

    print("\n## 2b. Per kind of run, both nights together")
    kinds: dict[str, list[Usage]] = defaultdict(list)
    per_run: dict[tuple[str, str], Usage] = defaultdict(Usage)
    kind_of: dict[tuple[str, str], str] = {}
    for row in messages:
        key = (row["night"], row["agent_run"])
        per_run[key].add(row)
        kind_of[key] = task_kind(row["role"], row["task"])
    for key, u in per_run.items():
        kinds[kind_of[key]].append(u)
    for kind in sorted(kinds):
        us = kinds[kind]
        sizes = [u.input_side for u in us]
        msgs = sum(u.messages for u in us)
        print(
            f"  {kind:22s} runs {len(us):2d} mean {m(sum(sizes) / len(us))} "
            f"min {m(min(sizes))} max {m(max(sizes))} msgs/run {msgs / len(us):.0f}"
        )


def cost_shares(
    totals: dict[str, dict[str, str]], by_role: dict[tuple[str, str], Usage]
) -> dict[str, dict[str, tuple[float, float]]]:
    """Print and return each role's list cost per night as a (low, high) pair.

    The input side is exact. Output tokens exist only as a night total, so they
    are shared out two ways: by each role's number of messages, and by each
    role's cache writes (new text entering a context). Low and high are the two.
    """
    print("\n## 3. List cost per role (Opus 5.5 prices); output shared out two ways")
    result: dict[str, dict[str, tuple[float, float]]] = {}
    for night in NIGHTS:
        t = totals[night]
        logged = float(t["list_cost_usd"])
        out_cost = int(t["output_tokens"]) * PRICES[BASE].output / 1e6
        roles = [r for r in ROLES if (night, r) in by_role]
        msgs = sum(by_role[(night, r)].messages for r in roles)
        writes = sum(by_role[(night, r)].write for r in roles)
        result[night] = {}
        print(f"{NIGHT_LABEL[night]}: logged ${logged:.2f}, of which output ${out_cost:.2f}")
        check = 0.0
        for role in roles:
            u = by_role[(night, role)]
            fixed = input_cost(u, BASE, one_hour_writes=role == "orchestrator")
            by_msgs = fixed + out_cost * u.messages / msgs
            by_writes = fixed + out_cost * u.write / writes
            low, high = sorted((by_msgs, by_writes))
            result[night][role] = (low, high)
            check += by_msgs
            print(
                f"  {role:17s} input side ${fixed:5.2f} | with output ${low:5.2f} to ${high:5.2f} "
                f"= {pct(low / logged)} to {pct(high / logged)} of the night"
            )
        print(f"  sum of roles ${check:.2f}; not placed ${logged - check:.2f}")
    return result


def repriced(
    night: str,
    role: str,
    model: str,
    totals: dict[str, dict[str, str]],
    by_role: dict[tuple[str, str], Usage],
) -> tuple[float, float]:
    """Change in a night's list cost (USD, low/high) if ``role`` ran on ``model``.

    Assumes the role uses the same number of tokens on the other model.
    """
    t = totals[night]
    out_tokens = int(t["output_tokens"])
    roles = [r for r in ROLES if (night, r) in by_role]
    msgs = sum(by_role[(night, r)].messages for r in roles)
    writes = sum(by_role[(night, r)].write for r in roles)
    u = by_role[(night, role)]
    one_hour = role == "orchestrator"
    fixed = input_cost(u, model, one_hour_writes=one_hour) - input_cost(
        u, BASE, one_hour_writes=one_hour
    )
    per_out = (PRICES[model].output - PRICES[BASE].output) / 1e6
    a = fixed + out_tokens * per_out * u.messages / msgs
    b = fixed + out_tokens * per_out * u.write / writes
    return (min(a, b), max(a, b))


def change_table(
    totals: dict[str, dict[str, str]], by_role: dict[tuple[str, str], Usage]
) -> dict[tuple[str, str, str], tuple[float, float]]:
    """Print the effect of moving one role to another model, as a share of the night."""
    print("\n## 4. One change at a time: effect on the night's list cost (minus = saving)")
    out: dict[tuple[str, str, str], tuple[float, float]] = {}
    for model in ("sonnet", "fable"):
        print(f"role -> {model}:")
        for role in ROLES:
            cells = []
            for night in NIGHTS:
                if (night, role) not in by_role:
                    cells.append(f"{NIGHT_LABEL[night]}: no run")
                    continue
                logged = float(totals[night]["list_cost_usd"])
                low, high = repriced(night, role, model, totals, by_role)
                out[(model, role, night)] = (low / logged, high / logged)
                cells.append(
                    f"{NIGHT_LABEL[night]}: {100 * low / logged:+.1f}% to "
                    f"{100 * high / logged:+.1f}% (${low:+.2f} to ${high:+.2f})"
                )
            print(f"  {role:17s} " + " | ".join(cells))
    return out


def scenario_table(
    totals: dict[str, dict[str, str]], by_role: dict[tuple[str, str], Usage]
) -> None:
    """Print the combined effect of each scenario on each night's list cost."""
    print("\n## 5. Combined scenarios: the night's list cost")
    for name, moves in SCENARIOS.items():
        print(name)
        for night in NIGHTS:
            logged = float(totals[night]["list_cost_usd"])
            low = high = 0.0
            moved = 0
            t = totals[night]
            night_in = sum(
                int(t[c]) for c in ("input_tokens", "cache_read_tokens", "cache_write_tokens")
            )
            for role, model in moves.items():
                if (night, role) in by_role:
                    lo, hi = repriced(night, role, model, totals, by_role)
                    low, high = low + lo, high + hi
                    moved += by_role[(night, role)].input_side
            print(f"  {NIGHT_LABEL[night]}: tokens on another model {pct(moved / night_in)}")
            print(
                f"  {NIGHT_LABEL[night]}: ${logged:.2f} -> ${logged + low:.2f} to "
                f"${logged + high:.2f} ({100 * low / logged:+.1f}% to {100 * high / logged:+.1f}%)"
            )


def effort_bound(
    totals: dict[str, dict[str, str]],
    by_role: dict[tuple[str, str], Usage],
    costs: dict[str, dict[str, tuple[float, float]]],
) -> None:
    """Print what output and thinking tokens cost: the room any effort change has."""
    print("\n## 6. Output and thinking: the room an effort change has")
    for night in NIGHTS:
        t = totals[night]
        logged = float(t["list_cost_usd"])
        out, think = int(t["output_tokens"]), int(t["thinking_tokens"])
        price = PRICES[BASE].output / 1e6
        print(
            f"  {NIGHT_LABEL[night]}: output {out:,} = ${out * price:.2f} "
            f"({pct(out * price / logged)} of list cost); thinking {think:,} = "
            f"{pct(think / out)} of output, "
            f"${think * price:.2f} ({pct(think * price / logged)} of list cost)"
        )
    print("  If a higher effort doubled a role's output, at Opus 5.5 prices (half on Sonnet 5.5);")
    print("  an illustration, not a measurement:")
    for night in NIGHTS:
        logged = float(totals[night]["list_cost_usd"])
        for role in ("developer", "qa", "reviewer", "security-privacy"):
            if (night, role) not in by_role:
                continue
            fixed = input_cost(by_role[(night, role)], BASE, one_hour_writes=False)
            low, high = costs[night][role]
            print(
                f"    {NIGHT_LABEL[night]} {role:17s} +${low - fixed:.2f} to +${high - fixed:.2f} "
                f"= +{pct((low - fixed) / logged)} to +{pct((high - fixed) / logged)} of the night"
            )


# --- GitHub counts -----------------------------------------------------------

# A reviewer's verdict comment starts with "Review"/"Reviewer"; the developer's
# replies ("Review round 2 fixes", "Review round 1 is addressed") do not count.
REVIEWER_LINE = re.compile(r"^review", re.IGNORECASE)
DEVELOPER_REPLY = re.compile(
    r"^review (round \d+ (fixes|is addressed|answered)|round \d+: (changes made|answered)"
    r"|suggestions added|\(round \d+\) correction)",
    re.IGNORECASE,
)
QA_FAIL = re.compile(r"^QA\b.*\bfail", re.IGNORECASE)
SAME_ROUND = timedelta(minutes=3)  # a review posted twice (review + comment) is one round
NEW_RULES_FROM = "2026-12-16T23:42:00Z"  # start of the first cycle under #292's rules


def gh_lines(path: str, jq: str) -> list[dict[str, object]]:
    """Run one read-only ``gh api`` call and return one JSON object per output line."""
    # The arguments are fixed strings from this file, never outside input.
    done = subprocess.run(  # noqa: S603
        ["gh", "api", "--paginate", path, "--jq", jq],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return [json.loads(line) for line in done.stdout.splitlines() if line.strip()]


def first_line(body: object) -> str:
    """First non-empty line of a comment, without Markdown heading or bold marks."""
    for line in str(body or "").splitlines():
        cleaned = line.strip().lstrip("#*> ").strip()
        if cleaned:
            return cleaned
    return ""


def fetch_github() -> None:
    """Rebuild ``review_rounds.csv`` and ``qa_issues_by_day.csv`` from GitHub (counts only).

    Only the first line of each comment is read, to classify it; no text is saved.
    """
    pulls = gh_lines(
        f"repos/{REPO}/pulls?state=closed&base=dev&per_page=100",
        ".[] | select(.merged_at != null) | {number, created_at, merged_at,"
        ' agent: ([.labels[].name] | index("agent") != null)}',
    )
    rows = []
    for pr in sorted(pulls, key=lambda p: int(str(p["number"]))):
        n = pr["number"]
        reviews = gh_lines(
            f"repos/{REPO}/pulls/{n}/reviews?per_page=100",
            '.[] | {at: .submitted_at, body: (.body | split("\\n") | map(select(length > 0))'
            ' | .[0] // "")}',
        )
        comments = gh_lines(
            f"repos/{REPO}/issues/{n}/comments?per_page=100",
            '.[] | {at: .created_at, body: (.body | split("\\n") | map(select(length > 0))'
            ' | .[0] // "")}',
        )
        events: list[tuple[datetime, bool]] = []
        for r in reviews:
            line = first_line(r["body"])
            if not DEVELOPER_REPLY.match(line):
                events.append((parse_time(str(r["at"])), "changes requested" in line.lower()))
        qa_fails = 0
        for c in comments:
            line = first_line(c["body"])
            if QA_FAIL.match(line):
                qa_fails += 1
            if REVIEWER_LINE.match(line) and not DEVELOPER_REPLY.match(line):
                events.append((parse_time(str(c["at"])), "changes requested" in line.lower()))
        events.sort()
        rounds: list[tuple[datetime, bool]] = []
        for at, asked in events:
            if rounds and at - rounds[-1][0] <= SAME_ROUND:
                rounds[-1] = (rounds[-1][0], rounds[-1][1] or asked)
            else:
                rounds.append((at, asked))
        rows.append(
            {
                "pr": n,
                "created_at": pr["created_at"],
                "merged_at": pr["merged_at"],
                "agent_label": int(bool(pr["agent"])),
                "review_rounds": len(rounds),
                "changes_requested_seen": sum(asked for _, asked in rounds),
                "qa_fail_comments": qa_fails,
            }
        )
    with open(HERE / "review_rounds.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    issues = gh_lines(
        f"repos/{REPO}/issues?labels=found-by:qa&state=all&per_page=100",
        ".[] | select(.pull_request == null) | {day: .created_at[0:10]}",
    )
    days: dict[str, int] = defaultdict(int)
    for issue in issues:
        days[str(issue["day"])] += 1
    with open(HERE / "qa_issues_by_day.csv", "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["created_utc_date", "issues_found_by_qa"])
        out.writerows(sorted(days.items()))


def parse_time(stamp: str) -> datetime:
    """Parse a GitHub timestamp such as 2026-12-17T00:15:02Z."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def period(created_at: str) -> str:
    """The rules period a PR was opened in (UTC)."""
    if created_at < "2026-12-09":
        return "1. opened 5-8 Dec"
    if created_at < NEW_RULES_FROM:
        return "2. opened 9-16 Dec (before #292's rules)"
    return "3. opened since 16 Dec 23:42 (new rules)"


def review_table() -> None:
    """Print review rounds per merged PR by period: the baseline for the risk checks."""
    rows = read_csv(HERE / "review_rounds.csv")
    print(f"\n## 7. Review rounds per merged PR into dev ({len(rows)} merged PRs)")
    reviewed = [r for r in rows if int(r["review_rounds"]) > 0]
    print(
        f"  with at least one recorded review: {len(reviewed)}; "
        f"none recorded: {len(rows) - len(reviewed)}"
    )
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in reviewed:
        groups[period(r["created_at"])].append(r)
    groups["all reviewed PRs"] = reviewed
    for name in sorted(groups):
        g = groups[name]
        rounds = [int(r["review_rounds"]) for r in g]
        dist = {k: rounds.count(k) for k in sorted(set(rounds))}
        more = sum(1 for x in rounds if x > 1)
        qa_fail = sum(1 for r in g if int(r["qa_fail_comments"]) > 0)
        print(
            f"  {name}: PRs {len(g)}, mean rounds {sum(rounds) / len(g):.2f}, "
            f"more than one round {more} ({pct(more / len(g))}), rounds:PRs {dist}, "
            f"PRs with a failed QA re-test {qa_fail} ({pct(qa_fail / len(g))})"
        )

    print("\n## 8. Issues labelled found-by:qa, by UTC day created")
    days = read_csv(HERE / "qa_issues_by_day.csv")
    print("  " + ", ".join(f"{d['created_utc_date'][5:]}: {d['issues_found_by_qa']}" for d in days))
    print(f"  total {sum(int(d['issues_found_by_qa']) for d in days)}")


def charts(
    totals: dict[str, dict[str, str]],
    by_role: dict[tuple[str, str], Usage],
    costs: dict[str, dict[str, tuple[float, float]]],
    changes: dict[tuple[str, str, str], tuple[float, float]],
) -> None:
    """Write the two PNG charts next to this script."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    # Chart 1: share of tokens vs share of list cost per role, mean of the two nights.
    fig, ax = plt.subplots(figsize=(8, 4.2))
    token_share, cost_share = [], []
    for role in ROLES:
        ts, cs = [], []
        for night in NIGHTS:
            t = totals[night]
            night_in = sum(
                int(t[c]) for c in ("input_tokens", "cache_read_tokens", "cache_write_tokens")
            )
            u = by_role.get((night, role))
            if u is None:
                continue
            ts.append(u.input_side / night_in)
            low, high = costs[night][role]
            cs.append((low + high) / 2 / float(t["list_cost_usd"]))
        token_share.append(100 * sum(ts) / len(ts))
        cost_share.append(100 * sum(cs) / len(cs))
    xs = range(len(ROLES))
    ax.bar([x - 0.2 for x in xs], token_share, 0.4, label="share of input-side tokens", color=BLUE)
    ax.bar(
        [x + 0.2 for x in xs],
        cost_share,
        0.4,
        label="share of list cost (output estimated)",
        color=ORANGE,
    )
    ax.set_xticks(list(xs), ROLES, rotation=15)
    ax.set_ylabel("% of a night (mean of the nights the role ran)")
    ax.set_title("Each role's share of a night: tokens vs list cost")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(HERE / "share_by_role.png", dpi=150)
    plt.close(fig)

    # Chart 2: one change at a time, range over nights and over the two output splits.
    fig, ax = plt.subplots(figsize=(8, 4.6))
    labels, lows, highs, colours = [], [], [], []
    for model, colour in (("sonnet", BLUE), ("fable", ORANGE)):
        for role in ROLES:
            vals = [changes[k] for k in changes if k[0] == model and k[1] == role]
            if not vals:
                continue
            labels.append(f"{role} -> {model}")
            lows.append(100 * min(v[0] for v in vals))
            highs.append(100 * max(v[1] for v in vals))
            colours.append(colour)
    ys = range(len(labels))
    # A thin bar (one night, both splits agree) would vanish, so every bar gets a mid-point dot.
    widths = [h - lo for lo, h in zip(lows, highs, strict=True)]
    mids = [(lo + h) / 2 for lo, h in zip(lows, highs, strict=True)]
    ax.barh(list(ys), widths, left=lows, color=colours, height=0.6, alpha=0.55)
    ax.scatter(mids, list(ys), color=colours, s=28, zorder=3)
    ax.set_xlim(min(lows) - 3, max(highs) + 3)
    ax.axvline(0, color=GREY, linewidth=1)
    ax.set_yticks(list(ys), labels)
    ax.invert_yaxis()
    ax.set_xlabel("change in the night's list cost, % (range over 2 nights and 2 output splits)")
    ax.set_title("One change at a time, assuming the same number of tokens")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(HERE / "change_by_role.png", dpi=150)
    plt.close(fig)


def main() -> None:
    """Print every table of the report and write the charts."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fetch", action="store_true", help="re-read the GitHub counts first")
    args = parser.parse_args()
    if args.fetch:
        fetch_github()
    totals, by_role, messages = load()
    price_check(totals, by_role)
    role_tables(totals, by_role, messages)
    costs = cost_shares(totals, by_role)
    changes = change_table(totals, by_role)
    scenario_table(totals, by_role)
    effort_bound(totals, by_role, costs)
    review_table()
    charts(totals, by_role, costs, changes)


if __name__ == "__main__":
    main()
