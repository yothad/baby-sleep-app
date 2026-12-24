"""Tests for scripts/night_usage.py, the nightly token-use report (a dev tool, not app code).

The fixtures are small synthetic transcripts in the shape Claude Code writes them: a main
session file and subagent files with their .meta.json. No real transcript is read.
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, TypedDict

import pytest


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "scripts" / "night_usage.py"
    spec = importlib.util.spec_from_file_location("night_usage", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


nu = _load()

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


def prompt(at: str, kind: str = "human") -> dict[str, Any]:
    return {
        "type": "user",
        "timestamp": at,
        "origin": {"kind": kind},
        "message": {"role": "user", "content": "synthetic prompt"},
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


@pytest.fixture
def projects(tmp_path: Path) -> Path:
    """One night: an earlier session turn, then a cycle at 23:42 with three agents."""
    write_jsonl(
        tmp_path / "proj" / f"{SID}.jsonl",
        [
            prompt("2026-12-16T10:00:00Z"),
            assistant("m-old", "2026-12-16T10:00:05Z", read=999),
            prompt("2026-12-16T23:42:00Z", kind="scheduled"),
            assistant("m1", "2026-12-16T23:42:10Z", read=1000, write_1h=100, out=50),
            # The same message logged again for its second content block: counted once.
            assistant("m1", "2026-12-16T23:42:10Z", read=1000, write_1h=100, out=50),
            prompt("2026-12-16T23:50:00Z", kind="task-notification"),
            prompt("2026-12-16T23:51:00Z", kind="peer"),
            {
                "type": "user",
                "timestamp": "2026-12-16T23:52:00Z",
                "origin": {"kind": "human"},
                "message": {"content": [{"type": "tool_result", "content": "x"}]},
            },
            assistant("m2", "2026-12-17T00:20:00Z", read=2000, out=100),
        ],
    )
    add_agent(
        tmp_path,
        "a1",
        "developer",
        "Build #12",
        [
            assistant(
                "d1", "2026-12-16T23:45:00Z", inp=10, read=5000, write_5m=400, out=300, thinking=120
            )
        ],
    )
    add_agent(
        tmp_path,
        "a2",
        "reviewer",
        "Review PR #13",
        [assistant("r1", "2026-12-16T23:55:00Z", effort="high", read=3000, out=200)],
    )
    add_agent(
        tmp_path,
        "a3",
        "qa",
        "QA PR #13",
        [
            assistant("q1", "2026-12-17T00:00:00Z", "claude-sonnet-5-5", read=4000, out=100),
            assistant("q2", "2026-12-17T00:01:00Z", "<synthetic>", out=7),
        ],
    )
    return tmp_path


def run(projects: Path, *extra: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert nu.main(["--projects-dir", str(projects), *extra]) == 0
    return str(capsys.readouterr().out)


def test_cost_uses_list_prices_and_cache_write_kind() -> None:
    """Opus: 1M read $0.20, 1M 5-min write $5, 1M 1-hour write $8, 1M output $20."""
    c = nu.counts_from_usage(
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
    fable = nu.counts_from_usage({"output_tokens": 1_000_000}, "claude-fable-5-2")
    assert fable.cost == pytest.approx(40)


def test_unknown_model_counts_tokens_but_not_cost() -> None:
    c = nu.counts_from_usage({"output_tokens": 10}, "some-other-model")
    assert (c.output, c.cost, c.unpriced) == (10, 0.0, 1)


def test_default_window_is_the_latest_cycle(projects: Path) -> None:
    """From the last cycle-starting prompt (not task notifications, peers or tool results)."""
    t = nu.read_transcripts(projects)
    since, until = nu.default_window(t)
    assert nu.iso(since) == "2026-12-16T23:42:00Z"
    assert nu.iso(until) == "2026-12-17T00:20:00Z"


def test_rows_per_role_and_model(projects: Path) -> None:
    t = nu.read_transcripts(projects)
    since, until = nu.default_window(t)
    rec = nu.summarize(t.messages, since, until, merged=1, prs=2)
    roles = rec["roles"]
    assert set(roles) == {"orchestrator", "developer", "reviewer", "qa"}
    # m1 counted once, m-old outside the window, the <synthetic> message skipped.
    assert roles["orchestrator"]["messages"] == 2
    assert roles["orchestrator"]["cache_read"] == 3000
    assert roles["orchestrator"]["agents"] == 0
    assert roles["developer"]["labels"] == ["Build #12"]
    assert roles["developer"]["thinking"] == 120
    assert roles["reviewer"]["effort"] == ["high"]
    assert roles["qa"]["models"] == ["claude-sonnet-5-5"]
    assert roles["qa"]["messages"] == 1
    assert rec["total"]["messages"] == 5
    assert rec["total"]["agents"] == 3
    assert rec["total"]["cost_usd"] == pytest.approx(
        sum(r["cost_usd"] for r in rec["rows"]), abs=1e-3
    )


def test_explicit_window_and_per_pr_cost(
    projects: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = run(
        projects,
        "--since",
        "2026-12-16T23:44:00Z",
        "--until",
        "2026-12-16T23:59:00Z",
        "--merged",
        "1",
        "--prs",
        "2",
        capsys=capsys,
    )
    assert "| developer | claude-opus-5-5 | medium | 1 | 1 |" in out
    assert "| reviewer | claude-opus-5-5 | high |" in out
    assert "orchestrator" not in out.split("What each role did")[0]
    assert "per merged PR (1)" in out and "per PR touched (2)" in out
    assert "No record from last night" in out
    assert "List price" in out and "not a bill" in out
    assert "synthetic" not in out  # no transcript text is copied


def previous_record(**role_changes: dict[str, Any]) -> dict[str, Any]:
    """A night record for the night before the fixture's cycle."""
    roles: dict[str, Any] = {
        "orchestrator": {"models": ["claude-opus-5-5"], "effort": ["medium"], "cost_usd": 0.0042},
        "developer": {"models": ["claude-opus-5-5"], "effort": ["medium"], "cost_usd": 0.0046},
        "reviewer": {"models": ["claude-opus-5-5"], "effort": ["medium"], "cost_usd": 0.0046},
        "spec": {"models": ["claude-fable-5-2"], "effort": ["medium"], "cost_usd": 0.5},
    }
    for role, change in role_changes.items():
        roles[role].update(change)
    for r in roles.values():
        r.setdefault("agents", 1)
        r.setdefault("labels", [])
    return {
        "kind": "night_usage",
        "version": 1,
        "since": "2026-12-15T23:42:00Z",
        "until": "2026-12-16T00:30:00Z",
        "roles": roles,
        "total": {"cost_usd": 0.52, "total": 100_000},
    }


def test_comparison_flags_model_effort_and_big_changes(projects: Path) -> None:
    t = nu.read_transcripts(projects)
    since, until = nu.default_window(t)
    rec = nu.summarize(t.messages, since, until)
    changes = {c.role: c for c in nu.compare(rec, previous_record())}
    assert changes["reviewer"].notes == ["effort medium → high"]
    assert changes["qa"].notes == ["not run last night"]
    assert changes["spec"].notes == ["not run tonight"]
    dev = changes["developer"]
    assert dev.notes == []
    # $0.0046 -> $0.00904 (10 input, 5,000 read, 400 5-min write, 300 output on Opus): +97%.
    assert dev.cost == pytest.approx(0.00904)
    assert dev.pct == pytest.approx(96.5, abs=0.1)
    assert dev.flagged
    # Orchestrator: $0.0042 -> $0.0044 (+5%): no model or effort change, so not flagged.
    assert changes["orchestrator"].pct == pytest.approx(4.8, abs=0.1)
    assert not changes["orchestrator"].flagged


def test_model_switch_is_flagged(projects: Path) -> None:
    t = nu.read_transcripts(projects)
    since, until = nu.default_window(t)
    rec = nu.summarize(t.messages, since, until)
    prev = previous_record(developer={"models": ["claude-fable-5-2"]})
    dev = {c.role: c for c in nu.compare(rec, prev)}["developer"]
    assert dev.notes == ["model claude-fable-5-2 → claude-opus-5-5"]
    assert dev.flagged


def comment(created_at: str, body: str, author: str = "OWNER") -> dict[str, Any]:
    """An issue comment as GitHub's API lists it (the fields the script reads)."""
    return {"created_at": created_at, "body": body, "author_association": author}


def test_previous_from_issue_comments_round_trip(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The comment written tonight is read back from the comment list `gh api --slurp` gives."""
    older = nu.comment_body("old", previous_record())
    tonight = tmp_path / "comment.md"
    run(projects, "--comment", str(tonight), capsys=capsys)
    comments = [
        [
            comment("2026-12-16T01:00:00Z", older),
            comment("2026-12-16T09:00:00Z", "a person's note, no record"),
        ],
        [comment("2026-12-17T01:00:00Z", tonight.read_text(encoding="utf-8"))],
    ]
    prev_file = tmp_path / "comments.json"
    prev_file.write_text(json.dumps(comments), encoding="utf-8")
    # Tonight's own comment ends after tonight's start, so last night's is used.
    out = run(projects, "--previous", str(prev_file), capsys=capsys)
    assert "Compared with the night of 2026-12-15T23:42:00Z" in out
    assert "| reviewer | claude-opus-5-5 | high |" in out
    assert "⚑ effort medium → high" in out
    assert "Flagged roles:" in out
    # The next night reads tonight's comment.
    later = nu.parse_time("2026-12-17T23:42:00Z")
    rec = nu.load_previous(prev_file.read_text(encoding="utf-8"), later)
    assert rec is not None and rec["since"] == "2026-12-16T23:42:00Z"


def test_previous_as_plain_json_record(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "prev.json"
    path.write_text(json.dumps(previous_record()), encoding="utf-8")
    out = run(projects, "--previous", str(path), "--json", str(tmp_path / "t.json"), capsys=capsys)
    assert "| **Total** | | | **$" in out
    saved = json.loads((tmp_path / "t.json").read_text(encoding="utf-8"))
    assert saved["kind"] == "night_usage" and saved["since"] == "2026-12-16T23:42:00Z"


# ---------- one session's own record (#381) ----------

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
    typed = prompt("2026-12-18T10:00:00Z")
    typed["message"]["content"] = f"a prompt with {MARKER_TEXT}"
    typed["cwd"] = f"/home/{MARKER_TEXT}"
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
    record = nu.session_record(nu.read_session(main), main.stem)
    comment = nu.comment_body(nu.render_session(record), record)
    assert MARKER_TEXT not in json.dumps(record)
    assert MARKER_TEXT not in comment
    # the session's id is not published either, only a label made from it
    assert SID not in comment and record["session"] == nu.session_label(SID)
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
        "role": "developer", "model": "claude-sonnet-5-5", "effort": ["high"], "agents": 1,
        "messages": 1, "input": 0, "cache_read": 0, "cache_write": 0, "output": 300,
        "thinking": 0, "total": 300, "cost_usd": 0.003,
    }  # fmt: skip
    assert record["total"]["total"] == 1350


def test_a_session_record_counts_only_that_session(projects: Path) -> None:
    """Another session's transcript in the same folder is not counted, and a message
    logged twice (once per content block) is counted once."""
    other = "99999999-2222-3333-4444-555555555555"
    write_jsonl(
        projects / "proj" / f"{other}.jsonl",
        [assistant("x1", "2026-12-16T12:00:00Z", read=7)] * 2,
    )
    record = nu.session_record(nu.read_session(projects / "proj" / f"{other}.jsonl"), other)
    assert (record["total"]["messages"], record["total"]["total"]) == (1, 7)
    whole = nu.session_record(nu.read_session(projects / "proj" / f"{SID}.jsonl"), SID)
    assert whole["total"]["messages"] == 6  # m-old, m1 (once), m2, d1, r1, q1; not x1, not q2
    assert whole["since"] == "2026-12-16T10:00:05Z"  # the whole session, not the latest cycle


def test_session_transcript_option_writes_the_comment(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main = projects / "proj" / f"{SID}.jsonl"
    comment = tmp_path / "comment.md"
    assert nu.main(["--session-transcript", str(main), "--comment", str(comment)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("<!-- session-usage v1 -->\n### Token use of one session\n")
    assert "| developer | claude-opus-5-5 | medium | 1 | 1 |" in out
    assert "What each role did" not in out and "Build #12" not in out  # no task labels
    body = comment.read_text(encoding="utf-8")
    assert body.startswith(out)
    assert json.loads(body.split("```json\n")[1].split("\n```")[0])["kind"] == "session_usage"
    with pytest.raises(SystemExit):  # a session has no window of its own to choose
        nu.main(["--session-transcript", str(main), "--since", "2026-12-16T00:00:00Z"])
    with pytest.raises(SystemExit, match="no assistant messages"):
        nu.main(["--session-transcript", str(tmp_path / "missing" / "none.jsonl")])


def test_the_night_record_names_its_sessions_as_labels(projects: Path) -> None:
    t = nu.read_transcripts(projects)
    rec = nu.summarize(t.messages, *nu.default_window(t))
    assert rec["sessions"] == [nu.session_label(SID)]
    assert SID not in json.dumps(rec)


def test_nightly_comparison_is_the_same_with_session_records_on_the_issue(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The step-7 comparison reads only nightly records: an interactive session's record
    among the comments, even the newest one, changes nothing in tonight's output."""
    main = projects / "proj" / f"{SID}.jsonl"
    session = nu.session_record(nu.read_session(main), SID)
    session_comment = nu.comment_body(nu.render_session(session), session)
    nightly = [comment("2026-12-16T01:00:00Z", nu.comment_body("old", previous_record()))]
    mixed = [
        comment("2026-12-15T12:00:00Z", session_comment),
        *nightly,
        comment("2026-12-16T20:00:00Z", session_comment),
    ]
    outputs = []
    for name, comments in (("nightly.json", nightly), ("mixed.json", mixed)):
        path = tmp_path / name
        path.write_text(json.dumps([comments]), encoding="utf-8")
        outputs.append(run(projects, "--previous", str(path), capsys=capsys))
    assert outputs[0] == outputs[1]
    assert "Compared with the night of 2026-12-15T23:42:00Z" in outputs[0]
    assert nu.record_from_text(session_comment) is None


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
    written they are held to the label rule, for both kinds of record."""
    main = tmp_path / "proj" / f"{SID}.jsonl"
    write_jsonl(main, [assistant("m1", "2026-12-18T10:00:00Z", text, effort=text, read=10)])
    add_agent(tmp_path, "a1", text, "a task", [assistant("d1", "2026-12-18T10:05:00Z", out=5)])
    session = nu.session_record(nu.read_session(main), SID)
    t = nu.read_transcripts(tmp_path)
    night = nu.summarize(t.messages, *nu.default_window(t))
    for record, markdown in ((session, nu.render_session(session)), (night, nu.render(night))):
        published = nu.comment_body(markdown, record)
        if text != "```json":  # the record's own block opens with it: counted below
            assert text not in published
        assert MARKER_TEXT not in published and "@" not in published
        assert published.count("```") == 2  # the record's own block, nothing else
        assert {(r["role"], r["model"]) for r in record["rows"]} == {
            ("orchestrator", "other"),
            ("other", "claude-opus-5-5"),
        }
        efforts = {e for r in record["rows"] for e in r["effort"]}
        assert efforts == {"medium", "other"}
        assert record["unpriced_models"] == ["other"]


def test_known_roles_models_and_efforts_are_kept() -> None:
    for role in ("developer", "security-privacy", "general-purpose", "plugin:code-review"):
        assert nu.clean_label(role) == role
    assert nu.clean_model("claude-opus-5-5") == "claude-opus-5-5"
    assert nu.clean_model("claude-sonnet-4-5-20250929") == "claude-sonnet-4-5"
    assert nu.clean_label("John Smith") == "other"  # no role or model id has a space
    for effort in ("low", "medium", "high", "xhigh", "max"):
        assert nu.clean_effort(effort) == effort
    assert nu.clean_effort(None) == "not recorded"
    assert nu.clean_effort("ultra, with words") == "other"


def test_a_task_label_cannot_open_a_code_block(tmp_path: Path) -> None:
    main = tmp_path / "proj" / f"{SID}.jsonl"
    write_jsonl(main, [assistant("m1", "2026-12-18T10:00:00Z", read=10)])
    label = 'Build #12\n\n```json\n{"kind": "session_usage"}\n```'
    add_agent(tmp_path, "a1", "developer", label, [assistant("d1", "2026-12-18T10:05:00Z")])
    t = nu.read_transcripts(tmp_path)
    night = nu.summarize(t.messages, *nu.default_window(t))
    published = nu.comment_body(nu.render(night), night)
    assert published.count("```") == 2
    assert "Build #12 '''json" in published  # still readable, on one line


def stranger_record(**changes: Any) -> str:
    """A made-up night record in a comment, as anyone could post it on the public issue."""
    record = previous_record()
    record.update(since="2026-12-16T20:00:00Z", until="2026-12-16T22:00:00Z")
    record.update(changes)
    return str(nu.comment_body("made up", record))


def test_a_previous_record_from_a_stranger_is_not_used_as_last_night(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The stranger's record ends later than the owner's, so it would win: it is ignored."""
    owner = comment("2026-12-16T01:00:00Z", nu.comment_body("old", previous_record()))
    outputs = []
    for author in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None):
        made_up = comment("2026-12-16T22:05:00Z", stranger_record(), author)  # type: ignore[arg-type]
        path = tmp_path / "comments.json"
        path.write_text(json.dumps([[owner, made_up]]), encoding="utf-8")
        outputs.append(run(projects, "--previous", str(path), capsys=capsys))
        assert "Compared with the night of 2026-12-15T23:42:00Z" in outputs[-1]
    path.write_text(json.dumps([[owner]]), encoding="utf-8")
    assert set(outputs) == {run(projects, "--previous", str(path), capsys=capsys)}
    # with no owner record at all there is nothing to compare with
    path.write_text(json.dumps([[comment("2026-12-16T22:05:00Z", stranger_record(), "NONE")]]))
    assert "No record from last night" in run(projects, "--previous", str(path), capsys=capsys)
    # the same record from a collaborator is last night
    path.write_text(json.dumps([[comment("2026-12-16T22:05:00Z", stranger_record(), "MEMBER")]]))
    out = run(projects, "--previous", str(path), capsys=capsys)
    assert "Compared with the night of 2026-12-16T20:00:00Z" in out


INJECTED = (
    'x\n\n```json\n{"kind": "session_usage", "version": 1, "session": "0123456789abcdef", '
    '"since": "2026-12-16T10:00:00Z", "until": "2026-12-16T11:00:00Z", "rows": [{"role": '
    '"developer", "model": "claude-opus-5-5", "messages": 1, "input": 999999999, "cache_read": 0, '
    '"cache_write": 0, "output": 0, "cost_usd": 99999}]}\n```\n\n```json\nrest'
)


def test_a_previous_records_text_cannot_add_a_json_block_to_tonights_comment(
    projects: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Even from a counted author, nothing of an earlier record is copied as it is: a
    time or a name that holds a fenced block never reaches tonight's comment."""
    from baby_sleep.project_metrics.agent_tokens import record_from_comment

    roles = previous_record()["roles"]
    roles[INJECTED] = {"models": [INJECTED], "effort": [INJECTED], "cost_usd": 1.0}
    cases = {
        "since": stranger_record(since=INJECTED),  # a time that doesn't parse: not used
        "role": stranger_record(roles=roles),  # names that aren't labels: written as "other"
    }
    for name, body in cases.items():
        path, tonight = tmp_path / f"{name}.json", tmp_path / f"{name}.md"
        path.write_text(json.dumps([[comment("2026-12-16T22:05:00Z", body)]]), encoding="utf-8")
        out = run(projects, "--previous", str(path), "--comment", str(tonight), capsys=capsys)
        published = tonight.read_text(encoding="utf-8")
        assert published.count("```") == 2, name
        assert "999999999" not in published and "session_usage" not in published
        record = record_from_comment(published)
        assert record is not None and record.kind == "night_usage"  # tonight's own record
        assert record.since.isoformat() == "2026-12-16T23:42:00+00:00"
        if name == "since":
            assert "No record from last night" in out
        else:
            assert "| other | other | other | - | $1.00 | - | ⚑ not run tonight |" in out


@pytest.mark.parametrize(
    "changes",
    [
        {"until": "soon"},
        {"roles": "none"},
        {"roles": {"qa": {"models": ["m"], "effort": ["high"], "cost_usd": "a lot"}}},
        {"total": {"cost_usd": 1}},
    ],
)
def test_a_previous_record_that_does_not_fit_is_not_used(changes: dict[str, Any]) -> None:
    listed = json.dumps([[comment("2026-12-16T22:05:00Z", stranger_record(**changes))]])
    assert nu.load_previous(listed, nu.parse_time("2026-12-17T00:00:00Z")) is None


def test_a_comment_with_extreme_json_is_skipped_when_last_night_is_read() -> None:
    """A huge number or very deep nesting in a comment's block is not a record, and never
    stops the nightly report."""
    good = comment("2026-12-16T01:00:00Z", nu.comment_body("old", previous_record()))
    huge = "```json\n" + '{"kind": "night_usage", "n": ' + "9" * 5000 + "}\n```"
    deep = "```json\n" + "[" * 100_000 + "]" * 100_000 + "\n```"
    assert nu.record_from_text(huge) is None and nu.record_from_text(deep) is None
    listed = [[good, comment("2026-12-16T02:00:00Z", huge), comment("2026-12-16T03:00:00Z", deep)]]
    before = nu.parse_time("2026-12-17T00:00:00Z")
    assert nu.load_previous(json.dumps(listed), before) == nu.load_previous(
        json.dumps([[good]]), before
    )
    assert nu.load_previous("[" * 100_000 + "]" * 100_000, before) is None


def test_the_scripts_label_rule_agrees_with_the_tables() -> None:
    """The script can't import the app, so it has its own copy of the rule: both must give
    the same label for a role and for a model, and every label the script lets through
    passes the rule for stored labels."""
    from baby_sleep.project_metrics import agent_tokens
    from baby_sleep.project_metrics.schema import MAX_LABEL_LENGTH, label_value_problem

    samples = [
        *NOT_LABELS, "", "developer", "security-privacy", "plugin:code-review", "Explore", "qa",
        "claude-opus-5-5", "claude-sonnet-4-5-20250929", "openai/gpt-oss-120b", "John Smith",
        " padded ", "x" * 40, "id-12345678", "id-1234567", "a+b", "-dash", "ünïcode", "a|b",
    ]  # fmt: skip
    for sample in samples:
        assert nu.clean_label(sample) == agent_tokens.label(sample), sample
        assert nu.clean_model(sample) == agent_tokens.model_label(sample), sample
        kept = nu.clean_label(sample)
        assert label_value_problem(kept) is None and len(kept) <= MAX_LABEL_LENGTH
    assert nu.MAX_LABEL_LENGTH == MAX_LABEL_LENGTH
    assert agent_tokens.OTHER_LABEL == nu.OTHER_LABEL
    assert agent_tokens.COUNTED_AUTHORS == nu.COUNTED_AUTHORS
    assert agent_tokens.RECORD_MARKERS == (nu.MARKER, nu.SESSION_MARKER)
