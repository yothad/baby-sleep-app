"""The weekly summary page (#23): its helpers in node, and the wiring around the page.

``tests/js/summary.test.cjs`` runs ``static/summary.js`` in node (skipped where node isn't
installed; CI has it): the table shows the API's numbers, sparse weeks show no average,
"Send by email" goes to current members only, and the mailto: link stays short enough.
The page itself is tested in a real browser in ``tests/e2e/test_weekly_summary.py``.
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
TEST = Path(__file__).resolve().parent / "js" / "summary.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_summary_helpers_in_node() -> None:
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


def test_summary_js_is_in_the_app_shell() -> None:
    """Saved with the other app files, so the page's code is there offline too."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    shell = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert shell
    assert '"/summary.js"' in shell.group(1)


def test_summary_strings_exist_in_both_languages() -> None:
    en = json.loads((STATIC / "locales" / "en.json").read_text("utf-8"))
    he = json.loads((STATIC / "locales" / "he.json").read_text("utf-8"))
    sources = (STATIC / "summary.js").read_text("utf-8") + (STATIC / "app.js").read_text("utf-8")
    sources += (STATIC / "index.html").read_text("utf-8")
    used = set(re.findall(r'"(weekly\.[\w.]+)"', sources))
    assert len(used) > 10, used
    for key in sorted(used):
        assert key in en and key in he, key
        # Placeholders match, so a Hebrew line never prints a raw "{n}".
        assert set(re.findall(r"{\w+}", en[key])) == set(re.findall(r"{\w+}", he[key])), key


def test_page_prints_on_a4() -> None:
    """Print CSS: A4 pages, and only the summary itself is printed (no buttons, no bars)."""
    css = (STATIC / "styles.css").read_text("utf-8")
    block = css[css.index("@media print") :]
    assert "size: A4" in css
    for hidden in ("#view-summary .topbar", ".weekly-actions", ".install-bar", "#toast"):
        assert hidden in block, hidden
