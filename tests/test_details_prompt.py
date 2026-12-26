"""The "Tell us about {baby}" pop-up (#455 slice 2): who is asked and when nothing opens.

Run in node with the real functions from app.js (``tests/js/details_prompt.test.cjs``;
skipped where node isn't installed, CI has it); the browser runs are
``tests/e2e/test_details_popup.py``.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test
from tests.helpers import app_function_block as _function

TEST = Path(__file__).resolve().parent / "js" / "details_prompt.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_details_prompt_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_the_pop_up_comes_only_when_there_is_no_question_about_the_log() -> None:
    """checkPrompt hands over to checkDetailsPrompt only on the path with no question to
    ask, after the busy-screen check: never both in one check."""
    body = _function("checkPrompt")
    assert body.count("checkDetailsPrompt()") == 1
    assert body.index("if (mainScreenBusy()) return;") < body.index("checkDetailsPrompt()")
    assert body.index("checkDetailsPrompt()") < body.index("state.promptsShown.add")


def test_not_now_outlasts_log_out_but_not_leaving_the_baby() -> None:
    assert "forgetOldDetailsLater();" in _function("onLogin")
    assert "detailsLater" not in _function("forgetBabyOnPhone").split("store.del(", 1)[1]
    assert "store.del(detailsLaterKey(state.baby.id))" in _function("onMemberAction")
