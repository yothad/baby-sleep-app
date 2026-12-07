"""Plural forms of counted sentences (#99), run in node: ``tests/js/plural_forms.test.cjs``.

"0.5 more wakings a night" in Hebrew read "0.5 יקיצה" (singular), because the browser's plural
rules for Hebrew file 0.1-0.9 under "one". In Hebrew, as in English, only exactly 1 takes the
singular (Yotam, 6 Dec), so ``tn()`` now treats any count that isn't whole, as shown on screen
(one decimal), as plural. The node test loads the real i18n.js and locale files.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_translations import _function_span

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "plural_forms.test.cjs"
STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
I18N = (STATIC / "i18n.js").read_text("utf-8")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_plural_forms_in_i18n_js() -> None:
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


def test_tn_treats_fractions_as_plural() -> None:
    """tn() picks its form through pluralForm(), which sends non-whole counts to "other"."""
    span = _function_span(I18N, "pluralForm")
    body = I18N[span.start : span.stop]
    assert "Number.isInteger(" in body and '"other"' in body
    tn = re.search(r"^export function tn\(.*?^\}", I18N, re.MULTILINE | re.DOTALL)
    assert tn, "tn() not found in i18n.js"
    assert "pluralForm(count)" in tn.group(0)
