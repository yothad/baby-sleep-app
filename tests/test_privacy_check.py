"""The daily leak check (services/privacy_check.py) finds what got past the gate, and its
report never holds a name or a text."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from baby_sleep import cli
from baby_sleep.models import Baby, ChatTrace, User
from baby_sleep.services.privacy_check import LeakReport, check_leaks

NOW = datetime(2026, 12, 27, 10, tzinfo=UTC)


def _check(
    factory, world, *typed: str, system: str = "Age: 7 months. Sat 26 Dec 2026"
) -> LeakReport:
    with factory() as db:
        baby = db.get(Baby, uuid.UUID(str(world.baby_id)))
        baby.name = "Noa"
        for user in db.query(User).filter(User.email.in_(["mom@x.com", "dad@x.com"])):
            user.display_name = {"mom@x.com": "Dana Levi", "dad@x.com": "Will יואב"}[user.email]
        for text in typed:
            messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
            db.add(
                ChatTrace(
                    baby_id=baby.id,
                    question="Noa",  # what the parent typed is not what went out
                    kind="answer",
                    answer="Noa",
                    messages=messages if text else [],
                    created_at=NOW,
                )
            )
        db.flush()
        return check_leaks(db, NOW - timedelta(days=1))


@pytest.mark.parametrize(
    ("text", "names", "dates", "maybe"),
    [
        ("BABY_NAME slept badly about 2 weeks ago, PERSON_1 was up", 0, 0, 0),
        ("Will she nap at 19:30 or 5.10? not now", 0, 0, 1),  # "Will" is also a parent
        ("NOA is up", 1, 0, 0),
        ("ask levi", 1, 0, 0),
        ("Nao is up", 0, 0, 1),
        ("קשה ליואב", 1, 0, 0),  # behind a joined letter
        ("יואבב ער", 0, 0, 1),
        ("Yoav is up", 0, 0, 1),  # the app has it in Hebrew
        ("דנה עייפה", 0, 0, 1),  # the app has it in English
        ("she is up again, her nap was short", 0, 0, 0),
        ("born 9/5/2026", 0, 1, 0),
        ("born 9th of May 2026", 0, 1, 0),
        ("Noa, born 2026-05-09", 1, 1, 0),
    ],
)
def test_what_the_check_finds(
    db_session_factory, world, text: str, names: int, dates: int, maybe: int
) -> None:
    r = _check(db_session_factory, world, text)
    assert (r.checked, len(r.names), len(r.dates), len(r.maybe)) == (1, names, dates, maybe)
    printed = "\n".join(r.lines()).lower()
    assert not any(secret in printed for secret in ("noa", "nao", "levi", "2026", "born"))


def test_a_name_in_our_own_prompt_counts_and_fixed_replies_do_not(
    db_session_factory, world
) -> None:
    r = _check(db_session_factory, world, "hi", "", system="Baby: Noa")
    assert (r.checked, len(r.names)) == (1, 1)


@pytest.mark.parametrize(
    ("report", "code"),
    [
        (LeakReport(checked=3), 0),
        (LeakReport(checked=3, maybe=["id-1"]), 0),
        (LeakReport(checked=3, names=["id-1"]), 1),
        (LeakReport(checked=3, dates=["id-1"]), 1),
    ],
)
def test_the_command_fails_only_on_a_leak(monkeypatch, client, report, code) -> None:
    monkeypatch.setattr(cli, "check_leaks", lambda db, since: report)
    result = CliRunner().invoke(cli.app, ["check-chat-privacy"])
    assert result.exit_code == code, result.output


def test_an_error_prints_only_its_type(monkeypatch) -> None:
    def broken() -> None:
        raise RuntimeError("postgresql://user:secret@host")

    monkeypatch.setattr(cli, "get_sessionmaker", broken)
    result = CliRunner().invoke(cli.app, ["check-chat-privacy"])
    assert result.exit_code == 1 and "secret" not in result.output
