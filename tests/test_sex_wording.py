"""Hebrew texts about the baby take the baby's sex (#549): ``tests/js/sex_wording.test.cjs``.

The label "התעורר/ה" broke after the slash with large text. Yotam asked for "התעוררה" or
"התעורר" by the baby's sex (30 Dec), for every Hebrew text about the baby. The sex is a
parent's optional answer (#455); while it isn't answered the slash form stays. The node test
loads the real i18n.js and locale files; the checks below read app.js.
"""

import re
from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test, static_text
from tests.test_translations import _function_span

TEST = Path(__file__).resolve().parent / "js" / "sex_wording.test.cjs"
APP = static_text("app.js")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_sex_wording_in_i18n_js() -> None:
    assert NODE is not None
    run_node_test(TEST)


def _body(name: str) -> str:
    span = _function_span(APP, name)
    return APP[span.start : span.stop]


def test_the_wording_follows_the_baby_on_screen() -> None:
    """fillBabyList runs whenever the current baby changes (open, switch): it sets the sex."""
    assert "setBabySex(state.baby?.sex)" in _body("fillBabyList")
    assert "setBabySex(null)" in _body("openPickBaby")


def test_a_saved_sex_rewords_at_once() -> None:
    """Saving the details puts the sex on /api/me's entry and redraws Today's button."""
    assert "babySexSaved(sheet.baby.id, body.sex)" in _body("onSaveDetails")
    body = _body("babySexSaved")
    assert "b.sex = sex" in body and "renderStatus()" in body


def test_sign_out_forgets_the_wording() -> None:
    line = next(x for x in APP.splitlines() if 'event === "SIGNED_OUT"' in x)
    assert re.search(r"state\.baby = null; setBabySex\(null\)", line)
