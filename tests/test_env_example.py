"""`.env.example` lists every setting the app reads (#131).

New installs copy `.env.example` to `.env` (README), so a setting missing from it is a
setting nobody knows exists. This test compares the two, so they can't drift apart again.
"""

from pathlib import Path

import pytest

from baby_sleep.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parent.parent / ".env.example"


def _env_example_names() -> set[str]:
    """The variable names set in `.env.example` (`NAME=...` lines; comments skipped)."""
    names = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            names.add(line.split("=", 1)[0].strip())
    return names


# Pydantic reads each field from the environment variable of the same name, upper-cased.
SETTING_NAMES = sorted(name.upper() for name in Settings.model_fields)


@pytest.mark.parametrize("name", SETTING_NAMES)
def test_every_setting_is_in_env_example(name):
    assert name in _env_example_names(), f"{name} is read by config.py but not in .env.example"


def test_env_example_has_no_unknown_settings():
    """The other way round: a line for a setting config.py doesn't read is a typo or leftover."""
    unknown = _env_example_names() - set(SETTING_NAMES)
    assert not unknown, f".env.example sets names config.py doesn't read: {sorted(unknown)}"


def test_fallback_reasoning_effort_line_is_next_to_the_other_fallback_lines():
    """#131's missing line sits with the other LLM_FALLBACK_* settings, not at the end."""
    lines = [
        ln.split("=", 1)[0]
        for ln in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")  # notes between settings don't count
    ]
    fallback = [i for i, name in enumerate(lines) if name.startswith("LLM_FALLBACK_")]
    assert "LLM_FALLBACK_REASONING_EFFORT" in lines
    assert fallback == list(range(fallback[0], fallback[0] + len(fallback)))
