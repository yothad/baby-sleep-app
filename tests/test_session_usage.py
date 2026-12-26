"""Tests for scripts/session_usage.py: one session's token use, and the counting it shares
with ``period_usage.py`` (dev tools, not app code).

The fixtures are small synthetic transcripts in the shape Claude Code writes them: a main
session file and subagent files with their .meta.json. No real transcript is read.
"""

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, TypedDict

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


su = load_script("session_usage")

SID = "11111111-2222-3333-4444-555555555555"


class TokenCounts(TypedDict, total=False):
    """Token counts for ``assistant()``, by its keyword names (to pass as ``**counts``)."""

    inp: int
    read: int
    write_5m: int
    write_1h: int
    out: int
    thinking: int


def assistant(
    mid: str,
    at: str,
    model: str = "claude-opus-5-5",
    *,
    effort: str = "medium",
    inp: int = 0,
    read: int = 0,
    write_5m: int = 0,
    write_1h: int = 0,
    out: int = 0,
    thinking: int = 0,
) -> dict[str, Any]:
    return {
        "type": "assistant",
        "timestamp": at,
        "effort": effort,
        "message": {
            "id": mid,
            "model": model,
            "content": [{"type": "text", "text": "synthetic"}],
            "usage": {
                "input_tokens": inp,
                "cache_creation_input_tokens": write_5m + write_1h,
                "cache_read_input_tokens": read,
                "output_tokens": out,
                "output_tokens_details": {"thinking_tokens": thinking},
                "cache_creation": {
                    "ephemeral_5m_input_tokens": write_5m,
                    "ephemeral_1h_input_tokens": write_1h,
                },
            },
        },
    }


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def add_agent(
    root: Path, agent_id: str, agent_type: str, label: str, rows: list[dict[str, Any]]
) -> None:
    sub = root / "proj" / SID / "subagents"
    write_jsonl(sub / f"agent-{agent_id}.jsonl", rows)
    meta = {"agentType": agent_type, "description": label, "model": "claude-opus-5-5"}
    (sub / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_cost_uses_list_prices_and_cache_write_kind() -> None:
    """Opus: 1M read $0.20, 1M 5-min write $5, 1M 1-hour write $8, 1M output $20."""
    c = su.counts_from_usage(
        {
            "input_tokens": 1_000_000,
            "cache_read_input_tokens": 1_000_000,
            "cache_creation_input_tokens": 2_000_000,
            "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000},
            "output_tokens": 1_000_000,
            "output_tokens_details": {"thinking_tokens": 400_000},
        },
        "claude-opus-5-5",
    )
    assert c.cost == pytest.approx(4 + 0.2 + 5 + 8 + 20)
    assert c.total == 5_000_000  # thinking is inside output, not added again
    assert c.thinking == 400_000
    fable = su.counts_from_usage({"output_tokens": 1_000_000}, "claude-fable-5-2")
    assert fable.cost == pytest.approx(40)


def test_unknown_model_counts_tokens_but_not_cost() -> None:
    c = su.counts_from_usage({"output_tokens": 10}, "some-other-model")
    assert (c.output, c.cost, c.unpriced) == (10, 0.0, 1)


MARKER_TEXT = "ZEBRA-MARKER-7731"


def session_with_marker_text(root: Path) -> Path:
    """A session whose prompts, answers, tool results and task labels all hold a marker."""
    main = root / "proj" / f"{SID}.jsonl"
    answer = assistant("m1", "2026-12-18T10:00:05Z", read=1000, out=50)
    answer["message"]["content"] = [
        {"type": "thinking", "thinking": f"thinking about {MARKER_TEXT}"},
        {"type": "text", "text": f"an answer with {MARKER_TEXT}"},
        {"type": "tool_use", "name": "Bash", "input": {"command": f"echo {MARKER_TEXT}"}},
    ]
    typed = {
        "type": "user",
        "timestamp": "2026-12-18T10:00:00Z",
        "message": {"role": "user", "content": f"a prompt with {MARKER_TEXT}"},
        "cwd": f"/home/{MARKER_TEXT}",
    }
    tool_result = {
        "type": "user",
        "timestamp": "2026-12-18T10:00:06Z",
        "origin": {"kind": "human"},
        "message": {"content": [{"type": "tool_result", "content": f"file with {MARKER_TEXT}"}]},
    }
    write_jsonl(main, [typed, answer, tool_result, {"type": "summary", "summary": MARKER_TEXT}])
    work = assistant("d1", "2026-12-18T10:05:00Z", "claude-sonnet-5-5", effort="high", out=300)
    work["message"]["content"] = [{"type": "text", "text": MARKER_TEXT}]
    add_agent(root, "a1", "developer", f"Build the {MARKER_TEXT} task", [work])
    return main


def test_a_session_record_holds_counts_and_labels_only(tmp_path: Path) -> None:
    """The marker is in every prompt, answer, tool call, tool result and task label of the
    synthetic transcript, and nowhere in the session's record or its comment."""
    main = session_with_marker_text(tmp_path)
    assert MARKER_TEXT in main.read_text(encoding="utf-8")
    record = su.session_record(su.read_session(main), main.stem)
    comment = su.comment_body(su.render_session(record), record)
    assert MARKER_TEXT not in json.dumps(record)
    assert MARKER_TEXT not in comment
    # the session's id is not published either, only a label made from it
    assert SID not in comment and record["session"] == su.session_label(SID)
    assert len(record["session"]) == 16

    # every value is a number, a time, a role, a model, an effort or the fixed price note
    assert set(record) == {
        "kind", "version", "session", "since", "until", "price_note", "rows", "total",
        "unpriced_messages", "unpriced_models",
    }  # fmt: skip
    assert (record["kind"], record["since"], record["until"]) == (
        "session_usage", "2026-12-18T10:00:05Z", "2026-12-18T10:05:00Z"
    )  # fmt: skip
    rows = {(r["role"], r["model"]): r for r in record["rows"]}
    assert set(rows) == {("orchestrator", "claude-opus-5-5"), ("developer", "claude-sonnet-5-5")}
    developer = rows[("developer", "claude-sonnet-5-5")]
    assert developer == {
        "day": "2026-12-18",
        "role": "developer", "model": "claude-sonnet-5-5", "effort": ["high"], "agents": 1,
        "messages": 1, "input": 0, "cache_read": 0, "cache_write": 0, "output": 300,
        "thinking": 0, "total": 300, "cost_usd": 0.003,
    }  # fmt: skip
    assert record["total"]["total"] == 1350


def test_a_session_record_counts_only_that_session(tmp_path: Path) -> None:
    """Another session's transcript in the same folder is not counted, a message logged
    twice (once per content block) is counted once, and Claude Code's own aren't."""
    main = session_with_marker_text(tmp_path)
    other = tmp_path / "proj" / "99999999-2222-3333-4444-555555555555.jsonl"
    once = assistant("x1", "2026-12-16T12:00:00Z", read=7)
    write_jsonl(other, [once, once, assistant("x2", "2026-12-16T12:01:00Z", "<synthetic>", out=9)])
    record = su.session_record(su.read_session(other), other.stem)
    assert (record["total"]["messages"], record["total"]["total"]) == (1, 7)
    whole = su.session_record(su.read_session(main), SID)
    assert (whole["total"]["messages"], whole["total"]["agents"]) == (2, 1)


def test_session_transcript_option_writes_the_comment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main = session_with_marker_text(tmp_path)
    comment = tmp_path / "comment.md"
    assert su.main(["--session-transcript", str(main), "--comment", str(comment)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!-- session-usage v1 -->\n### Token use of one session\n")
    assert "| developer | claude-sonnet-5-5 | high | 1 | 1 |" in out
    assert "List price" in out and "not a bill" in out
    body = comment.read_text(encoding="utf-8")
    assert body.startswith(out)
    assert json.loads(body.split("```json\n")[1].split("\n```")[0])["kind"] == "session_usage"
    with pytest.raises(SystemExit, match="no assistant messages"):
        su.main(["--session-transcript", str(tmp_path / "missing" / "none.jsonl")])


# ---------- what is published is labels only, whatever the transcripts and #344 hold ----------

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


@pytest.mark.parametrize("text", NOT_LABELS)
def test_a_role_model_or_effort_that_is_not_a_label_is_other_in_the_record_and_its_comment(
    tmp_path: Path, text: str
) -> None:
    """Role (``agentType``), model and effort come from the transcript: before a record is
    written they are held to the known roles, models and efforts."""
    main = tmp_path / "proj" / f"{SID}.jsonl"
    write_jsonl(main, [assistant("m1", "2026-12-18T10:00:00Z", text, effort=text, read=10)])
    add_agent(tmp_path, "a1", text, "a task", [assistant("d1", "2026-12-18T10:05:00Z", out=5)])
    record = su.session_record(su.read_session(main), SID)
    published = su.comment_body(su.render_session(record), record)
    if text != "```json":  # the record's own block opens with it: counted below
        assert text not in published
    assert MARKER_TEXT not in published and "@" not in published
    assert published.count("```") == 2  # the record's own block, nothing else
    assert {(r["role"], r["model"]) for r in record["rows"]} == {
        ("orchestrator", "other"),
        ("other", "claude-opus-5-5"),
    }
    assert {e for r in record["rows"] for e in r["effort"]} == {"medium", "other"}
    assert record["unpriced_models"] == ["other"]


def test_known_roles_models_and_efforts_are_kept_and_nothing_else() -> None:
    """A label that only looks right (a name, a phone number, a key) is not published."""
    for role in ("orchestrator", "developer", "security-privacy", "general-purpose"):
        assert su.clean_role(role) == role
    for text in ("Noa-Jones", "054-123-4567", "ghp_" + "a1" * 18, "Developer", None, ["qa"]):
        assert su.clean_role(text) == "other"
        assert su.clean_model(text) == "other"
    assert su.clean_model("claude-opus-5-5") == "claude-opus-5-5"
    assert su.clean_model("claude-sonnet-4-5-20250929") == "claude-sonnet-4-5"
    for effort in ("low", "medium", "high", "xhigh", "max"):
        assert su.clean_effort(effort) == effort
    assert su.clean_effort(None) == "not recorded"
    assert su.clean_effort("ultra, with words") == "other"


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


# ---------- each message on the UTC day it was sent (#496) ----------


def test_rows_are_per_utc_day_and_an_agent_past_midnight_is_counted_once(tmp_path: Path) -> None:
    main = tmp_path / "proj" / f"{SID}.jsonl"
    write_jsonl(
        main,
        [
            assistant("m1", "2026-12-16T23:50:00Z", read=100, out=1),
            assistant("m2", "2026-12-18T09:00:00Z", read=300, out=3),
        ],
    )
    late = [
        assistant("d1", "2026-12-16T23:59:59Z", read=10),
        assistant("d2", "2026-12-17T00:00:00Z", read=20),
    ]
    add_agent(tmp_path, "a1", "developer", "a task", late)
    record = su.session_record(su.read_session(main), SID)
    assert record["version"] == 2
    assert [(r["day"], r["role"], r["total"], r["agents"]) for r in record["rows"]] == [
        ("2026-12-16", "orchestrator", 101, 0),
        ("2026-12-16", "developer", 10, 1),
        ("2026-12-17", "developer", 20, 0),  # the same agent: counted on its first day
        ("2026-12-18", "orchestrator", 303, 0),
    ]
    out = su.render_session(record)
    assert "| developer | claude-opus-5-5 | medium | 1 | 2 | 0 | 30 |" in out  # days added up
    assert "| 2026-12-16 | 2 | 111 |" in out and "| 2026-12-18 | 1 | 303 |" in out


def test_a_record_of_many_days_fits_in_a_comment_or_says_so(tmp_path: Path) -> None:
    def comment_for(days: int) -> str:
        start = su.parse_time("2026-12-01T10:00:00Z")
        main = tmp_path / "proj" / f"{SID}.jsonl"
        rows = [
            assistant(f"m{d}", su.iso(start + timedelta(days=d)), read=10**7) for d in range(days)
        ]
        write_jsonl(main, rows)
        record = su.session_record(su.read_session(main), SID)
        body = str(su.comment_body(su.render_session(record), record))
        block = body.split("```json\n")[1].split("\n```")[0]
        assert json.loads(block) == record
        return body

    assert len(comment_for(180)) < su.MAX_COMMENT
    with pytest.raises(SystemExit, match="too long"):
        comment_for(400)
