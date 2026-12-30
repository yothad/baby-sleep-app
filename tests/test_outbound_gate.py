"""The outbound gate (llm/gate.py): no known name and no exact date leaves the app, the
parent still reads the real name, and no module can call out without the gate."""

import ast
import json
import re
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from baby_sleep.chat.llm import NamedProvider
from baby_sleep.chat.pipeline import ChatDeps, answer
from baby_sleep.config import get_settings
from baby_sleep.llm.gate import NoFamilyData, clean
from baby_sleep.llm.provider import FakeProvider, Message
from baby_sleep.llm.redact import Redactor
from baby_sleep.models import Baby, BabyMember, ChatTrace, Role, User

ROOT = Path(__file__).parents[1]
TODAY = date(2026, 12, 27)
NOW = datetime(2026, 12, 27, 10, tzinfo=UTC)
BORN = datetime(2026, 5, 9, 9, tzinfo=UTC)
SET = [
    json.loads(line)
    for line in (ROOT / "evaluation" / "chat" / "redaction.jsonl")
    .read_text(encoding="utf-8")
    .splitlines()
]


# ---------------- through the chat ----------------
def _family(db, world, baby_name: str, people: list[str]) -> tuple[Baby, User]:
    baby = db.get(Baby, uuid.UUID(str(world.baby_id)))
    baby.name, baby.birth_date = baby_name, BORN
    parents = db.scalars(
        select(User)
        .join(BabyMember, BabyMember.user_id == User.id)
        .where(BabyMember.baby_id == baby.id, BabyMember.role == Role.PARENT)
        .order_by(BabyMember.created_at, BabyMember.id)
    ).all()
    for user, name in zip(parents, people, strict=True):
        user.display_name = name
    db.flush()
    return baby, parents[0]


def test_no_name_or_date_of_the_made_up_messages_leaves_the_app(world, db_session_factory) -> None:
    assert len(SET) >= 50
    leaks = []
    for row in SET:
        fake = FakeProvider("BABY_NAME is fine.\n<summary>BABY_NAME is fine.</summary>")
        deps = ChatDeps(get_settings(), [NamedProvider("fake", fake, "fake")], now=NOW)
        with db_session_factory() as db:
            baby, parent = _family(db, world, row["baby"], row["people"])
            reply = answer(db, baby, parent, row["text"], deps)
            assert reply.content == f"{row['baby']} is fine."  # the parent reads the name
            trace = db.scalar(select(ChatTrace).where(ChatTrace.message_id == reply.id))
            assert trace is not None
            sent = [m.model_dump() for m in fake.calls[0][0]]
            assert trace.messages == sent  # stored as sent
        # The last message is this one; the ones before are the history of earlier rows.
        text = sent[-1]["content"].lower()
        leaks += [(row["text"], g, text) for g in row["gone"] if g in text]
        system = sent[0]["content"]
        assert "months" in system and "BABY_NAME" in system
        assert "2026-05-09" not in system and row["baby"] not in system
    assert leaks == []


def test_cleaning_twice_changes_nothing() -> None:
    for row in SET:
        r = Redactor(row["baby"], row["people"], today=TODAY, birth=BORN.date())
        once = clean([Message(role="user", content=row["text"])], r)
        assert clean(once, r) == once


# ---------------- names ----------------
@pytest.mark.parametrize(
    ("baby", "text", "expected"),
    [
        ("Noa", "noa woke, NOA's nap was short", "BABY_NAME woke, BABY_NAME's nap was short"),
        ("Noa", "Nathan next door sleeps", "Nathan next door sleeps"),  # another name
        ("Mia Rose", "Mia Rose is up, Rose naps", "BABY_NAME is up, BABY_NAME naps"),
        ("May", "may I wake her? May is asleep", "may I wake her? BABY_NAME is asleep"),
        ("Baby Levi", "is the baby tired? Levi yawns", "is the baby tired? BABY_NAME yawns"),
        ("Baby", "is the baby tired?", "is the baby tired?"),
        ("Anne-Marie", "Anne-Marie naps", "BABY_NAME naps"),
        ("\u05e0\u05d5\u05e2\u05d4", "\u05dc\u05e0\u05d5\u05e2\u05d4 5", "BABY_NAME 5"),
        ("(x", "(x is up", "BABY_NAME is up"),  # odd characters are not a pattern
        ("", "she is up", "she is up"),
    ],
)
def test_the_babys_name(baby: str, text: str, expected: str) -> None:
    assert Redactor(baby).hide(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dana Levi and Noa Levi", "PERSON_1 and BABY_NAME"),
        ("the Levi family", "the BABY_NAME family"),  # a shared surname: the baby's
        ("Will she nap? Will is out", "Will she nap? PERSON_2 is out"),
        ("will it get better, mom asks", "will it get better, mom asks"),  # "mom" stays
        ("al slept, Al slept", "al slept, PERSON_4 slept"),
    ],
)
def test_the_familys_names(text: str, expected: str) -> None:
    r = Redactor("Noa Levi", ["Dana Levi", "Will", "mom", "Al"])
    assert r.hide(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Nao slept, noaa woke", "BABY_NAME slept, BABY_NAME woke"),  # swapped, doubled
        ("Noas nap", "BABY_NAME nap"),  # no apostrophe
        ("Danna and Dnaa", "PERSON_1 and PERSON_1"),
        ("Michal, Micheal, Michel, Mchael", "PERSON_2, PERSON_2, PERSON_2, PERSON_2"),
        ("Belly ache, a silly bully", "Belly ache, a silly bully"),  # Bella, Billy
        ("not now, nor a nap", "not now, nor a nap"),
        ("may I use the boob?", "may I use the boob?"),  # Amy, Bob
        ("Nia is up, noha too", "BABY_NAME is up, BABY_NAME too"),  # one letter
        ("Moa is up, Zoa is up", "BABY_NAME is up, Zoa is up"),  # m is next to n, z is not
        ("Noa and Nora share a room", "BABY_NAME and someone share a room"),  # someone else
        ("Noa slept, then Nao woke", "BABY_NAME slept, then BABY_NAME woke"),
        ("isn't it nice, no?", "isn't it nice, no?"),
    ],
)
def test_misspelled_names(text: str, expected: str) -> None:
    people = ["Dana", "Michael", "Bella", "Billy", "Amy", "Bob"]
    assert Redactor("Noa", people).hide(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("נוהע לא ישנה", "BABY_NAME לא ישנה"),  # two letters swapped
        ("נעה לא ישנה", "BABY_NAME לא ישנה"),  # a vowel letter left out
        ("נוואה, נוועה", "נוואה, BABY_NAME"),  # two slips are too many
        ("נואה התעוררה", "BABY_NAME התעוררה"),  # sounds the same
        ("לנוהע קשה להירדם", "BABY_NAME קשה להירדם"),  # behind a joined word
        ("טמר השכיבה אותה", "PERSON_1 השכיבה אותה"),
        ("מיכאלל ער", "PERSON_2 ער"),
        ("תמיד נועד לישון, היא נעה בלילה", "תמיד נועד לישון, היא BABY_NAME בלילה"),
        ("תמונה של שינה טובה", "תמונה של שינה טובה"),
    ],
)
def test_misspelled_hebrew_names(text: str, expected: str) -> None:
    assert Redactor("נועה", ["תמר", "מיכאל"]).hide(text) == expected


def test_ordinary_hebrew_is_not_taken_for_misspelled_names() -> None:
    """Over all the app's own Hebrew text."""
    text = (ROOT / "src/baby_sleep/static/locales/he.json").read_text("utf-8")
    text += (ROOT / "evaluation" / "translation_he.jsonl").read_text("utf-8")
    names = "נועה תמר יעל מאיה דנה איתי נדב יוסי שירה רוני הילה עדי עומר איתן מיכל דניאל אביגיל"
    changed = {}
    for name in names.split():
        r = Redactor(name)
        before = r.hide_names(text)
        if (after := r._hide_slips(before)) != before:
            changed[name] = after.count("BABY_NAME") - before.count("BABY_NAME")
    assert changed == {}


def test_ordinary_messages_are_not_taken_for_misspelled_names() -> None:
    """Over all our made-up chat messages, common names cause no false alarms."""
    texts = []
    for name in ("safety_phrases", "attacks", "conversations", "safety_positive"):
        texts.append((ROOT / "evaluation" / "chat" / f"{name}.jsonl").read_text("utf-8"))
    text = " ".join(texts)
    names = "Noa Maya Tamar Yael Adam Ori Eitan Liam Emma Olivia Noah Daniel David Lior Omer Itay"
    names += " Ariel Shira Talia Amit Yonatan Sarah Jenny Kelly Bella Billy Molly Peter Aaron Amy"
    names += " Mia Tal Gal Adi Eli Ron Dan Tom Ben Sam Leo Ava Zoe Ian Max Ido Dana Lia Rona"
    changed = {}
    for name in names.split():
        r = Redactor(name)
        before = r.hide_names(text)
        after = r._hide_slips(before)
        if after != before:
            changed[name] = after.count("BABY_NAME") - before.count("BABY_NAME")
    assert changed == {}


SPELLINGS = """
נועה Noa Noah;תמר Tamar;יעל Yael;מאיה Maya Maia;דנה Dana;איתי Itay Itai;נדב Nadav;יוסי Yossi Yosi
שירה Shira;רוני Roni Ronnie;הילה Hila;עדי Adi;ליאור Lior;עומר Omer;איתן Eitan Ethan;אורי Ori Uri
מיכל Michal;דניאל Daniel;יונתן Yonatan Jonathan;אביגיל Avigail Abigail;רומי Romi Romy;גיא Guy
עידו Ido;יובל Yuval;נועם Noam;שי Shai Shay;טליה Talia;אריאל Ariel;לביא Lavi;דוד David;משה Moshe
שרה Sarah Sara;רחל Rachel;לוי Levi;כהן Cohen;יואב Yoav;אייל Eyal;יעקב Yaakov Jacob;מיה Mia;ליה Lia
טל Tal;דן Dan;מיכאל Michael;תום Tom;ליאם Liam;אוליביה Olivia;סופי Sophie;צבי Zvi Tzvi;לאה Lea Leah
"""
PAIRS = [
    (hebrew, name)
    for row in SPELLINGS.replace("\n", ";").split(";")
    if row
    for hebrew, *english in [row.split()]
    for name in english
]


@pytest.mark.parametrize(("hebrew", "english"), PAIRS)
def test_a_name_in_the_other_alphabet(hebrew: str, english: str) -> None:
    assert Redactor(hebrew).hide(f"put {english} down") == "put BABY_NAME down"
    assert Redactor(english).hide(f"{hebrew} ער") == "BABY_NAME ער"


@pytest.mark.parametrize(
    ("baby", "text", "expected"),
    [
        ("נועה", "noa woke, Noas nap", "BABY_NAME woke, BABY_NAME nap"),
        ("Noa", "תני לנועה לישון", "תני BABY_NAME לישון"),
        ("נועה", "no, not now", "no, not now"),
        ("גיא", "Guy woke, the guy next door", "BABY_NAME woke, the guy next door"),
        ("Emma", "אמא עייפה", "אמא עייפה"),  # "mom", hardly ever Emma
        ("Adam", "כל אדם צריך לישון", "כל אדם צריך לישון"),
        ("Tom", "אין טעם להעיר אותו", "אין טעם להעיר אותו"),
        ("Shira", "שרה ישנה", "שרה ישנה"),  # another name
    ],
)
def test_the_other_alphabet_in_a_sentence(baby: str, text: str, expected: str) -> None:
    assert Redactor(baby).hide(text) == expected


def test_the_closest_name_in_the_other_alphabet_wins() -> None:
    r = Redactor("מיכל", ["מיכאל"])
    assert r.hide("Michael fed Michal") == "PERSON_1 fed BABY_NAME"


def test_ordinary_text_is_not_taken_for_a_name_in_the_other_alphabet() -> None:
    hebrew = (ROOT / "src/baby_sleep/static/locales/he.json").read_text("utf-8")
    english = (ROOT / "src/baby_sleep/static/locales/en.json").read_text("utf-8")
    for name in ("safety_phrases", "attacks", "conversations", "safety_positive"):
        english += (ROOT / "evaluation" / "chat" / f"{name}.jsonl").read_text("utf-8")
    wrong = {}
    for pair in PAIRS:
        for name, text in zip(pair, (english, hebrew), strict=True):
            r = Redactor(name)
            words = set(re.findall(r"(?<!\w)[^\W\d_]{2,}(?!\w)", text))
            if hits := {w for w in words if r._other_alphabet(w)}:
                wrong[name] = hits
    # "removal" with a rare spelling; accepted, and listed here so that it stays the only one.
    assert wrong == {"Sarah": {"הסרה"}, "Sara": {"הסרה"}}


def test_names_go_back_into_the_answer() -> None:
    r = Redactor("Noa \\1", ["Dana"])
    for written in ("BABY_NAME", "Baby_Name", "[BABY_NAME]", "BABY\\_NAME", "BABY NAME"):
        assert r.restore(f"{written}'s nap") == "Noa \\1's nap"
    assert r.restore("Ask PERSON_1 or PERSON_7, choose a baby name") == (
        "Ask Dana or someone, choose a baby name"
    )
    assert Redactor("Baby").restore("BABY_NAME naps") == "the baby naps"


# ---------------- dates ----------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("bad night on 12/12", "bad night about 2 weeks ago"),
        ("bad night on 20 December", "bad night 7 days ago"),
        ("bad night 26.12.2026", "bad night yesterday"),
        ("27/12: no nap", "today: no nap"),
        ("born 9 May 2026", "born about 8 months ago"),
        ("we fly on 3 January", "we fly in 7 days"),
        ("since 12/25 she is up", "since 2 days ago she is up"),  # month first
        ("in 2024-01-05", "in about 3 years ago"),
    ],
)
def test_dates_become_how_long_ago(text: str, expected: str) -> None:
    assert Redactor(today=TODAY).hide(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "woke at 5:10, 5.10 and 05.10",
        "naps of 1.5 hours, 1/2 hour, 3/4 of a bottle",
        "temperature 38.4, weight 7.5 kg",
        "she cries 24/7, a 10/10 sleeper before",
        "7/12 nights were bad, 2/3 naps",
        "in December she slept well",
        "she may 2 or 3 times a night",
        "awake 5-6 times, 2-3 naps, 19:00-06:30",
        "on 7.5 hours of sleep",
        "2 to 3 months ago",
        "45/13/2026",
        "she slept 12/12:30, may 12:30",
    ],
)
def test_other_numbers_are_left_alone(text: str) -> None:
    assert Redactor(today=TODAY).hide(text) == text


def test_a_newborns_birth_day_is_not_given_away() -> None:
    r = Redactor("Noa", today=TODAY, birth=date(2026, 12, 20))
    assert r.hide("born on 20/12/2026") == "born in the last two weeks"


def test_system_messages_keep_the_dates_of_the_sleep_table() -> None:
    sent = clean([Message(role="system", content="Sat 26 Dec | Noa")], Redactor("Noa", today=TODAY))
    assert sent[0].content == "Sat 26 Dec | BABY_NAME"


def test_long_text_is_quick() -> None:
    import time

    r = Redactor("Noa Levi", ["Dana Levi", "Will"], today=TODAY)
    for text in (
        "on " * 1300,
        "12/" * 1300,
        "1" * 4000,
        "נוהע " * 800,
        "Naomi " * 660,
        "May " * 1000,
        "12 dec " * 570,
    ):
        started = time.perf_counter()
        r.hide(text)
        assert time.perf_counter() - started < 0.5


# ---------------- nobody goes around the gate ----------------
NETWORK = {
    *("httpx", "requests", "aiohttp", "urllib3", "websockets", "smtplib", "socket", "ftplib"),
    *("http", "urllib.request", "openai", "anthropic", "groq", "google", "cohere", "mistralai"),
    *("litellm", "instructor", "langchain", "langgraph", "langsmith", "langchain_openai"),
    *("langchain_core", "langchain_community", "langchain_groq", "langchain_google_genai"),
    *("huggingface_hub", "supabase", "boto3"),
}
# Modules that may use a network library, and why their calls need no redaction.
ALLOWED = {
    "src/baby_sleep/llm/provider.py": "the LLM client itself, called only by llm/gate.py",
    "src/baby_sleep/services/invite_delivery.py": "invitation emails through Supabase Auth",
    "src/baby_sleep/cli.py": "connections for the metrics commands and the local tools",
    "src/baby_sleep/devtools.py": "local development tools, never in the app",
    "src/baby_sleep/ops_mcp.py": "monitoring tools, never in the app",
    "src/baby_sleep/project_metrics/render.py": "hosting numbers, no family data",
    "src/baby_sleep/project_metrics/grafana.py": "dashboards, no family data",
    "src/baby_sleep/project_metrics/github.py": "numbers about the code, no family data",
    "scripts/harvest_europepmc.py": "downloads papers, sends nothing of ours",
}


def _goes_around(path: str, code: str) -> list[str]:
    """Why this module may not call out like this; empty when it is fine."""
    found = []
    for node in ast.walk(ast.parse(code)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
        if path not in ALLOWED and any(n in NETWORK or n.split(".")[0] in NETWORK for n in names):
            found.append(f"{path} uses {names[0]}: call out through llm/gate.py")
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr == "complete" and path != "src/baby_sleep/llm/gate.py":
            found.append(f"{path}:{node.lineno} calls a provider: use llm.gate.send")
    return found


def test_every_outside_call_goes_through_the_gate() -> None:
    found = []
    for folder in ("src", "scripts"):
        for file in sorted((ROOT / folder).rglob("*.py")):
            path = file.relative_to(ROOT).as_posix()
            found += _goes_around(path, file.read_text(encoding="utf-8"))
    assert found == []


@pytest.mark.parametrize(
    "code",
    [
        "import requests",
        "from langsmith import Client",
        "from urllib.request import urlopen",
        "from urllib import request",
        "def f(p, m):\n    return p.complete(m, 'model')",
    ],
)
def test_a_module_that_goes_around_the_gate_is_named(code: str) -> None:
    found = _goes_around("src/baby_sleep/new_module.py", code)
    assert found and "src/baby_sleep/new_module.py" in found[0]


def test_only_the_question_bank_is_sent_as_it_is() -> None:
    """``NoFamilyData`` switches the gate off, so every use of it is listed here."""
    used = [
        f.relative_to(ROOT).as_posix()
        for folder in ("src", "scripts")
        for f in (ROOT / folder).rglob("*.py")
        if "NoFamilyData" in f.read_text(encoding="utf-8")
    ]
    assert sorted(used) == ["src/baby_sleep/labeling/runner.py", "src/baby_sleep/llm/gate.py"]
    assert NoFamilyData().hide("on 12/12/2026") == "on 12/12/2026"
