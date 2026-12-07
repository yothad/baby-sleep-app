"""Input that isn't valid is refused at the API boundary with a clear 4xx, never a 500 (#13, #106).

* an unknown baby timezone is refused (422) when the baby is created, by the API and the CLI;
* naive ``since`` / ``until`` on the sleep log are refused (422) with the body models' message;
* a whitespace-only chat question is refused (422) before anything is saved or asked.
"""

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from baby_sleep import cli, timezones
from baby_sleep.models import Baby, BabyMember, ChatMessage, Role, User
from baby_sleep.schemas import BabyCreate
from tests.test_chat_requests import REPLY, _ask, _count

NAIVE_MSG = "datetime must include a timezone offset"


# ---- 1. baby timezone ------------------------------------------------------------------


@pytest.fixture
def no_legacy_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """Act like a server without the old zone files (Ubuntu 24.04 / Debian 13 without
    tzdata-legacy), whatever this machine has, so the alias path is always tested."""
    names = timezones._installed_names() - set(timezones.LEGACY_ALIASES)
    monkeypatch.setattr(timezones, "_installed_names", lambda: names)


@pytest.mark.parametrize(
    "tz",
    [
        "Mars/Olympus",
        "",
        "asia/jerusalem",
        "ASIA/CALCUTTA",
        "../etc/passwd",
        "/usr/share/zoneinfo/Asia/Jerusalem",
        "localtime",
        "Factory",
        "posixrules",
    ],
)
def test_unknown_timezone_rejected(client, world, tz: str) -> None:  # type: ignore[no-untyped-def]
    r = client.post("/api/babies", json={"name": "Zed", "timezone": tz}, headers=world.mom)
    assert r.status_code == 422, r.text
    assert "Unknown timezone" in r.text


LEGACY_CASES = [
    ("Asia/Calcutta", "Asia/Kolkata"),
    ("America/Buenos_Aires", "America/Argentina/Buenos_Aires"),
    ("Europe/Kiev", "Europe/Kyiv"),
    ("Asia/Saigon", "Asia/Ho_Chi_Minh"),
    ("Asia/Katmandu", "Asia/Kathmandu"),
    ("Asia/Rangoon", "Asia/Yangon"),
    ("Atlantic/Faeroe", "Atlantic/Faroe"),
    ("US/Eastern", "America/New_York"),
    ("Israel", "Asia/Jerusalem"),
    ("Asia/Tel_Aviv", "Asia/Jerusalem"),
]


@pytest.mark.parametrize(("old", "current"), LEGACY_CASES)
def test_legacy_name_is_stored_as_current_name(
    client: Any, world: Any, no_legacy_files: None, old: str, current: str
) -> None:
    """Old names that phones still send through Intl are accepted and stored as the current
    name, so the baby works on a server without the old zone files."""
    r = client.post("/api/babies", json={"name": "Zed", "timezone": old}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["timezone"] == current
    baby_id = r.json()["id"]
    sleep = {"start_at": "2026-11-01T20:00:00Z", "end_at": "2026-11-02T05:00:00Z"}
    r = client.post(f"/api/babies/{baby_id}/sleep", json=sleep, headers=world.mom)
    assert r.status_code == 201, r.text


def test_current_name_is_kept_as_given() -> None:
    assert timezones.canonical_timezone("Asia/Kolkata") == "Asia/Kolkata"
    assert timezones.canonical_timezone("Etc/UTC") == "Etc/UTC"


def test_legacy_name_is_canonical_even_when_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a server that has the old files (tzdata-legacy), an old name is still stored as
    its current name, so the stored value doesn't depend on the server."""
    names = timezones._installed_names() | set(timezones.LEGACY_ALIASES)
    monkeypatch.setattr(timezones, "_installed_names", lambda: names)
    assert timezones.canonical_timezone("Asia/Calcutta") == "Asia/Kolkata"
    assert timezones.canonical_timezone("UTC") == "Etc/UTC"  # "UTC -> Etc/UTC" in backward
    assert timezones.canonical_timezone("GMT") == "Etc/GMT"


def test_legacy_alias_map_points_at_current_names() -> None:
    """Every alias target is a current name (not another alias) that this server loads."""
    aliases = timezones.LEGACY_ALIASES
    assert len(aliases) > 100
    for old, current in aliases.items():
        assert current not in aliases, old
        assert timezones.canonical_timezone(current) == current, old


@pytest.mark.parametrize("tz", ["Asia/Jerusalem", "Europe/London", "UTC", "America/New_York"])
def test_known_timezone_accepted(client, world, tz: str) -> None:  # type: ignore[no-untyped-def]
    r = client.post("/api/babies", json={"name": "Zed", "timezone": tz}, headers=world.mom)
    assert r.status_code == 201, r.text
    baby_id = r.json()["id"]
    sleep = {"start_at": "2026-11-01T20:00:00Z", "end_at": "2026-11-02T05:00:00Z"}
    r = client.post(f"/api/babies/{baby_id}/sleep", json=sleep, headers=world.mom)
    assert r.status_code == 201, r.text


def test_default_timezone_is_valid() -> None:
    assert BabyCreate(name="Zed").timezone == "Asia/Jerusalem"
    with pytest.raises(ValidationError, match="Unknown timezone"):
        BabyCreate(name="Zed", timezone="Mars/Olympus")


def test_cli_create_baby_rejects_unknown_timezone(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "get_sessionmaker", lambda: db_session_factory)
    runner = CliRunner()
    r = runner.invoke(cli.app, ["create-baby", "Zed", "--timezone", "Mars/Olympus"])
    assert r.exit_code != 0
    assert "Unknown timezone" in r.output
    r = runner.invoke(cli.app, ["create-baby", "Zed", "--timezone", "localtime"])
    assert r.exit_code != 0
    r = runner.invoke(cli.app, ["create-baby", "Ada", "--timezone", "Europe/Paris"])
    assert r.exit_code == 0, r.output
    with db_session_factory() as db:
        assert db.scalars(select(Baby.name)).all() == ["Ada"]


def test_cli_create_baby_stores_current_name_for_legacy_one(
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    no_legacy_files: None,
) -> None:
    monkeypatch.setattr(cli, "get_sessionmaker", lambda: db_session_factory)
    r = CliRunner().invoke(cli.app, ["create-baby", "Ravi", "--timezone", "Asia/Calcutta"])
    assert r.exit_code == 0, r.output
    with db_session_factory() as db:
        assert db.scalars(select(Baby.timezone)).one() == "Asia/Kolkata"


def test_baby_already_stored_with_bad_timezone_still_listed(
    client: Any, world: Any, db_session_factory: sessionmaker[Session]
) -> None:
    """Existing data isn't backfilled: a baby saved before this fix with a bad timezone
    must not break the list of babies (its sleep screens still fail as before)."""
    with db_session_factory() as db:
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        baby = Baby(name="Old", timezone="Mars/Olympus")
        db.add(baby)
        db.flush()
        db.add(BabyMember(baby_id=baby.id, user_id=mom.id, role=Role.PARENT))
        db.commit()
    r = client.get("/api/me", headers=world.mom)
    assert r.status_code == 200, r.text
    assert "Mars/Olympus" in [b["timezone"] for b in r.json()["babies"]]


# ---- 2. naive datetimes in query parameters --------------------------------------------


@pytest.mark.parametrize("param", ["since", "until"])
def test_naive_since_until_is_422(client, world, param: str) -> None:  # type: ignore[no-untyped-def]
    url = f"/api/babies/{world.baby_id}/sleep?{param}=2026-11-01T00:00:00"
    r = client.get(url, headers=world.mom)
    assert r.status_code == 422, r.text
    assert NAIVE_MSG in r.text


def test_aware_since_until_still_filter(client, world) -> None:  # type: ignore[no-untyped-def]
    base = f"/api/babies/{world.baby_id}/sleep"
    for start, end in [
        ("2026-11-01T20:00:00Z", "2026-11-02T05:00:00Z"),
        ("2026-11-05T20:00:00Z", "2026-11-06T05:00:00Z"),
    ]:
        r = client.post(base, json={"start_at": start, "end_at": end}, headers=world.mom)
        assert r.status_code == 201, r.text
    r = client.get(
        base,
        params={"since": "2026-11-04T00:00:00+02:00", "until": "2026-11-07T00:00:00Z"},
        headers=world.mom,
    )
    assert r.status_code == 200, r.text
    assert [s["start_at"][:10] for s in r.json()] == ["2026-11-05"]


# ---- #106: whitespace-only chat question ------------------------------------------------


# "\x1f" / "\x1c": control separators that str.strip() removes but Pydantic's
# strip_whitespace keeps (round 3); "", the empty question, as before.
@pytest.mark.parametrize("text", ["   \n\t ", " ", "\x1f", " \x1c\x1d\x1e\x1f\n", ""])
def test_whitespace_only_question_is_refused(
    client, world, chat, db_session_factory, text: str
) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    r = _ask(client, world, text)
    assert r.status_code == 422, (r.status_code, r.json())
    assert len(fake.calls) == 0 and _count(db_session_factory, ChatMessage) == 0


def test_question_is_stripped_before_saving(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    chat(REPLY)
    r = _ask(client, world, "  How did she sleep?\n")
    assert r.status_code == 200, r.text
    assert r.json()["question"]["content"] == "How did she sleep?"


# ---- #119: a question made only of invisible characters ----------------------------------


# Each is invisible on screen: zero-width space (U+200B), word joiner (U+2060), byte-order
# mark (U+FEFF), soft hyphen (U+00AD), RTL/LTR marks (U+200F/U+200E), a bidi isolate
# (U+2066..U+2069), a zero-width joiner (U+200D), a NUL and a bell (control characters),
# and mixes of these with whitespace (incl. a no-break space, U+00A0, and U+3000).
@pytest.mark.parametrize(
    "text",
    [
        "\N{ZERO WIDTH SPACE}",
        "\N{WORD JOINER}",
        "\N{ZERO WIDTH NO-BREAK SPACE}",
        "\N{SOFT HYPHEN}",
        "\N{RIGHT-TO-LEFT MARK}\N{LEFT-TO-RIGHT MARK}",
        "\N{LEFT-TO-RIGHT ISOLATE}\N{POP DIRECTIONAL ISOLATE}",
        "\N{ZERO WIDTH JOINER}",
        "\x00",
        "\x07",
        " \N{ZERO WIDTH SPACE}\n",
        "\N{NO-BREAK SPACE}\N{ZERO WIDTH SPACE}\N{IDEOGRAPHIC SPACE}\N{ZERO WIDTH NO-BREAK SPACE}",
    ],
)
def test_invisible_only_question_is_refused(
    client, world, chat, db_session_factory, text: str
) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    r = _ask(client, world, text)
    assert r.status_code == 422, (r.status_code, r.json())
    assert len(fake.calls) == 0 and _count(db_session_factory, ChatMessage) == 0


# Real questions that contain invisible characters still go through, unchanged: Hebrew,
# Hebrew with an RTL mark inside, a ZWJ emoji sequence (family: man, woman, girl), a lone
# emoji, an emoji with a variation selector, and English with a soft hyphen inside a word.
@pytest.mark.parametrize(
    "text",
    [
        "למה היא מתעוררת?",
        "שנת ליל\N{RIGHT-TO-LEFT MARK} 7pm?",
        "\U0001f468\N{ZERO WIDTH JOINER}\U0001f469\N{ZERO WIDTH JOINER}\U0001f467",
        "\U0001f634",
        "\N{HEAVY BLACK HEART}\N{VARIATION SELECTOR-16}",
        "bed\N{SOFT HYPHEN}time?",
    ],
)
def test_visible_question_with_invisible_characters_is_kept(client, world, chat, text: str) -> None:  # type: ignore[no-untyped-def]
    chat(REPLY)
    r = _ask(client, world, text)
    assert r.status_code == 200, r.text
    assert r.json()["question"]["content"] == text
