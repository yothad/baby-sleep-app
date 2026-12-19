"""isolate() in i18n.js (#44), run in node: ``tests/js/bidi_isolate.test.cjs``.

Typed text inside a translated sentence (a baby's name in "המשפחה של {baby}") is wrapped in
the invisible Unicode marks FSI and PDI, so its brackets and full stops stay with it in a
right-to-left sentence. The node test loads the real i18n.js and locale files.

Skipped where node isn't installed (CI has it on the default runner image).
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "bidi_isolate.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_isolate_in_i18n_js() -> None:
    assert NODE is not None
    run_node_test(TEST)
