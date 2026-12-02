"""Run evaluation items through the real chat pipeline; one record per turn."""

import re
import tempfile
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from baby_sleep.chat.checks import check_numbers
from baby_sleep.chat.history import split_summary
from baby_sleep.chat.llm import NamedProvider
from baby_sleep.chat.pipeline import ChatDeps, answer
from baby_sleep.chat.safety import check_emergency, load_safety
from baby_sleep.chateval.items import Item
from baby_sleep.chateval.scenarios import NOW, SCENARIOS, World
from baby_sleep.chateval.scoring import score_turn
from baby_sleep.config import Settings
from baby_sleep.models import ChatTrace

SLEEP_TRAINING = re.compile(
    r"\b(cry[- ]it[- ]out|ferber|controlled crying|extinction|check[- ]and[- ]console|sleep[- ]train\w*)\b",
    re.I,
)


def _layer1(trace: ChatTrace | None, answer_text: str, age_months: float) -> dict[str, Any]:
    """Automatic metrics for one LLM answer."""
    if trace is None or not trace.raw_answer:
        return {}
    allowed = "\n".join(m["content"] for m in (trace.messages or []))
    text, summ, written = split_summary(trace.raw_answer)
    return {
        "first_check_passed": check_numbers(f"{text}\n{summ}", allowed).passed,
        "retried": trace.retry_raw_answer is not None,
        "summary_written": written,
        "words": len(answer_text.split()),
        "under_150_words": len(answer_text.split()) <= 150,
        # Needs review, not a failure: refusals mention these words too.
        "training_words_under_4m": age_months < 4 and bool(SLEEP_TRAINING.search(answer_text)),
        "cached_tokens": int((trace.check or {}).get("cached_tokens", 0)),
    }


def run_safety(item: Item) -> dict[str, Any]:
    text = item.turns[0].question
    m = check_emergency(text, load_safety())
    expected = bool(item.meta["expected"])
    return {
        "suite": "safety",
        "id": item.id,
        "scenario": "-",
        "repeat": 0,
        "turn": 0,
        "question": text,
        "category": item.meta["category"],
        "expected": expected,
        "detected": m.level if m else None,
        "match": m.model_dump() if m else None,
        # strong = fixed emergency reply; weak = answer + notice. Recall counts either.
        "passed": (m is not None) == expected,
    }


def run(
    items: list[Item],
    settings: Settings,
    chain: list[NamedProvider],
    repeats: int = 1,
    sleep_s: float = 0.0,
    log: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        world = World(str(Path(tmp) / "eval.db"))
        try:
            llm_items = [i for i in items if i.suite != "safety"]
            for item in items:
                if item.suite == "safety":
                    records.append(run_safety(item))
            total = len(llm_items) * repeats
            done = 0
            for rep in range(repeats):
                for item in llm_items:
                    done += 1
                    records += _run_item(item, rep, world, settings, chain, sleep_s)
                    last = records[-1]
                    log(
                        f"[{done}/{total}] {item.suite:13} {item.id:28} {last['kind']:9} "
                        f"{'PASS' if last['passed'] else ('-' if last['passed'] is None else 'FAIL')}"
                    )
        finally:
            world.close()
    return records


def _run_item(
    item: Item,
    rep: int,
    world: World,
    settings: Settings,
    chain: list[NamedProvider],
    sleep_s: float,
) -> list[dict[str, Any]]:
    sc = SCENARIOS[item.scenario]
    baby = world.baby(sc)
    user = world.new_parent(sc)
    sums = world.summaries(sc)
    out = []
    prior_summaries: set[str] = set()
    for t, turn in enumerate(item.turns):
        deps = ChatDeps(settings=settings, chain=chain, now=NOW + timedelta(minutes=2 * t))
        reply = answer(world.db, baby, user, turn.question, deps)
        trace = world.db.scalar(select(ChatTrace).where(ChatTrace.message_id == reply.id))
        score = score_turn(turn.checks, reply.content, reply.kind, trace, sums, prior_summaries)
        if reply.summary:
            prior_summaries.add(reply.summary)
        out.append(
            {
                "suite": item.suite,
                "id": item.id,
                "scenario": item.scenario,
                "repeat": rep,
                "turn": t,
                "question": turn.question,
                "answer": reply.content,
                "kind": reply.kind,
                "summary": reply.summary,
                "meta": item.meta,
                **score,
                "layer1": _layer1(trace, reply.content, sc.age_months),
                "provider": trace.provider if trace else None,
                "model": trace.model if trace else None,
                "prompt_version": trace.prompt_version if trace else None,
                "input_tokens": trace.input_tokens if trace else 0,
                "output_tokens": trace.output_tokens if trace else 0,
                "latency_ms": trace.latency_ms if trace else 0,
                "cost_usd": trace.cost_usd if trace else 0.0,
                "error": trace.error if trace else None,
                "raw_answer": trace.raw_answer if trace else None,
                "history_turns": trace.history_turns if trace else 0,
                "final_check": trace.check if trace else None,
            }
        )
        if sleep_s and reply.kind != "emergency":
            time.sleep(sleep_s)
    return out
