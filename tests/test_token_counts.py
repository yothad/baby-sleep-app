"""Tests for scripts/token_counts.py: what ``period_usage.py`` counts with (dev tools, not
app code)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest


def load_script(name: str) -> ModuleType:
    """A script of ``scripts/`` as a module (the folder isn't a package)."""
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses, and the other script, look it up here
    spec.loader.exec_module(module)
    return module


su = load_script("token_counts")

SID = "11111111-2222-3333-4444-555555555555"


def test_cost_uses_list_prices_and_cache_write_kind() -> None:
    """Opus: 1M read $0.20, 1M 5-min write $5, 1M 1-hour write $8, 1M output $20."""
    counts = su.Counts(
        input=10**6, cache_read=10**6, cache_write_5m=10**6, cache_write_1h=10**6,
        output=10**6, thinking=400_000,
    )  # fmt: skip
    c = su.priced(counts, "claude-opus-5-5")
    assert c.cost == pytest.approx(4 + 0.2 + 5 + 8 + 20)
    assert c.total == 5_000_000  # thinking is inside output, not added again
    assert c.thinking == 400_000
    fable = su.priced(su.Counts(output=10**6), "claude-fable-5-2")
    assert fable.cost == pytest.approx(40)


def test_unknown_model_counts_tokens_but_not_cost() -> None:
    c = su.priced(su.Counts(messages=1, output=10), "some-other-model")
    assert (c.output, c.cost, su.price_for("some-other-model")) == (10, 0.0, None)


MARKER_TEXT = "ZEBRA-MARKER-7731"


# ---------- what is published is labels only, whatever the logs hold ----------

NOT_LABELS = [
    f"acme-client | @someone {MARKER_TEXT}",
    f"{MARKER_TEXT} two words",
    "someone@example.com",
    "a\nline break",
    "```json",
    "arn:aws:bedrock:us-east-1:123456789012:inference-profile/x",
    "0b9c1d2e-1111-4222-8333-444455556666",
    "x" * 41,
]


def test_known_roles_and_models_are_kept_and_nothing_else() -> None:
    """A label that only looks right (a name, a phone number, a key) is not published."""
    for role in ("orchestrator", "developer", "security-privacy", "general-purpose"):
        assert su.clean_role(role) == role
    for text in ("Noa-Jones", "054-123-4567", "ghp_" + "a1" * 18, "Developer", None, ["qa"]):
        assert su.clean_role(text) == "other"
        assert su.clean_model(text) == "other"
    assert su.clean_model("claude-opus-5-5") == "claude-opus-5-5"
    assert su.clean_model("claude-sonnet-4-5-20250929") == "claude-sonnet-4-5"


def test_every_agent_of_this_repository_is_a_known_role() -> None:
    folder = Path(__file__).resolve().parents[1] / ".claude" / "agents"
    assert {f.stem for f in folder.glob("*.md")} <= su.ROLES


def test_the_scripts_label_rule_agrees_with_the_tables() -> None:
    """The script can't import the app, so it has its own copy of the rule: both must give
    the same label, and every label the script lets through passes the rule for stored
    labels."""
    from baby_sleep.project_metrics import agent_tokens
    from baby_sleep.project_metrics.schema import MAX_LABEL_LENGTH, label_value_problem

    samples = [
        *NOT_LABELS, "", "developer", "security-privacy", "plugin:code-review", "Explore", "qa",
        "claude-opus-5-5", "claude-sonnet-4-5-20250929", "openai/gpt-oss-120b", "John Smith",
        " padded ", "x" * 40, "id-12345678", "id-1234567", "a+b", "-dash", "ünïcode", "a|b",
    ]  # fmt: skip
    for sample in samples:
        assert su.clean_label(sample) == agent_tokens.label(sample), sample
        assert su.clean_model(sample) in (agent_tokens.model_label(sample), "other"), sample
        kept = su.clean_label(sample)
        assert label_value_problem(kept) is None and len(kept) <= MAX_LABEL_LENGTH
    assert su.MAX_LABEL_LENGTH == MAX_LABEL_LENGTH
    assert agent_tokens.OTHER_LABEL == su.OTHER_LABEL
    assert agent_tokens.COUNTED_AUTHORS == su.COUNTED_AUTHORS


def test_a_record_too_long_for_one_comment_is_refused() -> None:
    rows: list[dict[str, object]] = [{"role": "developer", "total": 1}] * 1000
    record = {"kind": "period_usage", "rows": rows}
    body = str(su.comment_body("words", record))
    assert json.loads(body.split("```json\n")[1].split("\n```")[0]) == record
    assert len(body) < su.MAX_COMMENT
    with pytest.raises(SystemExit, match="too long"):
        su.comment_body("words", {**record, "rows": rows * 3})
