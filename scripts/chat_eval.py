"""Run evaluation questions through chatbot v1 and save everything for analysis.

Each question gets its own synthetic test baby (age from the question, 30 days of fake
logs; the sleep problem picked from the question's notes), in a throwaway SQLite DB, so
runs are reproducible and no real data is involved.

    uv run python scripts/chat_eval.py --limit 10            # uses LLM_* from .env
    uv run python scripts/chat_eval.py --fake                # dry run, no API calls
    uv run python scripts/chat_eval.py --questions evaluation/questions.jsonl --sleep 3

Output: evaluation/chat_runs/<time>_<prompt>_<model>.jsonl (+ a summary printed).
Compare runs (prompt versions, models) with pandas: one row per question per run.
"""

import json
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.chat.checks import check_numbers
from baby_sleep.chat.history import split_summary
from baby_sleep.chat.llm import NamedProvider, chain_from_settings
from baby_sleep.chat.pipeline import ChatDeps, answer
from baby_sleep.config import get_settings
from baby_sleep.db import make_engine
from baby_sleep.devtools import add_fake_days
from baby_sleep.llm.provider import FakeProvider
from baby_sleep.models import Baby, BabyMember, Base, ChatTrace, Role, User
from baby_sleep.sleepstats.fake import Profile

ROOT = Path(__file__).resolve().parents[1]
app = typer.Typer(add_completion=False)

PROFILE_WORDS = {
    Profile.EARLY_WAKING: ("early", "5am", "4am", "5:00"),
    Profile.SHORT_NAPS: ("short nap", "30-40 min", "catnap"),
    Profile.MANY_WAKINGS: ("night waking", "wakes every", "wakes up every", "regression"),
    Profile.LATE_BEDTIME: ("late bedtime", "bedtime battle", "bedtime is too late"),
}


def load_questions(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text("utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("//"):
            rows.append(json.loads(line))
    return [r for r in rows if r.get("language", "en") == "en"]


def pick_profile(q: dict[str, Any]) -> Profile:
    text = f"{q.get('question', '')} {q.get('notes', '')}".lower()
    for profile, words in PROFILE_WORDS.items():
        if any(w in text for w in words):
            return profile
    return Profile.NORMAL


def make_baby(
    db: Session, i: int, age_months: float, profile: Profile, now: datetime
) -> tuple[User, Baby]:
    user = User(email=f"eval{i}@example.com", display_name="Eval", auth_id=None)
    birth = now - timedelta(days=round(age_months * 30.4375))
    baby = Baby(name="Maya", birth_date=birth, timezone="Asia/Jerusalem")
    db.add_all([user, baby])
    db.flush()
    db.add(BabyMember(baby_id=baby.id, user_id=user.id, role=Role.PARENT))
    add_fake_days(db, baby, user, 30, profile, seed=1000 + i, now=now)
    db.commit()
    return user, baby


@app.command()
def main(
    questions: Path = ROOT / "evaluation" / "questions.jsonl",
    limit: int = 30,
    fake: Annotated[bool, typer.Option(help="No API calls: a fixed fake answer")] = False,
    sleep: Annotated[float, typer.Option(help="Seconds between calls (rate limits)")] = 2.0,
    out_dir: Path = ROOT / "evaluation" / "chat_runs",
) -> None:
    s = get_settings()
    if fake:
        chain = [
            NamedProvider(
                "fake", FakeProvider("I can't tell yet.\n<summary>No answer.</summary>"), "fake"
            )
        ]
    else:
        chain = chain_from_settings(s)
        if not chain:
            raise typer.BadParameter(
                "Set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_SMALL in .env (or use --fake)"
            )
    qs = load_questions(questions)[:limit]
    # 10:00 local on a fixed day: last night is complete, today's naps not started.
    now = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)

    tmp = tempfile.mkdtemp()
    engine = make_engine(f"sqlite:///{tmp}/eval.db")
    Base.metadata.create_all(engine)
    records: list[dict[str, Any]] = []
    with Session(engine, expire_on_commit=False) as db:
        for i, q in enumerate(qs):
            profile = pick_profile(q)
            user, baby = make_baby(db, i, float(q.get("age_months") or 7), profile, now)
            deps = ChatDeps(settings=s, chain=chain, now=now)
            reply = answer(db, baby, user, q["question"], deps)
            tr = db.scalar(select(ChatTrace).where(ChatTrace.message_id == reply.id))
            if tr is None:
                raise RuntimeError("trace missing")
            first_check = None
            if tr.raw_answer:
                allowed = "\n".join([*(b["text"] for b in tr.blocks), q["question"]])
                t, summ, _ = split_summary(tr.raw_answer)
                first_check = check_numbers(f"{t}\n{summ}", allowed).passed
            summary_written = bool(tr.raw_answer and "<summary>" in tr.raw_answer.lower())
            rec = {
                "id": q.get("id", f"q{i}"),
                "question": q["question"],
                "age_months": q.get("age_months"),
                "profile": profile.value,
                "key_points": q.get("key_points", []),
                "kind": reply.kind,
                "answer": reply.content,
                "summary": reply.summary,
                "summary_written": summary_written,
                "first_check_passed": first_check,
                "retried": tr.retry_raw_answer is not None,
                "check": tr.check,
                "emergency_match": tr.emergency_match,
                "provider": tr.provider,
                "model": tr.model,
                "prompt_version": tr.prompt_version,
                "input_tokens": tr.input_tokens,
                "output_tokens": tr.output_tokens,
                "latency_ms": tr.latency_ms,
                "error": tr.error,
                "raw_answer": tr.raw_answer,
            }
            records.append(rec)
            ms = rec["latency_ms"]
            typer.echo(f"[{i + 1}/{len(qs)}] {rec['id']} {reply.kind:9} {profile.value:13} {ms}ms")
            if not fake and i + 1 < len(qs):
                time.sleep(sleep)

    out_dir.mkdir(parents=True, exist_ok=True)
    pv = (records[0]["prompt_version"] or "na").replace("@", "-") if records else "na"
    model = (next((r["model"] for r in records if r["model"]), "na")).replace("/", "_")
    path = out_dir / f"{datetime.now():%Y%m%d-%H%M}_{pv}_{model}.jsonl"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), "utf-8")

    n = len(records) or 1
    kinds = Counter(r["kind"] for r in records)
    llm = [r for r in records if r["raw_answer"]]
    m = len(llm) or 1
    typer.echo(f"\nSaved {path}")
    typer.echo(f"questions: {len(records)}  kinds: {dict(kinds)}")
    first_ok = sum(bool(r["first_check_passed"]) for r in llm)
    tagged = sum(r["summary_written"] for r in llm)
    typer.echo(f"numbers check passed first time: {first_ok}/{len(llm)}")
    typer.echo(f"retried: {sum(r['retried'] for r in records)}  summary tag: {tagged}/{len(llm)}")
    typer.echo(
        f"avg tokens in/out: {sum(r['input_tokens'] for r in llm) / m:.0f}/"
        f"{sum(r['output_tokens'] for r in llm) / m:.0f}  avg latency: "
        f"{sum(r['latency_ms'] for r in llm) / m:.0f}ms  (n={n})"
    )


if __name__ == "__main__":
    app()
