"""The trends screen (#33): figures in node, and the pieces the screen relies on.

``tests/js/trends.test.cjs`` runs ``static/trends.js`` in node (skipped where node isn't
installed; CI has it): the charts show the API's numbers, the mean / median line, the
sparse-data rule and the typical-range band. The screen itself is tested in a real
browser in ``tests/e2e/test_trends.py``; the checks below pin the wiring around it.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "trends.test.cjs"
PLOTLY = "/vendor/plotly-basic-4.3.1.min.js"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_trends_figures_in_node() -> None:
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


def test_plotly_is_vendored_with_its_licence() -> None:
    """The chart library is served from our own server (no CDN), with its MIT licence."""
    lib = STATIC / PLOTLY.lstrip("/")
    assert lib.is_file()
    assert "plotly.js (basic - minified) v4.3.1" in lib.read_text("utf-8")[:300]
    assert "MIT" in (STATIC / "vendor" / "plotly-LICENSE").read_text("utf-8")


def test_plotly_loads_only_on_the_trends_screen() -> None:
    """Not in index.html (it would slow every start): app.js adds it when the screen opens."""
    html = (STATIC / "index.html").read_text("utf-8")
    assert "plotly" not in html.lower()
    js = (STATIC / "app.js").read_text("utf-8")
    assert f'const PLOTLY_SRC = "{PLOTLY}";' in js


def test_service_worker_keeps_plotly_in_its_own_cache() -> None:
    """Saved on first use in a cache a new app version keeps, and not in the app shell
    (downloaded again on every version); trends.js is in the shell, so the screen works
    offline once the library has been saved."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    shell = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert shell
    assert '"/trends.js"' in shell.group(1)
    assert "plotly" not in shell.group(1)
    assert f'const VENDOR_FILE = "{PLOTLY}";' in sw
    assert "k !== CACHE && k !== VENDOR_CACHE" in sw


def test_trends_strings_exist_in_both_languages() -> None:
    en = json.loads((STATIC / "locales" / "en.json").read_text("utf-8"))
    he = json.loads((STATIC / "locales" / "he.json").read_text("utf-8"))
    used = set(re.findall(r'"(trends\.[\w.]+)"', (STATIC / "trends.js").read_text("utf-8")))
    used |= {f"trends.evidence.{e}" for e in ("guideline", "convention")}
    for key in used:
        assert key in en and key in he, key
    # Never presented as a target (#33).
    assert "not a target" in en["trends.band"]


# ---------- the "Quiet night" Trends (#315) ----------


@pytest.mark.parametrize("lang", ["en", "he"])
def test_headline_has_its_words(lang: str) -> None:
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for key in ("trends.headlineSame", "trends.headlineRest"):
        assert strings.get(key), f"{lang}: {key} is missing"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_switch_never_redraws_another_babys_card() -> None:
    """``tests/js/trends_center_switch.test.cjs``: the one median / mean switch redraws the
    card only from the answers of the baby on screen (review of #342: a consultant moving from
    family A to family B, B slow or failing, never sees A's numbers), and is shown for the
    card's averages even when the charts failed."""
    assert NODE is not None
    test = Path(__file__).resolve().parent / "js" / "trends_center_switch.test.cjs"
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(test)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_headline_is_wired_to_the_compare_api() -> None:
    """One new id (#trends-headline); its words come from GET /stats/compare through the
    card's own phrases (changeText), so the two never disagree; the card has no switch of
    its own (one median / mean switch on the screen)."""
    html = (STATIC / "index.html").read_text("utf-8")
    assert html.count('id="trends-headline"') == 1
    js = (STATIC / "app.js").read_text("utf-8")
    start = js.index("async function showHeadline(")
    assert "phrase: changeText" in js[start : js.index("\n}\n", start)]
    # One GET /stats/compare for the card and the headline (QA on #342): the card's request.
    start = js.index("async function renderDashboard(")
    body = js[start : js.index("\n}\n", start)]
    assert body.count('babyPath("/stats/compare")') == 1
    assert "showHeadline(weekRequest)" in body
    assert js.count('babyPath("/stats/compare")') == 1
    start = js.index("function dashboardHtml(")
    assert "dash-toggle" not in js[start : js.index("\n}\n", start)]


def test_service_worker_cache_bumped_for_trends() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 80  # v79 is #314 (sheets); this PR is v80 (#315)
