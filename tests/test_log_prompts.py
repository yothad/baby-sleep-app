"""The phone side of the questions about the log (#30).

The behaviour runs in node with the real functions from app.js, a fake clock and a fake
server (``tests/js/log_prompts.test.cjs``; skipped where node isn't installed, CI has it).
The API side is in ``test_prompts.py``. The Playwright runs (EN + HE, 360 px) are in the PR.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from baby_sleep.services.prompts import ALREADY_ANSWERED

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "log_prompts.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_log_prompts_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_the_app_knows_the_servers_already_answered_message() -> None:
    """The app tells "the other parent answered first" apart from a real refusal by the
    server's message, so the two must stay equal."""
    app = (STATIC / "app.js").read_text("utf-8")
    m = re.search(r'^const ALREADY_ANSWERED = "([^"]*)";$', app, re.M)
    assert m is not None and m.group(1) == ALREADY_ANSWERED


def test_the_question_sheet_is_in_the_page() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    for el in ("prompt-dialog", "prompt-question", "prompt-add", "prompt-no", "prompt-later"):
        assert f'id="{el}"' in html


def test_both_gap_questions_share_one_add_it_label() -> None:
    """ "Add it" on both the missing-night and the forgot-to-log question, in EN and HE
    (Yotam on PR #179): one key, so the two can't drift apart again."""
    for lang, add in (("en", "Add it"), ("he", "להוסיף")):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        assert strings["prompt.add"] == add, lang
        assert "prompt.night.add" not in strings and "prompt.forgot.add" not in strings, lang


def test_every_question_names_the_baby() -> None:
    """All three questions follow the approved "Was this right?" style (Yotam on PR #179):
    the baby's name, what the app saw, then the question."""
    keys = (
        "prompt.review.nap",
        "prompt.review.night",
        "prompt.night.question",
        "prompt.forgot.question",
    )
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        for key in keys:
            assert "{baby}" in strings[key], (lang, key)
