"""isolate() in i18n.js (#44), run in node: ``tests/js/bidi_isolate.test.cjs``.

Typed text inside a translated sentence (a baby's name in "המשפחה של {baby}") is wrapped in
the invisible Unicode marks FSI and PDI, so its brackets and full stops stay with it in a
right-to-left sentence. The node test loads the real i18n.js and locale files.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "bidi_isolate.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_isolate_in_i18n_js() -> None:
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
