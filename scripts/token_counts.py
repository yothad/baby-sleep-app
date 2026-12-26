"""What ``period_usage.py`` counts with: labels, prices, token counts and the comment's form.

A dev tool, not app code (#381, #496). A record is posted on a public issue, so a role or a
model is written only if it is a known one. Definitions follow
docs/analysis/2026-12-17-token-usage-new-vs-old-rules.md: "orchestrator" is the main session,
thinking tokens are part of output. Standard library only, so it runs before ``uv sync``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

MAX_COMMENT = 65_536  # characters GitHub accepts in one comment
# Whose comments on the records issue may be read back as an earlier record: people with a role
# in the repository (GitHub's ``author_association``). The issue is public, so anyone else
# could post a made-up record. The collector has the same rule (agent_tokens.py).
COUNTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# What a role or a model may look like in a record: a label, never free text. Letters,
# digits and a few joining characters, no spaces, at most 40 characters, no UUID and no 8
# digits in a row (an id, an account or phone number). Anything else is written as "other".
# The same rule as the table's (``agent_tokens.label`` and the CHECKs of schema.sql; a
# test checks they agree, because this script can't import the app).
OTHER_LABEL = "other"
MAX_LABEL_LENGTH = 40
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]*")
_UUID_START = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-")
_LONG_NUMBER = re.compile(r"[0-9]{8,}")
# The release date some model ids end with ("claude-sonnet-4-5-20250929"): dropped.
_MODEL_DATE = re.compile(r"-\d{8}$")
# The roles a record may name: the agents of ``.claude/agents`` (a test keeps this list equal
# to the folder), the main session, and Claude Code's own agents. Any other is ``other``: a
# record is public, and a role comes from a session's log.
MAIN_ROLE = "orchestrator"
ROLES = frozenset(
    {
        MAIN_ROLE,
        *("analyst", "developer", "qa", "release", "reviewer", "security-privacy", "spec"),
        "usage-reader",
        *("Explore", "Plan", "claude", "claude-code-guide", "fork", "general-purpose"),
        *("statusline-setup", "web-fetch"),
    }
)


def clean_label(value: Any) -> str:
    """``value`` as a label that may be published and stored, or ``other``."""
    text = value.strip() if isinstance(value, str) else ""
    if (
        len(text) > MAX_LABEL_LENGTH
        or not _LABEL.fullmatch(text)
        or _UUID_START.search(text)
        or _LONG_NUMBER.search(text)
    ):
        return OTHER_LABEL
    return text


def clean_role(value: Any) -> str:
    """An agent's role from the known ones, or ``other``."""
    return value if isinstance(value, str) and value in ROLES else OTHER_LABEL


def clean_model(value: Any) -> str:
    """A Claude model id as a label, without the release date some ids end with."""
    label = clean_label(_MODEL_DATE.sub("", value.strip()) if isinstance(value, str) else value)
    return label if label.startswith("claude-") else OTHER_LABEL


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
    cost: float = 0.0  # list price, set by ``priced``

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


def priced(c: Counts, model: str) -> Counts:
    """``c`` with its list-price cost on ``model`` (0 when it has no known price)."""
    if p := price_for(model):
        c.cost = (
            c.input * p.input
            + c.cache_read * p.read
            + c.cache_write_5m * p.write_5m
            + c.cache_write_1h * p.write_1h
            + c.output * p.output
        ) / 1e6
    return c


def parse_time(text: str) -> datetime:
    """Parse an ISO time; a time without a zone is taken as UTC."""
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def comment_body(markdown: str, record: dict[str, Any]) -> str:
    """The issue comment: the markdown, then the record as JSON."""
    body = f"{markdown}\n```json\n{_record_json(record)}\n```\n"
    if len(body) > MAX_COMMENT:
        raise SystemExit("period_usage: the record is too long for one GitHub comment")
    return body


def _record_json(record: dict[str, Any]) -> str:
    """The record with one line per field and per row: a long session has many rows, and
    GitHub refuses a comment of more than 65,536 characters."""

    def text(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    fields = []
    for key, value in record.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            rows = ",\n  ".join(text(row) for row in value)
            fields.append(f" {text(key)}: [\n  {rows}\n ]")
        else:
            fields.append(f" {text(key)}: {text(value)}")
    return "{\n" + ",\n".join(fields) + "\n}"
