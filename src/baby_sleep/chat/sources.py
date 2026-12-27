"""Context sources: plain functions that each return ContextBlocks.

v2 skills (RAG documents, method cards, curated FAQ) become more functions here.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.chat.contracts import ContextBlock, Rule
from baby_sleep.llm.redact import BABY, PERSON, Redactor
from baby_sleep.models import Baby, BabyMember, SleepSession, User
from baby_sleep.planning.rules import band_for
from baby_sleep.sleepstats.render import clock, dur, render_windows
from baby_sleep.sleepstats.store import window_summaries


def age_months(baby: Baby, on: date) -> float | None:
    if baby.birth_date is None:
        return None
    born = baby.birth_date.astimezone(ZoneInfo(baby.timezone)).date()
    return max(0.0, round((on - born).days / 30.4375, 1))


def rule_blocks(rules: list[Rule]) -> list[ContextBlock]:
    return [
        ContextBlock(kind="rules", source_id=f"rule:{r.id}", priority=0, text=f"- {r.text}")
        for r in rules
    ]


def redactor_for(db: Session, baby: Baby, user: User, now: datetime) -> Redactor:
    """What the outbound gate must take out for this chat: the baby, the people who follow
    the baby (also a consultant whose access ended) and the parent's other babies."""
    people = db.scalars(
        select(User.display_name)
        .join(BabyMember, BabyMember.user_id == User.id)
        .where(BabyMember.baby_id == baby.id)
        .order_by(BabyMember.created_at, BabyMember.id)
    ).all()
    siblings = db.scalars(
        select(Baby.name)
        .join(BabyMember, BabyMember.baby_id == Baby.id)
        .where(BabyMember.user_id == user.id, Baby.id != baby.id)
        .order_by(BabyMember.created_at, BabyMember.id)
    ).all()
    tz = ZoneInfo(baby.timezone)
    return Redactor(
        baby.name,
        [*people, *siblings],
        today=now.astimezone(tz).date(),
        birth=baby.birth_date.astimezone(tz).date() if baby.birth_date else None,
    )


def profile_block(baby: Baby, months: float | None, has_name: bool = True) -> ContextBlock:
    """The baby's age in months. Never the name, birth date or timezone name: this text
    goes to the LLM provider."""
    age = "unknown (birth date not set in the app)" if months is None else f"{months:g} months"
    called = (
        f'Call them {BABY}, written exactly like that, or "the baby": the app puts the real '
        f"name in. {PERSON}1, {PERSON}2 and so on are people in the family."
        if has_name
        else 'Call them "the baby".'
    )
    return ContextBlock(
        kind="profile",
        source_id=f"baby:{baby.id}",
        priority=0,
        text=f"Age: {age}. {called} All times are the baby's local time.",
    )


def age_band_block(months: float | None) -> ContextBlock | None:
    if months is None:
        return None
    b = band_for(months)
    lines = [
        f"{b.label}: total sleep {b.total_sleep_hours.min:g}-{b.total_sleep_hours.max:g} "
        f"hours per 24h; naps per day {b.naps_per_day.min:g}-{b.naps_per_day.max:g}; "
        f"wake windows {dur(b.wake_window_min.min)}-{dur(b.wake_window_min.max)}; "
        f"typical bedtime {clock(b.bedtime_range[0])}-{clock(b.bedtime_range[1])}; "
        f"sleep training {'can be considered' if b.sleep_training_allowed else 'not suitable'}.",
        *[f"- {n}" for n in b.notes[:3]],
    ]
    return ContextBlock(
        kind="age_band", source_id=f"age_band:{b.id}", priority=1, text="\n".join(lines)
    )


def sleep_block(db: Session, baby: Baby, now: datetime) -> ContextBlock:
    summaries = window_summaries(db, baby, now)
    end = summaries[0].end.isoformat() if summaries else "none"
    return ContextBlock(
        kind="sleep",
        source_id=f"sleep_windows:{end}",
        priority=0,
        text=render_windows(summaries),
    )


def now_block(db: Session, baby: Baby, now: datetime) -> ContextBlock:
    tz = ZoneInfo(baby.timezone)
    local = now.astimezone(tz)
    open_s = db.scalar(
        select(SleepSession).where(SleepSession.baby_id == baby.id, SleepSession.end_at.is_(None))
    )
    if open_s is not None:
        since = open_s.start_at
        state = f"asleep since {clock(since.astimezone(tz).time())}"
    else:
        since = db.scalar(
            select(SleepSession.end_at)
            .where(SleepSession.baby_id == baby.id, SleepSession.end_at.is_not(None))
            .order_by(SleepSession.end_at.desc())
            .limit(1)
        )
        state = f"awake since {clock(since.astimezone(tz).time())}" if since else "no sleep logged"
    elapsed = f" ({dur((now - since).total_seconds() / 60)})" if since else ""
    return ContextBlock(
        kind="now",
        source_id="now",
        priority=0,
        text=f"It is {local:%a %d %b}, {clock(local.time())}. The baby is {state}{elapsed}.",
    )


def gather(
    db: Session,
    baby: Baby,
    rules: list[Rule],
    months: float | None,
    now: datetime | None = None,
    *,
    has_name: bool = True,
) -> list[ContextBlock]:
    now = now or datetime.now(UTC)
    blocks = [*rule_blocks(rules), profile_block(baby, months, has_name)]
    band = age_band_block(months)
    if band is not None:
        blocks.append(band)
    blocks += [sleep_block(db, baby, now), now_block(db, baby, now)]
    return blocks
