"""Rules that styles.css once wrote twice now have one block each (#129).

``.sheet``, ``.sheet-body``, ``.sheet-foot`` and ``.member-list li`` each had a second block
further down that added one or two properties. One block per selector is easier to read and
to change: an edit to the first block could otherwise be undone by the second without anyone
noticing. The merged blocks keep every property and why-comment (the layout guards in
``test_small_screen_css.py`` still read them), and the screens look the same (screenshots and
computed styles before and after, in the PR).
"""

import re

import pytest

from tests.helpers import static_text


def _top_level_selectors() -> list[str]:
    """The selector of every top-level block in styles.css (not inside @media), in order."""
    css = re.sub(r"/\*.*?\*/", "", static_text("styles.css"), flags=re.S)
    selectors, depth, start = [], 0, 0
    for m in re.finditer(r"[{}]", css):
        if m.group() == "{":
            if depth == 0:
                selectors.append(css[start : m.start()].strip())
            depth += 1
        else:
            depth -= 1
        start = m.end()
    return selectors


@pytest.mark.parametrize("selector", [".sheet", ".sheet-body", ".sheet-foot", ".member-list li"])
def test_one_block_per_selector(selector: str) -> None:
    assert _top_level_selectors().count(selector) == 1
