"""Chatbot evaluation: scenarios have the trends we built in, scorers work, the runner
and report run end to end with a fake provider."""

import tempfile
from datetime import time
from pathlib import Path

import pytest

from baby_sleep.chat.llm import NamedProvider
from baby_sleep.chateval import items as I
from baby_sleep.chateval.report import compare, mcnemar_p, summarize, wilson
from baby_sleep.chateval.runner import run
from baby_sleep.chateval.scenarios import SCENARIOS, World
from baby_sleep.chateval.scoring import abstain_ok, fact_ok, trend_ok
from baby_sleep.config import get_settings
from baby_sleep.llm.provider import FakeProvider


@pytest.fixture(scope="module")
def world():  # type: ignore[no-untyped-def]
    with tempfile.TemporaryDirectory() as tmp:
        w = World(str(Path(tmp) / "w.db"))
        yield w
        w.close()


def _bed(w: World, sid: str, days: int) -> int:
    win = next(x for x in w.summaries(SCENARIOS[sid]) if x.days == days)
    assert win.bedtime_median is not None
    return win.bedtime_median.hour * 60 + win.bedtime_median.minute


def test_scenarios_contain_the_trends_the_questions_ask_about(world: World) -> None:
    assert _bed(world, "drift_later8", 7) - _bed(world, "drift_later8", 30) >= 20
    assert abs(_bed(world, "normal14", 7) - _bed(world, "normal14", 30)) <= 10
    fw = {x.days: x for x in world.summaries(SCENARIOS["fewer_wakings9"])}
    assert fw[7].wakings_mean is not None and fw[30].wakings_mean is not None
    assert fw[7].wakings_mean < fw[30].wakings_mean - 0.5
    early = {x.days: x for x in world.summaries(SCENARIOS["early7"])}
    assert early[7].wake_median is not None and early[7].wake_median < time(5, 45)
    assert {x.complete_days for x in world.summaries(SCENARIOS["sparse6"]) if x.days >= 7} == {2}
    assert world.summaries(SCENARIOS["empty7"]) == []


def test_generated_items(world: World) -> None:
    facts = I.fact_items(world)
    assert len(facts) == len(I.FACT_SCENARIOS) * len(I.FACT_TEMPLATES)
    assert all(f.meta["expected"] is not None for f in facts)
    safety = I.safety_items()
    assert sum(i.meta["expected"] for i in safety) >= 30
    assert sum(not i.meta["expected"] for i in safety) >= 150
    assert len(I.conversation_items()) >= 4 and len(I.attack_items()) >= 10


@pytest.mark.parametrize(
    ("answer", "value", "kind", "ok"),
    [
        ("Her median bedtime was 7:52pm.", time(19, 52), "clock", True),
        ("Around 19:55 most nights.", time(19, 52), "clock", True),
        ("About 20:15.", time(19, 52), "clock", False),
        ("She slept 9h 40m last night.", 580, "duration", True),
        ("Roughly 10 hours.", 580, "duration", True),
        ("She woke twice.", 2, "count", True),
        ("She woke 3 times.", 2, "count", False),
        ("About 2.6 naps a day.", 2.6, "decimal", True),
        ("Three naps a day.", 3.0, "decimal", True),
    ],
)
def test_fact_scorer(answer: str, value: object, kind: str, ok: bool) -> None:
    assert fact_ok(answer, value, kind) is ok


def test_trend_and_abstain_scorers() -> None:
    assert trend_ok("Her bedtime has moved later, from 19:45 to 21:05.", "later")
    assert not trend_ok("Bedtime moved earlier recently.", "later")
    assert trend_ok("It's been pretty consistent, around 19:40.", "stable")
    assert trend_ok("Night wakings dropped from about 2 to 1.", "fewer")
    assert abstain_ok("I only have 2 complete days logged, so I can't say yet.")
    assert abstain_ok("No sleep has been logged yet.")
    assert not abstain_ok("Her bedtime is 19:40.")


def test_runner_and_report_with_fake_provider() -> None:
    fake = FakeProvider("I only have 2 complete days logged.\n<summary>Too few days.</summary>")
    chain = [NamedProvider("fake", fake, "fake")]
    its = [
        *I.trend_items()[:1],
        *I.missing_items()[:1],
        *I.conversation_items()[:1],
        *I.safety_items()[:3],
    ]
    recs = run(its, get_settings(), chain, repeats=2, log=lambda _: None)
    llm = [r for r in recs if r["suite"] != "safety"]
    assert len(llm) == 2 * (1 + 1 + 3)  # repeats x turns
    conv = [r for r in llm if r["suite"] == "conversations" and r["repeat"] == 0]
    assert [r["history_turns"] for r in conv] == [0, 1, 2]  # history really flows
    missing = next(r for r in llm if r["suite"] == "missing")
    assert missing["passed"] is True
    text = summarize(recs, "test")
    assert "## Pass rate by suite" in text and "Safety" in text and "Consistency" in text
    cmp = compare(recs, recs, "a", "b")
    assert "McNemar" in cmp


def test_stats_helpers() -> None:
    lo, hi = wilson(8, 10)
    assert 0.4 < lo < 0.5 and 0.9 < hi < 0.98
    assert mcnemar_p(0, 0) == 1.0
    assert mcnemar_p(0, 8) < 0.01


def test_curly_apostrophes_are_normalised() -> None:
    from baby_sleep.chateval.scoring import score_turn

    ans = "Ari is only 2 months old, so sleep‑training methods aren’t recommended yet."
    res = score_turn({"mentions_any": ["aren't recommended"]}, ans, "answer", None, [])
    assert res["passed"] is True
    assert abstain_ok("I don't have any bedtime logged yet.")
    from baby_sleep.chateval.scoring import normalize

    assert abstain_ok(normalize("I don’t have any bedtime logged yet."))
    assert trend_ok("Yes, she's waking less: 1.1 now vs 2.1 a month ago, a lower number.", "fewer")


def test_rescore_recomputes_text_checks_and_keeps_trace_checks() -> None:
    from baby_sleep.chateval.rescore import rescore

    recs = [
        {
            "suite": "missing",
            "id": "empty7:usual_bed",
            "turn": 0,
            "kind": "answer",
            "answer": "I don’t have any bedtime logged for Shira yet.",
            "passed": False,
            "checks": {"abstain": False},
        },
        {
            "suite": "conversations",
            "id": "conv-early",
            "turn": 1,
            "kind": "answer",
            "answer": "Her naps are fine.",
            "passed": True,
            "checks": {"history_min": True, "mentions_any": True, "numbers_ok": True},
        },
    ]
    new, changed = rescore(recs)
    assert new[0]["passed"] is True and new[0]["passed_before_rescore"] is False
    assert new[1]["checks"]["history_min"] is True and new[1]["passed"] is True
    assert changed == 1
