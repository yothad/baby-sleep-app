"""Token use of one agent cycle, per agent role and model, compared with the night before.

A dev tool for the nightly cycle (`.claude/commands/agent-cycle.md`, step 7), not app code.
It reads the Claude Code transcripts that the session writes on its own machine:

- the main session (the orchestrator): ``<projects-dir>/<project>/<session>.jsonl``;
- each subagent: ``<projects-dir>/<project>/<session>/subagents/agent-<id>.jsonl``, with
  ``agent-<id>.meta.json`` next to it (``agentType``, the task label ``description``, ``model``).

Only counts and labels are copied (role, model, effort, task label, token counts). Prompts,
transcript text and file contents are never read into the output.

    python3 scripts/night_usage.py                                  # the latest cycle, to stdout
    python3 scripts/night_usage.py --since 2026-12-17T23:42:00Z --merged 2 --prs 3 \\
        --previous prev.json --json tonight.json --comment comment.md

``--previous`` takes last night's JSON record, a markdown comment that holds it in a fenced
``json`` block, or the comment list ``gh api --paginate --slurp .../issues/<n>/comments`` returns
(the latest comment with a record from before this window is used).

Definitions follow docs/analysis/2026-12-17-token-usage-new-vs-old-rules.md: one row per API
message (Claude Code logs a message once per content block with the same counts, so repeats are
dropped by message id), "orchestrator" for the main session, thinking tokens are part of output.
Uses the standard library only, so it runs before ``uv sync``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MARKER = "<!-- night-usage v1 -->"
RECORD_KIND = "night_usage"
CHANGE_FLAG_PCT = 25.0  # a role whose cost moved more than this is named in the report

# Prompts that start no cycle: background agents finishing and messages from other sessions.
NOT_A_CYCLE_START = {"task-notification", "peer"}


@dataclass(frozen=True)
class Price:
    """List price in USD per million tokens."""

    input: float
    write_5m: float
    write_1h: float
    read: float
    output: float


# Copied from docs/analysis/2026-12-17-agent-models/agent_models.py (branch
# docs/190-analysis-agent-models), which took them from the platform.claude.com pricing page
# on 17 Dec 2026. Matched by the family name inside the model id ("claude-opus-5-5" -> opus).
PRICES = {
    "opus": Price(4.0, 5.0, 8.0, 0.20, 20.0),  # Claude Opus 5.5
    "sonnet": Price(2.0, 2.5, 4.0, 0.10, 10.0),  # Claude Sonnet 5.5
    "fable": Price(8.0, 10.0, 16.0, 0.20, 40.0),  # Claude Fable 5.2
}
PRICE_NOTE = (
    "List price from the platform.claude.com pricing page (17 Dec 2026), as copied in "
    "docs/analysis/2026-12-17-agent-models/agent_models.py. List price is not a bill: "
    "a subscription pays a flat fee."
)


def price_for(model: str) -> Price | None:
    """The list price of ``model``, or None for a model with no known price."""
    for family, price in PRICES.items():
        if family in model:
            return price
    return None


@dataclass
class Counts:
    """Token counts of a set of API messages, and their list-price cost."""

    messages: int = 0
    input: int = 0
    cache_read: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    output: int = 0
    thinking: int = 0  # part of output, shown on its own
    cost: float = 0.0
    unpriced: int = 0  # messages on a model with no known price (not in ``cost``)

    @property
    def cache_write(self) -> int:
        return self.cache_write_5m + self.cache_write_1h

    @property
    def total(self) -> int:
        """All tokens: input, cache read, cache write and output (thinking is inside output)."""
        return self.input + self.cache_read + self.cache_write + self.output

    def add(self, other: Counts) -> None:
        self.messages += other.messages
        self.input += other.input
        self.cache_read += other.cache_read
        self.cache_write_5m += other.cache_write_5m
        self.cache_write_1h += other.cache_write_1h
        self.output += other.output
        self.thinking += other.thinking
        self.cost += other.cost
        self.unpriced += other.unpriced

    def as_dict(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "input": self.input,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "output": self.output,
            "thinking": self.thinking,
            "total": self.total,
            "cost_usd": round(self.cost, 6),
        }


def counts_from_usage(usage: dict[str, Any], model: str) -> Counts:
    """Counts and list cost of one API message from its ``message.usage``."""
    write = int(usage.get("cache_creation_input_tokens") or 0)
    split = usage.get("cache_creation") or {}
    write_1h = int(split.get("ephemeral_1h_input_tokens") or 0)
    # Writes not marked as 1-hour are priced as 5-minute writes (the cheaper, default kind).
    write_5m = write - write_1h
    details = usage.get("output_tokens_details") or {}
    c = Counts(
        messages=1,
        input=int(usage.get("input_tokens") or 0),
        cache_read=int(usage.get("cache_read_input_tokens") or 0),
        cache_write_5m=write_5m,
        cache_write_1h=write_1h,
        output=int(usage.get("output_tokens") or 0),
        thinking=int(details.get("thinking_tokens") or 0),
    )
    p = price_for(model)
    if p is None:
        c.unpriced = 1
    else:
        c.cost = (
            c.input * p.input
            + c.cache_read * p.read
            + c.cache_write_5m * p.write_5m
            + c.cache_write_1h * p.write_1h
            + c.output * p.output
        ) / 1e6
    return c


@dataclass(frozen=True)
class Message:
    """One API message: who sent it, on which model and effort, and its counts."""

    id: str
    at: datetime
    role: str
    model: str
    effort: str
    agent: str  # the subagent id, or "main"
    label: str  # the task label the orchestrator gave the subagent ("" for main)
    counts: Counts


def parse_time(text: str) -> datetime:
    """Parse an ISO time; a time without a zone is taken as UTC."""
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    """The JSON objects of a JSONL file; a broken line (e.g. cut off mid-write) is skipped."""
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                yield obj


def _messages_in(path: Path, role: str, agent: str, label: str) -> Iterator[Message]:
    for d in _lines(path):
        msg = d.get("message")
        if d.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        usage, model, mid = msg.get("usage"), str(msg.get("model") or ""), msg.get("id")
        # "<synthetic>" messages are written by Claude Code itself, not by the API.
        if not isinstance(usage, dict) or not mid or model.startswith("<"):
            continue
        yield Message(
            id=str(mid),
            at=parse_time(str(d["timestamp"])),
            role=role,
            model=model,
            effort=str(d.get("effort") or "not recorded"),
            agent=agent,
            label=label,
            counts=counts_from_usage(usage, model),
        )


def _is_cycle_prompt(d: dict[str, Any]) -> bool:
    """A prompt to the main session that can start a cycle (a person's or a scheduled one)."""
    if d.get("type") != "user" or d.get("isMeta"):
        return False
    origin = d.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") in NOT_A_CYCLE_START:
        return False
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list):  # tool results come back as lists of blocks
        return not any(b.get("type") == "tool_result" for b in content if isinstance(b, dict))
    return isinstance(content, str)


@dataclass
class Transcripts:
    """Every API message found, deduplicated by id, and the times of cycle-starting prompts."""

    messages: list[Message] = field(default_factory=list)
    prompts: list[datetime] = field(default_factory=list)


def read_transcripts(projects_dir: Path) -> Transcripts:
    """Read all main-session and subagent transcripts under ``projects_dir``."""
    out = Transcripts()
    seen: set[str] = set()

    def keep(found: Iterable[Message]) -> None:
        for m in found:
            if m.id not in seen:
                seen.add(m.id)
                out.messages.append(m)

    for main in sorted(projects_dir.glob("*/*.jsonl")):
        keep(_messages_in(main, "orchestrator", "main", ""))
        out.prompts += [
            parse_time(str(d["timestamp"])) for d in _lines(main) if _is_cycle_prompt(d)
        ]
    for sub in sorted(projects_dir.glob("*/*/subagents/agent-*.jsonl")):
        meta_path = sub.with_suffix(".meta.json")
        meta: dict[str, Any] = {}
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        role = str(meta.get("agentType") or "unknown")
        keep(
            _messages_in(
                sub, role, sub.stem.removeprefix("agent-"), str(meta.get("description") or "")
            )
        )
    out.messages.sort(key=lambda m: m.at)
    return out


def default_window(t: Transcripts) -> tuple[datetime, datetime]:
    """The latest cycle: from the last cycle-starting prompt to the last message."""
    if not t.messages:
        raise SystemExit("night_usage: no assistant messages found in the transcripts")
    until = t.messages[-1].at
    starts = [p for p in t.prompts if p <= until]
    return (max(starts) if starts else t.messages[0].at), until


@dataclass
class Group:
    """Counts of one role (or one role and model), with what is needed to describe it."""

    counts: Counts = field(default_factory=Counts)
    models: set[str] = field(default_factory=set)
    efforts: set[str] = field(default_factory=set)
    agents: set[str] = field(default_factory=set)
    labels: list[str] = field(default_factory=list)

    def add(self, m: Message) -> None:
        self.counts.add(m.counts)
        self.models.add(m.model)
        self.efforts.add(m.effort)
        self.agents.add(m.agent)
        if m.label and m.label not in self.labels:
            self.labels.append(m.label)


def summarize(
    messages: Iterable[Message],
    since: datetime,
    until: datetime,
    merged: int | None = None,
    prs: int | None = None,
) -> dict[str, Any]:
    """The night's JSON record: rows per role and model, per role, and the total."""
    rows: dict[tuple[str, str], Group] = {}
    roles: dict[str, Group] = {}
    total = Group()
    for m in messages:
        if since <= m.at <= until:
            rows.setdefault((m.role, m.model), Group()).add(m)
            roles.setdefault(m.role, Group()).add(m)
            total.add(m)

    def agent_count(g: Group) -> int:
        return len(g.agents - {"main"})

    record: dict[str, Any] = {
        "kind": RECORD_KIND,
        "version": 1,
        "since": iso(since),
        "until": iso(until),
        "merged": merged,
        "prs": prs,
        "price_note": PRICE_NOTE,
        "rows": [
            {
                "role": role,
                "model": model,
                "effort": sorted(g.efforts),
                "agents": agent_count(g),
                **g.counts.as_dict(),
            }
            for (role, model), g in sorted(rows.items(), key=lambda kv: -kv[1].counts.cost)
        ],
        "roles": {
            role: {
                "models": sorted(g.models),
                "effort": sorted(g.efforts),
                "agents": agent_count(g),
                "labels": g.labels,
                **g.counts.as_dict(),
            }
            for role, g in sorted(roles.items(), key=lambda kv: -kv[1].counts.cost)
        },
        "total": {"agents": agent_count(total), **total.counts.as_dict()},
        "unpriced_messages": total.counts.unpriced,
        "unpriced_models": sorted(m for m in total.models if price_for(m) is None),
    }
    return record


# --- last night's record -------------------------------------------------------------------

_FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)


def record_from_text(text: str) -> dict[str, Any] | None:
    """The night record in a markdown comment (its last fenced json block), if any."""
    for block in reversed(_FENCED_JSON.findall(text)):
        try:
            obj = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("kind") == RECORD_KIND:
            return obj
    return None


def _flatten(obj: Any) -> Iterator[Any]:
    """Comments from ``gh api --paginate --slurp`` come as a list of pages (lists)."""
    if isinstance(obj, list):
        for item in obj:
            yield from _flatten(item)
    else:
        yield obj


def load_previous(text: str, before: datetime) -> dict[str, Any] | None:
    """Last night's record from a JSON record, a comment body or a list of issue comments.

    Only a record whose window ended by ``before`` counts, so running the script twice in
    one night (after tonight's comment is posted) still compares with the night before.
    """
    try:
        obj: Any = json.loads(text)
    except json.JSONDecodeError:
        obj = None
    if isinstance(obj, dict) and obj.get("kind") == RECORD_KIND:
        candidates = [obj]
    elif isinstance(obj, list):
        candidates = []
        comments = [c for c in _flatten(obj) if isinstance(c, dict)]
        comments.sort(key=lambda c: str(c.get("created_at") or ""))
        for c in comments:
            rec = record_from_text(str(c.get("body") or ""))
            if rec:
                candidates.append(rec)
    else:
        rec = record_from_text(text)
        candidates = [rec] if rec else []
    earlier = [r for r in candidates if parse_time(str(r["until"])) <= before]
    return max(earlier, key=lambda r: str(r["until"])) if earlier else None


@dataclass(frozen=True)
class RoleChange:
    """One role tonight vs last night."""

    role: str
    cost: float | None
    prev_cost: float | None
    notes: list[str]

    @property
    def pct(self) -> float | None:
        if self.cost is None or not self.prev_cost:
            return None
        return (self.cost - self.prev_cost) / self.prev_cost * 100

    @property
    def flagged(self) -> bool:
        return bool(self.notes) or (self.pct is not None and abs(self.pct) > CHANGE_FLAG_PCT)


def compare(cur: dict[str, Any], prev: dict[str, Any]) -> list[RoleChange]:
    """Per role: cost now and last night, and whether its model or effort changed."""
    out = []
    cur_roles, prev_roles = cur["roles"], prev["roles"]
    for role in list(cur_roles) + [r for r in prev_roles if r not in cur_roles]:
        now, before = cur_roles.get(role), prev_roles.get(role)
        notes = []
        if now and before:
            for key, word in (("models", "model"), ("effort", "effort")):
                if now[key] != before[key]:
                    notes.append(f"{word} {', '.join(before[key])} → {', '.join(now[key])}")
        elif now:
            notes.append("not run last night")
        else:
            notes.append("not run tonight")
        out.append(
            RoleChange(
                role,
                now["cost_usd"] if now else None,
                before["cost_usd"] if before else None,
                notes,
            )
        )
    return out


# --- markdown ------------------------------------------------------------------------------


def tokens(n: int) -> str:
    """1234567 -> '1.23 M', 45600 -> '45.6 k'."""
    if n >= 1_000_000:
        return f"{n / 1e6:.2f} M"
    if n >= 1_000:
        return f"{n / 1e3:.1f} k"
    return str(n)


def money(x: float | None) -> str:
    return "-" if x is None else f"${x:,.2f}"


def change(now: float | None, before: float | None) -> str:
    if now is None or before is None:
        return "-"
    diff = now - before
    sign = "+" if diff >= 0 else "-"
    pct = f" ({sign}{abs(diff) / before * 100:.0f}%)" if before else ""
    return f"{sign}${abs(diff):,.2f}{pct}"


def render(record: dict[str, Any], prev: dict[str, Any] | None = None) -> str:
    """The markdown summary: tables, per-PR cost, flags and what each role did."""
    t = record["total"]
    lines = [
        MARKER,
        "### Token use tonight vs last night",
        "",
        f"Window {record['since']} → {record['until']} (UTC): {t['messages']:,} API messages "
        f"from the main session and {t['agents']} agents.",
        "",
        "| Role | Model | Effort | Agents | Messages | Input | Cache read | Cache write "
        "| Output | of which thinking | Total | List cost |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in record["rows"]:
        lines.append(
            f"| {r['role']} | {r['model']} | {', '.join(r['effort'])} | {r['agents']} "
            f"| {r['messages']:,} | {tokens(r['input'])} | {tokens(r['cache_read'])} "
            f"| {tokens(r['cache_write'])} | {tokens(r['output'])} | {tokens(r['thinking'])} "
            f"| {tokens(r['total'])} | {money(r['cost_usd'])} |"
        )
    lines.append(
        f"| **Total** | | | {t['agents']} | {t['messages']:,} | {tokens(t['input'])} "
        f"| {tokens(t['cache_read'])} | {tokens(t['cache_write'])} | {tokens(t['output'])} "
        f"| {tokens(t['thinking'])} | **{tokens(t['total'])}** | **{money(t['cost_usd'])}** |"
    )

    if prev is not None:
        changes = compare(record, prev)
        pt = prev["total"]
        lines += [
            "",
            f"Compared with the night of {prev['since']} → {prev['until']}:",
            "",
            "| Role | Model | Effort | List cost | Last night | Change | Note |",
            "|---|---|---|---:|---:|---:|---|",
        ]
        for c in changes:
            info = record["roles"].get(c.role) or prev["roles"][c.role]
            note = "; ".join(c.notes)
            if c.pct is not None and abs(c.pct) > CHANGE_FLAG_PCT:
                note = "; ".join([f"cost {c.pct:+.0f}%", *c.notes])
            lines.append(
                f"| {c.role} | {', '.join(info['models'])} | {', '.join(info['effort'])} "
                f"| {money(c.cost)} | {money(c.prev_cost)} | {change(c.cost, c.prev_cost)} "
                f"| {'⚑ ' + note if c.flagged else ''} |"
            )
        lines.append(
            f"| **Total** | | | **{money(t['cost_usd'])}** | {money(pt['cost_usd'])} "
            f"| {change(t['cost_usd'], pt['cost_usd'])} | tokens {tokens(t['total'])} vs "
            f"{tokens(pt['total'])} |"
        )
        flagged = [c.role for c in changes if c.flagged]
        lines += ["", f"Flagged roles: {', '.join(flagged) if flagged else 'none'}."]
    else:
        lines += ["", "No record from last night to compare with."]

    per_pr = []
    for key, word in (("merged", "merged PR"), ("prs", "PR touched")):
        n = record.get(key)
        if n:
            per_pr.append(f"{money(t['cost_usd'] / n)} per {word} ({n})")
        elif n == 0:
            per_pr.append(f"no {word}s")
    if per_pr:
        lines += ["", "Cost " + "; ".join(per_pr) + "."]

    lines += ["", "What each role did:"]
    for role, info in record["roles"].items():
        did = "; ".join(info["labels"]) if info["labels"] else "(main session)"
        lines.append(f"- **{role}** ({info['agents']} agents): {did}")

    lines += ["", PRICE_NOTE]
    if record["unpriced_messages"]:
        lines.append(
            f"{record['unpriced_messages']} messages on a model with no known price "
            f"({', '.join(record['unpriced_models'])}) are counted in tokens but not in cost."
        )
    lines.append("Not counted: the orchestrator's turn after this script ran (writing the report).")
    return "\n".join(lines) + "\n"


def comment_body(markdown: str, record: dict[str, Any]) -> str:
    """The issue comment: the markdown, then the record the next night reads back."""
    return f"{markdown}\n```json\n{json.dumps(record, indent=1, ensure_ascii=False)}\n```\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    ap.add_argument("--since", type=parse_time, help="UTC ISO time; default: the latest cycle")
    ap.add_argument("--until", type=parse_time, help="UTC ISO time; default: the last message")
    ap.add_argument("--projects-dir", type=Path, default=Path.home() / ".claude" / "projects")
    ap.add_argument("--merged", type=int, help="PRs the cycle merged into dev")
    ap.add_argument("--prs", type=int, help="PRs the cycle worked on (built, reviewed, fixed)")
    ap.add_argument("--previous", type=Path, help="last night's record, comment or comment list")
    ap.add_argument("--json", type=Path, help="write tonight's JSON record here")
    ap.add_argument("--comment", type=Path, help="write the issue comment (markdown + JSON) here")
    args = ap.parse_args(argv)

    transcripts = read_transcripts(args.projects_dir)
    since, until = default_window(transcripts)
    since, until = args.since or since, args.until or until
    record = summarize(transcripts.messages, since, until, args.merged, args.prs)
    prev = None
    if args.previous:
        prev = load_previous(args.previous.read_text(encoding="utf-8"), since)
    markdown = render(record, prev)
    if args.json:
        args.json.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    if args.comment:
        args.comment.write_text(comment_body(markdown, record), encoding="utf-8")
    sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
