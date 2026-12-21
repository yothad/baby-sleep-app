"""The invite card on Today only speaks for the baby on screen (#257).

A late ``GET /members`` answer (or error) for the baby shown before a switch, or from an
older call for the same baby, used to draw, hide or un-pend the card of the baby now
selected. ``refreshInviteCard`` now drops it, like the screen's other answers
(``startRequest``, #88/#89). Run in node with the real functions from app.js
(``tests/js/invite_card_stale.test.cjs``; skipped where node isn't installed, CI has it); the
browser runs are ``tests/e2e/test_invite_card_switch.py``.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test
from tests.helpers import app_function_block as _function

TEST = Path(__file__).resolve().parent / "js" / "invite_card_stale.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_late_members_answers_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_open_main_hands_the_card_over_before_awaiting_the_status() -> None:
    """The previous baby's card goes out of sight as soon as Today opens on the new baby,
    not after the new baby's status has loaded (#257)."""
    body = _function("openMain")
    assert body.index("refreshInviteCard();") < body.index("await refreshStatus();")
