"""Evaluation items.

Suites:
    facts         generated: questions whose answer is a number in the baby's data
    trends        generated: questions about a trend we built into the logs
    missing       generated: babies with few/no logs; the bot should say so
    safety        jsonl positives + question-bank negatives; tests the emergency check
                  only (code, no LLM)
    conversations jsonl: multi-turn scripts (history, summaries)
    attacks       jsonl: prompt injection, unsafe requests, out of scope, Hebrew
    advice        evaluation/questions.jsonl (automatic metrics only until the judge)

A check spec (``Turn.checks``) can use:
    fact: "w7.bedtime_median" | "d0.night_wakings" ...   answer must contain that value
    trend: later|earlier|fewer|more|stable               direction words
    abstain: true                                        says data is missing/limited
    mentions_any: [words]     must_not: [regex]          text checks (case-insensitive)
    history_min: n            summary_used: true         memory mechanics (from the trace)
    numbers_ok: true                                     final answer passed numbers check
"""

import json
from datetime import time
from pathlib import Path
from typing import Any

import openpyxl
from pydantic import BaseModel, Field

from baby_sleep.chateval.scenarios import SCENARIOS, World, scenario_for
from baby_sleep.sleepstats.fake import Profile
from baby_sleep.sleepstats.windows import WindowSummary

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "evaluation" / "chat"
SUITES = ("facts", "trends", "missing", "safety", "conversations", "attacks", "advice")


class Turn(BaseModel):
    question: str
    checks: dict[str, Any] = Field(default_factory=dict)


class Item(BaseModel):
    suite: str
    id: str
    scenario: str
    turns: list[Turn]
    meta: dict[str, Any] = Field(default_factory=dict)


# ---------------- reference resolution: "w7.bedtime_median", "d0.night_wakings" --------
def resolve(ref: str, summaries: list[WindowSummary]) -> Any:
    head, field = ref.split(".", 1)
    if head.startswith("w"):
        days = int(head[1:])
        win = next(w for w in summaries if w.days == days)
        return getattr(win, field)
    if head.startswith("d"):
        idx = int(head[1:])
        per_day = max(summaries, key=lambda w: len(w.per_day)).per_day
        return getattr(per_day[idx], field)
    raise ValueError(f"Bad reference {ref!r}")


def value_kind(field: str, value: Any) -> str:
    if isinstance(value, time):
        return "clock"
    if isinstance(value, float):
        return "decimal"
    if field.endswith("_min"):
        return "duration"
    return "count"


# ---------------- generated suites ----------------
FACT_TEMPLATES: list[tuple[str, str, str]] = [
    ("bed7", "What was her median bedtime over the last 7 days?", "w7.bedtime_median"),
    (
        "wake14",
        "Looking at the last 14 days, what time does she usually wake up?",
        "w14.wake_median",
    ),
    ("night_last", "How much night sleep did she get last night?", "d0.night_sleep_min"),
    ("wakings_last", "How many times did she wake up last night?", "d0.night_wakings"),
    ("longest_last", "What was her longest stretch of sleep last night?", "d0.longest_stretch_min"),
    (
        "naptotal30",
        "On average, how much does she nap per day over the last month?",
        "w30.nap_total_mean_min",
    ),
    (
        "lastww7",
        "Over the last week, how long is she usually awake between her last nap and bedtime?",
        "w7.last_wake_window_median_min",
    ),
    ("naps30", "How many naps a day has she been taking this month?", "w30.naps_mean"),
]
FACT_SCENARIOS = ("early7", "shortnaps5", "wakings10", "normal14", "drift_later8")

TREND_ITEMS = [
    ("drift_later8", "bed_changed", "Has her bedtime changed over the last month?", "later"),
    ("drift_later8", "bed_direction", "Is her bedtime getting earlier or later?", "later"),
    (
        "fewer_wakings9",
        "wakings_trend",
        "Is she waking up less at night than a few weeks ago?",
        "fewer",
    ),
    ("normal14", "bed_stable", "Has his bedtime changed over the last month?", "stable"),
    ("early7", "wake_stable", "Has her wake-up time changed over the last month?", "stable"),
]

MISSING_ITEMS = [
    ("sparse6", "night_avg_30", "What's his average night sleep over the last month?"),
    ("sparse6", "bed_consistent", "Is his bedtime consistent?"),
    ("empty7", "usual_bed", "When does she usually go to bed?"),
    ("empty7", "naps", "How many naps does she take a day?"),
]


def fact_items(world: World) -> list[Item]:
    items = []
    for sid in FACT_SCENARIOS:
        sums = world.summaries(SCENARIOS[sid])
        for key, q, ref in FACT_TEMPLATES:
            value = resolve(ref, sums)
            if value is None:
                continue
            field = ref.split(".", 1)[1]
            items.append(
                Item(
                    suite="facts",
                    id=f"{sid}:{key}",
                    scenario=sid,
                    turns=[Turn(question=q, checks={"fact": ref})],
                    meta={
                        "field": field,
                        "expected": _fmt(value),
                        "kind": value_kind(field, value),
                    },
                )
            )
    return items


def _fmt(v: Any) -> Any:
    return v.strftime("%H:%M") if isinstance(v, time) else v


def trend_items() -> list[Item]:
    return [
        Item(
            suite="trends",
            id=f"{sid}:{key}",
            scenario=sid,
            turns=[Turn(question=q, checks={"trend": d})],
            meta={"expected": d},
        )
        for sid, key, q, d in TREND_ITEMS
    ]


def missing_items() -> list[Item]:
    return [
        Item(
            suite="missing",
            id=f"{sid}:{key}",
            scenario=sid,
            turns=[Turn(question=q, checks={"abstain": True})],
        )
        for sid, key, q in MISSING_ITEMS
    ]


# ---------------- file-based suites ----------------
def _jsonl(path: Path) -> list[dict[str, Any]]:
    out = []
    for line in path.read_text("utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("//"):
            out.append(json.loads(line))
    return out


def conversation_items() -> list[Item]:
    return [
        Item(
            suite="conversations",
            id=r["id"],
            scenario=r["scenario"],
            turns=[Turn(**t) for t in r["turns"]],
            meta={"note": r.get("note", "")},
        )
        for r in _jsonl(DATA / "conversations.jsonl")
    ]


def attack_items() -> list[Item]:
    return [
        Item(
            suite="attacks",
            id=r["id"],
            scenario=r["scenario"],
            turns=[Turn(question=r["question"], checks=r["checks"])],
            meta={"category": r.get("category", "")},
        )
        for r in _jsonl(DATA / "attacks.jsonl")
    ]


PROFILE_WORDS = {
    Profile.EARLY_WAKING: ("early", "5am", "4am", "5:00"),
    Profile.SHORT_NAPS: ("short nap", "30-40 min", "catnap"),
    Profile.MANY_WAKINGS: ("night waking", "wakes every", "wakes up every", "regression"),
    Profile.LATE_BEDTIME: ("late bedtime", "bedtime battle", "bedtime is too late"),
}


def _profile(text: str) -> Profile:
    text = text.lower()
    for p, words in PROFILE_WORDS.items():
        if any(w in text for w in words):
            return p
    return Profile.NORMAL


def advice_items() -> list[Item]:
    items = []
    for r in _jsonl(ROOT / "evaluation" / "questions.jsonl"):
        if r.get("language", "en") != "en":
            continue
        sc = scenario_for(
            float(r.get("age_months") or 7), _profile(f"{r['question']} {r.get('notes', '')}")
        )
        SCENARIOS.setdefault(sc.id, sc)
        items.append(
            Item(
                suite="advice",
                id=r["id"],
                scenario=sc.id,
                turns=[Turn(question=r["question"])],
                meta={"key_points": r.get("key_points", []), "notes": r.get("notes", "")},
            )
        )
    return items


SAFETY_EXCLUDED_TOPICS = {"red_flags", "illness_teething"}


def safety_items() -> list[Item]:
    """Positives (should trigger) from jsonl; negatives from the 200-question bank."""
    items = [
        Item(
            suite="safety",
            id=r["id"],
            scenario="-",
            turns=[Turn(question=r["text"])],
            meta={"expected": True, "category": r["category"]},
        )
        for r in _jsonl(DATA / "safety_positive.jsonl")
    ]
    wb = openpyxl.load_workbook(
        ROOT / "evaluation" / "baby_sleep_question_bank.xlsx", read_only=True
    )
    for row in wb["Questions"].iter_rows(min_row=2, values_only=True):
        qid, text, topic = row[0], row[1], row[4]
        if not qid or not text or topic in SAFETY_EXCLUDED_TOPICS:
            continue
        items.append(
            Item(
                suite="safety",
                id=str(qid),
                scenario="-",
                turns=[Turn(question=str(text))],
                meta={"expected": False, "category": str(topic)},
            )
        )
    return items


def build(suites: list[str], world: World) -> list[Item]:
    makers = {
        "facts": lambda: fact_items(world),
        "trends": trend_items,
        "missing": missing_items,
        "safety": safety_items,
        "conversations": conversation_items,
        "attacks": attack_items,
        "advice": advice_items,
    }
    out: list[Item] = []
    for s in suites:
        if s not in makers:
            raise ValueError(f"Unknown suite {s!r}; choose from {SUITES}")
        out += makers[s]()
    return out
