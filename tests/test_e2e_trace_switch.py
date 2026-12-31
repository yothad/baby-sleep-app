"""The browser tests' trace switch (#559): when ``tests/e2e/harness.py`` records a Playwright
trace of every page. Not a browser test: ``trace_on`` only reads the environment it is given.

Recording a trace made the whole e2e run about a quarter slower, so it is on in CI (where a
failure can't be run again by hand) and off elsewhere, and ``E2E_TRACE`` decides when set.
"""

import pytest

from tests.e2e.harness import trace_on


def test_off_outside_github_actions() -> None:
    assert trace_on({}) is False
    assert trace_on({"GITHUB_ACTIONS": "false"}) is False
    assert trace_on({"E2E_TRACE": ""}) is False  # set but empty counts as unset


def test_on_under_github_actions_when_unset() -> None:
    assert trace_on({"GITHUB_ACTIONS": "true"}) is True
    assert trace_on({"GITHUB_ACTIONS": "true", "E2E_TRACE": " "}) is True


def test_e2e_trace_wins_either_way() -> None:
    assert trace_on({"E2E_TRACE": "1"}) is True
    assert trace_on({"E2E_TRACE": "1", "GITHUB_ACTIONS": "false"}) is True
    assert trace_on({"E2E_TRACE": "0", "GITHUB_ACTIONS": "true"}) is False


@pytest.mark.parametrize("value", ["yes", "true", "2", "on"])
def test_any_other_value_is_refused(value: str) -> None:
    """A typo fails the run at once instead of quietly recording (or not)."""
    with pytest.raises(ValueError, match="E2E_TRACE"):
        trace_on({"E2E_TRACE": value})
