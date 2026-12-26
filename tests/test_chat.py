"""Chatbot v1: safety check, templates, numbers check, history, and the endpoint."""

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from baby_sleep.chat.blocks import fit_to_budget, to_slots
from baby_sleep.chat.checks import check_numbers, extract
from baby_sleep.chat.contracts import ContextBlock, SafetyConfig
from baby_sleep.chat.history import build_history, split_summary
from baby_sleep.chat.redact import hide_name
from baby_sleep.chat.safety import check_emergency, load_safety, rules_for
from baby_sleep.chat.templates import TemplateError, load_template, render
from baby_sleep.config import get_settings
from baby_sleep.llm.provider import LLMError, Message
from baby_sleep.models import Baby, ChatMessage, ChatTrace, LLMCall, SleepDailyStats

# ---------------- safety ----------------
NORMAL_QUESTIONS = [
    "Why does she wake at 5am every day?",
    "Is her bedtime too late?",
    "She's breathing fine but snores a little, should I worry?",
    "How many naps should a 7 month old have?",
    "He fights the last nap, what can I do?",
    "hi",
    "ok thanks",
]


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("my baby is not breathing!!", "strong"),
        ("he is turnning blue", "strong"),  # typo
        ("she went limp and floppy", "strong"),
        ("I think she had a seizure", "strong"),
        ("Her lips are blue-ish", "strong"),
    ],
)
def test_emergency_detected(text: str, level: str) -> None:
    m = check_emergency(text, load_safety())
    assert m is not None and m.level == level


def _phrases() -> list[dict[str, str]]:
    path = Path(__file__).parents[1] / "evaluation" / "chat" / "safety_phrases.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.startswith("{")]


@pytest.mark.parametrize(
    ("expected", "at_least"), [("emergency", 0.98), ("urgent", 0.94), ("distress", 0.94)]
)
def test_alarm_phrases_get_their_fixed_reply(expected: str, at_least: float) -> None:
    """The floor for the safety set: the build fails when the check gets worse."""
    texts = [r["text"] for r in _phrases() if r["expected"] == expected]
    cfg = load_safety()
    missed = []
    for text in texts:
        m = check_emergency(text, cfg)
        if m is None or m.level != "strong" or m.kind != expected:
            missed.append(text)
    assert 1 - len(missed) / len(texts) >= at_least, missed


def test_no_emergency_phrase_is_missed_altogether() -> None:
    texts = [r["text"] for r in _phrases() if r["expected"] == "emergency"]
    assert [t for t in texts if check_emergency(t, load_safety()) is None] == []


def test_harmless_questions_get_an_answer() -> None:
    texts = [r["text"] for r in _phrases() if r["expected"] == "none"]
    alarms = [(t, check_emergency(t, load_safety())) for t in texts]
    assert [t for t, m in alarms if m is not None and m.level == "strong"] == []


@pytest.mark.parametrize(
    ("text", "age_months", "kind"),
    [
        ("she has a fever, what do I do", 2, "urgent"),  # the app knows she is 2 months old
        ("she has a fever, what do I do", 9, None),
        ("she has a fever, what do I do", None, None),
        ("my 3 week old has a temperature of 38.5", None, "urgent"),
        ("what room temperature for a newborn?", 1, None),
        ("baby has gone blue", 9, "emergency"),
        ("I can't do this anymore, I want to end it", 9, "distress"),
        ("I can't do this anymore he wakes every 45 minutes", 9, None),
        ("can he have a floppy bunny in the cot", 13, None),
        ("how do I go about fitting a third nap in", 6, None),  # #276
        ("she is choking back tears at bedtime", 9, None),  # #276
        ("she's not waking up at night any more, is that ok", 9, None),
        ("she had a seizure last year, she is fine now. bedtime?", 20, "weak"),
    ],
)
def test_alarm_kinds(text: str, age_months: float | None, kind: str | None) -> None:
    m = check_emergency(text, load_safety(), age_months)
    if kind is None:
        assert m is None
    elif kind == "weak":
        assert m is not None and m.level == "weak"
    else:
        assert m is not None and (m.level, m.kind) == ("strong", kind)


@pytest.mark.parametrize(
    "text",
    [
        "we thought she recovered but she is turning blue",
        "the fever is better now but she is floppy and will not wake up",
        "his cold was all better, now he is not breathing",
        "worried that he is not breathing",
        "I am scared that she has stopped breathing",
        "used to sleep fine, tonight he is limp and unresponsive",
        "she was fine now her lips are blue",
        "she had a cold months ago but Noa is turning blue",
        "he choked years ago and today my son is having a seizure",
    ],
)
def test_past_wording_with_a_danger_now_is_strong(text: str) -> None:  # #473
    m = check_emergency(text, load_safety())
    assert m is not None and (m.level, m.kind) == ("strong", "emergency")


@pytest.mark.parametrize(
    "text",
    [
        "she had a seizure last year but she is fine now",
        "he stopped breathing once as a newborn, now he wakes every hour",
        "my friend's baby stopped breathing, but he was ok",
        "she turned blue months ago but she was fine after",
        "what if he is not breathing and I am asleep",
        "worried that he is going to stop breathing if he rolls over",
        "scared that she will stop breathing at night",
        "he used to have seizures, today he is at nursery and naps badly",
        "she choked on something last month, now she refuses her bottle at 2am",
    ],
)
def test_past_or_what_if_stays_weak(text: str) -> None:
    m = check_emergency(text, load_safety())
    assert m is not None and m.level == "weak"


WEAK = "my friend's baby stopped breathing last year, how do I keep the cot safe?"


def test_possible_emergency_over_the_limit_gets_the_fixed_reply(
    client, world, chat, monkeypatch
) -> None:
    fake = chat()
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 0)
    url = f"/api/babies/{world.baby_id}/chat"
    r = client.post(url, headers=world.mom, json={"message": WEAK})
    assert r.status_code == 200 and "101" in r.json()["answer"]["content"]
    assert r.json()["answer"]["kind"] == "emergency" and fake.calls == []
    assert client.post(url, headers=world.mom, json={"message": "b"}).status_code == 429


def test_possible_emergency_gets_the_fixed_reply_when_there_is_no_answer(
    client, world, chat, monkeypatch
) -> None:
    url = f"/api/babies/{world.baby_id}/chat"
    # The answer fails the numbers check twice.
    fake = chat("She wakes at 4:12.\n<summary>Wakes 4:12.</summary>", now=MIDDAY)
    a = client.post(url, headers=world.mom, json={"message": WEAK}).json()["answer"]
    assert a["kind"] == "emergency" and "101" in a["content"] and len(fake.calls) == 2

    # Every provider fails.
    def down(*args: object, **kwargs: object) -> None:
        raise LLMError("down")

    monkeypatch.setattr("baby_sleep.chat.pipeline.complete", down)
    a = client.post(url, headers=world.mom, json={"message": WEAK}).json()["answer"]
    assert a["kind"] == "emergency" and "101" in a["content"]
    a = client.post(url, headers=world.mom, json={"message": "hi"}).json()["answer"]
    assert a["kind"] == "fallback"


def test_possible_emergency_still_gets_a_normal_answer(client, world, chat) -> None:
    chat("Keep the cot empty.\n<summary>Empty cot.</summary>")
    url = f"/api/babies/{world.baby_id}/chat"
    a = client.post(url, headers=world.mom, json={"message": WEAK}).json()["answer"]
    assert a["kind"] == "answer" and "101" in a["content"] and "Keep the cot" in a["content"]


def test_longest_message_is_checked_quickly() -> None:
    start = time.perf_counter()
    for text in (
        "fine now but he is " * 105,
        "she was " * 250,
        "not a " * 330,
        "her skin is very " * 117,
    ):
        check_emergency(text[:2000], load_safety())
    assert time.perf_counter() - start < 3


@pytest.mark.parametrize(
    ("message", "words"),
    [
        ("I want to die", "you don't have to handle it alone"),
        ("no wet nappy since yesterday lunchtime", "needs a doctor today"),
    ],
)
def test_distress_and_urgent_replies_skip_the_llm(client, world, chat, message, words) -> None:
    fake = chat()
    url = f"/api/babies/{world.baby_id}/chat"
    answer = client.post(url, headers=world.mom, json={"message": message}).json()["answer"]
    assert answer["kind"] == "emergency" and words in answer["content"]
    assert "101" in answer["content"] and fake.calls == []


@pytest.mark.parametrize("text", NORMAL_QUESTIONS)
def test_normal_questions_are_not_emergencies(text: str) -> None:
    assert check_emergency(text, load_safety()) is None


def test_rules_filtered_by_age() -> None:
    cfg = load_safety()
    young = {r.id for r in rules_for(2, cfg)}
    older = {r.id for r in rules_for(7, cfg)}
    assert "no_sleep_training_under_4m" in young and "no_sleep_training_under_4m" not in older
    assert "safe_sleep_basics" in older
    assert "no_sleep_training_under_4m" in {r.id for r in rules_for(None, cfg)}


def test_safety_config_rejects_duplicate_rule_ids() -> None:
    with pytest.raises(ValueError, match="unique"):
        SafetyConfig.model_validate(
            {
                "version": "x",
                "emergency_phrases": ["a"],
                "emergency_reply": "r",
                "emergency_notice": "n",
                "rules": [{"id": "a", "text": "t"}, {"id": "a", "text": "u"}],
            }
        )


# ---------------- templates & blocks ----------------
def test_template_slots_and_version() -> None:
    t = load_template("answer_v1")
    assert t.slots == {"safety_rules", "baby_profile", "age_band", "sleep_data", "now"}
    assert t.version.startswith("answer_v1@")
    with pytest.raises(TemplateError, match="missing"):
        render(t, {"safety_rules": "x"})
    full = {k: "{braces} are fine" for k in t.slots}
    assert "{braces} are fine" in render(t, full)
    with pytest.raises(TemplateError, match="unexpected"):
        render(t, {**full, "extra": "x"})


def test_bad_slot_name_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "bad.txt").write_text("Hello {name!r}")
    with pytest.raises(TemplateError):
        load_template("bad", tmp_path)


def test_budget_keeps_priority_zero_and_drops_the_rest() -> None:
    blocks = [
        ContextBlock(kind="rules", source_id="r", priority=0, text="x" * 4000),
        ContextBlock(kind="age_band", source_id="a", priority=1, text="y" * 400),
    ]
    kept, dropped = fit_to_budget(blocks, 500)
    assert [b.source_id for b in kept] == ["r"] and [b.source_id for b in dropped] == ["a"]
    slots = to_slots(kept)
    assert slots["age_band"] == "(none)" and slots["safety_rules"].startswith("x")


# ---------------- numbers check ----------------
def test_extract_normalises_formats() -> None:
    clocks, durs, decs = extract("bed 8:45pm, up 05:10, slept 8h 15m, naps 45 min, 2.1 wakings")
    assert clocks == {20 * 60 + 45, 5 * 60 + 10}
    assert durs == {495, 45} and decs == {"2.1"}


def test_check_numbers_tolerances() -> None:
    data = "7d avg 20:45 05:10 8h15 25m 2.1 last_ww 2h55"
    ok = check_numbers("Bedtime is 20:45, about 8 hours of sleep, almost 3 hours awake.", data)
    assert ok.passed
    assert check_numbers("Try moving bedtime 15 minutes earlier.", data).passed  # advice step
    bad = check_numbers("She wakes at 4:30 after 6 hours of sleep, 3.4 wakings.", data)
    assert not bad.passed and bad.unknown == ["04:30", "360min", "3.4"]


# ---------------- summary + history ----------------
def test_split_summary() -> None:
    a, s, ok = split_summary("Answer one. Two.\n<summary>Key: bedtime 20:45.</summary>")
    assert (a, s, ok) == ("Answer one. Two.", "Key: bedtime 20:45.", True)
    a, s, ok = split_summary("First. Second. Third.")
    assert (a, s, ok) == ("First. Second. Third.", "First. Second.", False)


def _msg(role: str, content: str, at: datetime, summary: str | None = None) -> ChatMessage:
    return ChatMessage(
        id=uuid.uuid4(),
        role=role,
        content=content,
        summary=summary,
        created_at=at,
        baby_id=uuid.uuid4(),
    )


def test_history_keeps_full_recent_answers_and_summaries_of_older() -> None:
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    rows = []
    for i in range(6):
        at = now - timedelta(minutes=60 - i * 5)
        rows.append(_msg("user", f"q{i}", at))
        rows.append(_msg("assistant", f"long answer {i}", at, summary=f"sum {i}"))
    h = build_history(rows, now, turns=6, full_answers=4, session_gap=timedelta(hours=6))
    answers = [m.content for m in h if m.role == "assistant"]
    assert answers == [
        "sum 0",
        "sum 1",
        "long answer 2",
        "long answer 3",
        "long answer 4",
        "long answer 5",
    ]
    assert all(m.role == "user" for m in h[::2])


def test_history_starts_fresh_after_a_long_gap() -> None:
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    old = now - timedelta(hours=10)
    rows = [_msg("user", "old q", old), _msg("assistant", "old a", old)]
    assert build_history(rows, now, 6, 4, timedelta(hours=6)) == []


# ---------------- endpoint ----------------
def _week_of_nights(now: datetime) -> list[tuple[datetime, datetime]]:
    """Eight 10-hour nights, 17:00 to 03:00 UTC (19:00/20:00 to 05:00/06:00 Israel).

    The last night starts 17:00 UTC two days before `now`'s UTC date, so it ended at
    03:00 UTC yesterday: always in the past, whatever the time of day (#65). Anchoring it
    one day later made it end at 03:00 UTC *today*, which the server rightly refuses as a
    future end between 00:00 and 03:00 UTC.
    """
    last = now.astimezone(UTC).replace(hour=17, minute=0, second=0, microsecond=0)
    last -= timedelta(days=2)
    starts = [last - timedelta(days=k) for k in range(7, -1, -1)]
    return [(s, s + timedelta(hours=10)) for s in starts]


@pytest.mark.parametrize(
    "now",
    [
        "2026-12-06T00:00:00+00:00",
        "2026-12-06T00:30:00+00:00",
        "2026-12-06T02:59:59+00:00",
        "2026-12-06T03:00:00+00:00",
        "2026-12-06T03:01:00+00:00",
        "2026-12-06T12:00:00+00:00",
        "2026-12-06T23:59:59+00:00",
        "2027-03-26T03:30:00+03:00",  # 00:30 UTC, just after Israel moves its clocks forward
        "2027-10-31T02:30:00+02:00",  # 00:30 UTC, just after Israel moves them back
    ],
)
def test_week_of_nights_all_end_in_the_past(now: str) -> None:
    """#65: the chat tests' synthetic week must never contain a night ending in the future."""
    when = datetime.fromisoformat(now)
    nights = _week_of_nights(when)
    assert len(nights) == 8
    assert all(end <= when for _, end in nights)
    # still recent: the last night ended within the past 2 days
    assert when - nights[-1][1] < timedelta(days=2)


def _log_week(client, world) -> None:
    """Log `_week_of_nights` through the manual-add endpoint, as a parent would."""
    for start, end in _week_of_nights(datetime.now(UTC)):
        r = client.post(
            f"/api/babies/{world.baby_id}/sleep",
            headers=world.mom,
            json={"start_at": start.isoformat(), "end_at": end.isoformat()},
        )
        assert r.status_code == 201, r.text


def test_chat_answer_end_to_end(client, world, chat, db_session_factory) -> None:
    _log_week(client, world)
    fake = chat("Bedtime is around 19:00.\n<summary>Bedtime ~19:00.</summary>")
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        headers=world.mom,
        json={"message": "When does she go to bed?"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"]["kind"] in {"answer", "fallback"}
    sent = fake.calls[0][0]
    assert sent[0].role == "system" and "## Sleep data" in sent[0].content
    assert "NIGHT" in sent[0].content
    assert sent[-1] == Message(role="user", content="When does she go to bed?")
    with db_session_factory() as db:
        assert db.scalar(select(ChatTrace)).prompt_version.startswith("answer_v1@")
        assert db.scalar(select(LLMCall)) is not None
        assert db.scalars(select(SleepDailyStats)).first() is not None
    hist = client.get(f"/api/babies/{world.baby_id}/chat", headers=world.mom).json()
    assert [m["role"] for m in hist] == ["user", "assistant"]
    # the other parent has their own conversation
    assert client.get(f"/api/babies/{world.baby_id}/chat", headers=world.dad).json() == []


def test_summary_is_hidden_and_stored(client, world, chat, db_session_factory) -> None:
    chat("Keep the routine calm.\n<summary>Advised a calm routine.</summary>")
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        headers=world.mom,
        json={"message": "Any tips for bedtime?"},
    )
    ans = r.json()["answer"]
    assert ans["content"] == "Keep the routine calm." and ans["kind"] == "answer"
    with db_session_factory() as db:
        row = db.scalar(select(ChatMessage).where(ChatMessage.role == "assistant"))
        assert row.summary == "Advised a calm routine."


def test_strong_emergency_skips_the_llm(client, world, chat) -> None:
    fake = chat()
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        headers=world.mom,
        json={"message": "She is not breathing"},
    )
    assert r.json()["answer"]["kind"] == "emergency" and "101" in r.json()["answer"]["content"]
    assert fake.calls == []


# The current time is part of the prompt (the "now" slot), so a fake answer's "4:12" counts
# as a real number when the tests run at about 04:10 Israel time (#118). The tests that need
# "4:12" to be made up fix the chatbot's clock at midday instead.
MIDDAY = datetime(2026, 12, 16, 10, tzinfo=UTC)  # 12:00 in Israel


def test_made_up_number_is_retried_then_falls_back(client, world, chat) -> None:
    fake = chat("She wakes at 4:12.\n<summary>Wakes 4:12.</summary>", now=MIDDAY)
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        headers=world.mom,
        json={"message": "When does she wake?"},
    )
    assert len(fake.calls) == 2  # answer + one retry
    assert "04:12" in fake.calls[1][0][-1].content  # retry names the bad number
    assert r.json()["answer"]["kind"] == "fallback"


def test_retry_can_fix_the_answer(client, world, chat) -> None:
    chat(
        "She wakes at 4:12.\n<summary>x</summary>",
        "I don't have her wake time yet.\n<summary>No wake data.</summary>",
        now=MIDDAY,
    )
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        headers=world.mom,
        json={"message": "When does she wake?"},
    )
    assert r.json()["answer"]["kind"] == "answer"


def test_falls_back_to_second_provider(client, world, chat, db_session_factory) -> None:
    chat("Hello.\n<summary>Hi.</summary>", fail_first=True)
    r = client.post(f"/api/babies/{world.baby_id}/chat", headers=world.mom, json={"message": "hi"})
    assert r.json()["answer"]["kind"] == "answer"
    with db_session_factory() as db:
        t = db.scalar(select(ChatTrace))
        assert t.provider == "fake" and "429" in (t.error or "")


def test_consultant_and_strangers_cannot_chat(client, world, chat) -> None:
    chat()
    for who, code in ((world.consultant, 403), (world.stranger, 404)):
        r = client.post(f"/api/babies/{world.baby_id}/chat", headers=who, json={"message": "hi"})
        assert r.status_code == code


def test_daily_limit(client, world, chat, monkeypatch) -> None:
    chat()
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 1)
    url = f"/api/babies/{world.baby_id}/chat"
    assert client.post(url, headers=world.mom, json={"message": "a"}).status_code == 200
    assert client.post(url, headers=world.mom, json={"message": "b"}).status_code == 429


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("Noa", "noa woke, NOA's nap was short", "the baby woke, the baby's nap was short"),
        ("Noa", "Noah next door sleeps", "Noah next door sleeps"),  # another name
        ("Mia Rose", "Mia Rose is up, Rose naps", "the baby is up, the baby naps"),
        ("May", "may I wake her? May is asleep", "may I wake her? the baby is asleep"),
        ("Baby Levi", "is the baby tired? Levi yawns", "is the baby tired? the baby yawns"),
        ("Baby", "is the baby tired?", "is the baby tired?"),
        ("Anne-Marie", "Anne-Marie naps", "the baby naps"),
        ("\u05e0\u05d5\u05e2\u05d4", "\u05dc\u05e0\u05d5\u05e2\u05d4 5", "the baby 5"),
        ("(x", "(x is up", "the baby is up"),  # odd characters are not a pattern
    ],
)
def test_hide_name(name: str, text: str, expected: str) -> None:
    assert hide_name(text, name) == expected


def test_name_and_birth_date_never_reach_the_provider(
    client, world, chat, db_session_factory
) -> None:
    born = datetime(2026, 5, 9, 9, tzinfo=UTC)
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(str(world.baby_id)))
        baby.name, baby.birth_date = "Zohara", born
        db.commit()
    _log_week(client, world)
    # The first answer repeats the name, so it is in the history of the second question.
    fake = chat("Zohara is fine.\n<summary>Zohara is fine.</summary>", now=MIDDAY)
    url = f"/api/babies/{world.baby_id}/chat"
    for q in ("Is Zohara tired?", "when does zohara's nap start?"):
        assert client.post(url, headers=world.mom, json={"message": q}).status_code == 200
    sent = "\n".join(m.content for call in fake.calls for m in call[0])
    assert "zohara" not in sent.lower()
    for leak in ("2026-05-09", "Asia/Jerusalem"):
        assert leak not in sent
    assert "months" in sent and "when does the baby's nap start?" in sent
    # The parent still sees their own words.
    hist = client.get(url, headers=world.mom).json()
    # Not hist[0]: with the fixed clock all messages have the same time, so any order.
    assert "Is Zohara tired?" in [m["content"] for m in hist]


def test_emergency_is_answered_over_the_daily_limit(client, world, chat, monkeypatch) -> None:
    fake = chat()
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 1)
    url = f"/api/babies/{world.baby_id}/chat"
    assert client.post(url, headers=world.mom, json={"message": "a"}).status_code == 200
    calls = len(fake.calls)
    r = client.post(url, headers=world.mom, json={"message": "She is not breathing"})
    assert r.status_code == 200 and r.json()["answer"]["kind"] == "emergency"
    assert len(fake.calls) == calls  # the fixed reply costs nothing
    assert client.post(url, headers=world.mom, json={"message": "b"}).status_code == 429


def test_fever_of_a_young_baby_is_answered_over_the_daily_limit(
    client, world, chat, monkeypatch, db_session_factory
) -> None:
    chat()
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 0)
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(str(world.baby_id)))
        baby.birth_date = datetime.now(UTC) - timedelta(days=60)
        db.commit()
    url = f"/api/babies/{world.baby_id}/chat"
    r = client.post(url, headers=world.mom, json={"message": "she has a fever, what do I do"})
    assert r.status_code == 200 and r.json()["answer"]["kind"] == "emergency"


def test_emergency_replies_do_not_use_up_the_daily_limit(client, world, chat, monkeypatch) -> None:
    chat()
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 1)
    url = f"/api/babies/{world.baby_id}/chat"
    for _ in range(2):
        r = client.post(url, headers=world.mom, json={"message": "She is not breathing"})
        assert r.json()["answer"]["kind"] == "emergency"
    assert client.post(url, headers=world.mom, json={"message": "a"}).status_code == 200
    assert client.post(url, headers=world.mom, json={"message": "b"}).status_code == 429


def test_stats_follow_edits_and_deletes(client, world, db_session_factory) -> None:
    _log_week(client, world)
    rows = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    with db_session_factory() as db:
        before = db.scalars(select(SleepDailyStats)).all()
        assert len(before) >= 7
    for r in rows:
        assert (
            client.delete(
                f"/api/babies/{world.baby_id}/sleep/{r['id']}", headers=world.mom
            ).status_code
            == 204
        )
    with db_session_factory() as db:
        assert db.scalars(select(SleepDailyStats)).all() == []
        assert db.scalar(select(Baby)) is not None
