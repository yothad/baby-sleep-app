"""One chat turn, end to end:

1. emergency pre-check (strong match -> fixed reply, no LLM; a weak match gets it too
   whenever there is no LLM answer to put the notice on: #473)
2. gather context blocks (rules by age, profile, age band, sleep windows, now)
3. fit to the token budget, render the template (system message)
4. history (current conversation, older answers as summaries) + the parent's message,
5. one LLM call through the outbound gate (llm/gate.py), which takes names and exact dates
   out (main provider, fallback on error)
6. split off the hidden <summary>, numbers check; on failure one retry, then a
   safe fallback reply; the names go back into the answer
7. save: chat_messages (both turns), chat_traces (everything), llm_calls (cost)
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.chat import sources
from baby_sleep.chat.blocks import fit_to_budget, to_slots
from baby_sleep.chat.checks import check_numbers
from baby_sleep.chat.contracts import CheckResult, ContextBlock, SafetyConfig
from baby_sleep.chat.history import build_history, split_summary
from baby_sleep.chat.llm import NamedProvider, complete
from baby_sleep.chat.safety import check_emergency, load_safety, reply_for, rules_for
from baby_sleep.chat.templates import load_template, render
from baby_sleep.config import Settings
from baby_sleep.llm.gate import clean
from baby_sleep.llm.provider import LLMError, LLMResult, Message, cost_usd
from baby_sleep.models import Baby, ChatMessage, ChatTrace, LLMCall, User

TEMPLATE = "answer_v1"
TEMPERATURE = 0.2
FALLBACK_ERROR = (
    "Sorry, I can't answer right now (the assistant is unavailable). Please try again in a "
    "few minutes."
)
FALLBACK_UNVERIFIED = (
    "I couldn't give an answer that matches your baby's logged data, so I'd rather not "
    "guess. You can see the exact times in the log, or try asking in a different way."
)
RETRY_NOTE = (
    "Your answer used numbers that are not in the data or the conversation: {unknown}. "
    "Rewrite it using only numbers that appear there (or none), and end with the "
    "<summary></summary> line again."
)


@dataclass
class ChatDeps:
    settings: Settings
    chain: list[NamedProvider]
    safety: SafetyConfig = field(default_factory=load_safety)
    now: datetime | None = None  # fixed in tests / eval


def load_rows(db: Session, baby_id: object, user_id: object, limit: int = 60) -> list[ChatMessage]:
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.baby_id == baby_id, ChatMessage.user_id == user_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def answer(
    db: Session, baby: Baby, user: User, question: str, deps: ChatDeps, *, over_limit: bool = False
) -> ChatMessage:
    """``over_limit``: only for a possible emergency, which then gets the fixed reply."""
    s = deps.settings
    now = deps.now or datetime.now(UTC)
    question = question.strip()
    previous = load_rows(db, baby.id, user.id)

    user_msg = ChatMessage(
        baby_id=baby.id, user_id=user.id, role="user", content=question, created_at=now
    )
    db.add(user_msg)
    trace = ChatTrace(baby_id=baby.id, user_id=user.id, question=question, created_at=now)

    # 1. emergency pre-check
    months = sources.age_months(baby, now.astimezone(ZoneInfo(baby.timezone)).date())
    match = check_emergency(question, deps.safety, months)
    trace.emergency_match = match.model_dump() if match else None
    alarm = reply_for(match, deps.safety) if match is not None else None
    if match is not None and (match.level == "strong" or over_limit):
        return _finish(db, trace, baby, user, now, alarm or "", None, "emergency")

    # 2-3. context -> prompt
    rules = rules_for(months, deps.safety)
    redactor = sources.redactor_for(db, baby, user, now)
    blocks = sources.gather(db, baby, rules, months, now, has_name=redactor.knows_baby)
    kept, dropped = fit_to_budget(blocks, s.chat_context_budget_tokens)
    template = load_template(TEMPLATE)
    system = render(template, to_slots(kept))

    # 4. history + question
    history = build_history(
        previous,
        now,
        s.chat_history_turns,
        s.chat_full_answers,
        timedelta(hours=s.chat_session_gap_hours),
    )
    # Cleaned here too, so the trace and the numbers check see exactly what the gate sends.
    turns = clean([*history, Message(role="user", content=question)], redactor)
    messages = clean([Message(role="system", content=system), *turns], redactor)

    trace.prompt_version = template.version
    trace.rule_ids = [r.id for r in rules]
    trace.blocks = [_block_json(b) for b in kept]
    trace.dropped_blocks = [_block_json(b) for b in dropped]
    trace.history_turns = sum(1 for m in history if m.role == "user")

    # 5. LLM call
    try:
        result, used, errors = complete(
            deps.chain, messages, s.llm_max_output_tokens, TEMPERATURE, redactor=redactor
        )
    except LLMError as e:
        trace.messages = [m.model_dump() for m in messages]
        trace.error = str(e)[:2000]
        return _no_answer(db, trace, baby, user, now, alarm, FALLBACK_ERROR)
    trace.error = "; ".join(errors)[:2000] or None
    trace.provider, trace.model = used.name, result.model
    trace.raw_answer = result.text
    usage = [result]

    # 6. summary + numbers check (+ one retry)
    allowed = "\n".join([*(b.text for b in kept), *(m.content for m in turns)])
    text, summary, check = _split_and_check(result.text, allowed)
    if not check.passed:
        retry_msgs = [
            *messages,
            Message(role="assistant", content=result.text),
            Message(role="user", content=RETRY_NOTE.format(unknown=", ".join(check.unknown))),
        ]
        try:
            retry, used, _ = complete(
                deps.chain, retry_msgs, s.llm_max_output_tokens, TEMPERATURE, redactor=redactor
            )
            usage.append(retry)
            trace.retry_raw_answer = retry.text
            text, summary, check = _split_and_check(retry.text, allowed)
        except LLMError as e:
            trace.error = f"{trace.error or ''} retry: {e}"[:2000]
    trace.messages = [m.model_dump() for m in messages]
    trace.check = check.model_dump()
    _add_usage(trace, usage, s)

    if not check.passed:
        return _no_answer(db, trace, baby, user, now, alarm, FALLBACK_UNVERIFIED)
    text, summary = redactor.restore(text), redactor.restore(summary)
    if match is not None:  # weak emergency match: answer, with the notice on top
        text = f"{deps.safety.emergency_notice}\n\n{text}"
    return _finish(db, trace, baby, user, now, text, summary, "answer")


def _no_answer(
    db: Session,
    trace: ChatTrace,
    baby: Baby,
    user: User,
    now: datetime,
    alarm: str | None,
    sorry: str,
) -> ChatMessage:
    """No LLM answer to show: "sorry", or the fixed reply for a possible emergency. A notice
    in the "sorry" text wouldn't be seen: the screen shows its own words for a fallback."""
    if alarm is not None:
        return _finish(db, trace, baby, user, now, alarm, None, "emergency")
    return _finish(db, trace, baby, user, now, sorry, None, "fallback")


def _split_and_check(raw: str, allowed: str) -> tuple[str, str, CheckResult]:
    text, summary, _ = split_summary(raw)
    return text, summary, check_numbers(f"{text}\n{summary}", allowed)


def _block_json(b: ContextBlock) -> dict[str, object]:
    return {**b.model_dump(), "tokens_est": b.tokens_est}


def _add_usage(trace: ChatTrace, results: list[LLMResult], s: Settings) -> None:
    trace.input_tokens = sum(r.input_tokens for r in results)
    trace.output_tokens = sum(r.output_tokens for r in results)
    trace.latency_ms = sum(r.latency_ms for r in results)
    trace.cost_usd = round(sum(cost_usd(r, s.llm_prices) for r in results), 6)
    cached = sum(r.cached_tokens for r in results)
    if cached:
        trace.check = {**(trace.check or {}), "cached_tokens": cached}


def _finish(
    db: Session,
    trace: ChatTrace,
    baby: Baby,
    user: User,
    now: datetime,
    text: str,
    summary: str | None,
    kind: str,
) -> ChatMessage:
    reply = ChatMessage(
        baby_id=baby.id,
        user_id=user.id,
        role="assistant",
        content=text,
        summary=summary,
        kind=kind,
        created_at=now + timedelta(milliseconds=1),  # keeps order stable in history
    )
    db.add(reply)
    db.flush()
    trace.message_id = reply.id
    trace.kind = kind
    trace.answer = text
    trace.summary = summary
    db.add(trace)
    db.add(
        LLMCall(
            user_id=user.id,
            baby_id=baby.id,
            step="chat" if kind == "answer" else kind[:16],
            language="en",
            prompt_version=(trace.prompt_version or "")[:32] or None,
            model=trace.model,
            input_tokens=trace.input_tokens or 0,
            output_tokens=trace.output_tokens or 0,
            cost_usd=trace.cost_usd or 0.0,
            latency_ms=trace.latency_ms or 0,
            sources=json.dumps([b["source_id"] for b in (trace.blocks or [])]),
        )
    )
    db.commit()
    db.refresh(reply)
    return reply
