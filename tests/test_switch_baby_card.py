"""Switching baby on the main screen: the card, the "…earlier" link and the big button.

#95: after switching baby, the last-night card and the "Woke up / Fell asleep earlier…" link
kept the previous baby's numbers while the new baby's status loaded, and for good if that
request failed. ``selectBaby`` now hides and empties both; ``renderStatus`` shows the link
again for the new baby, and the card is drawn for the new baby whether or not its status
loads.

#108: hiding the card took its space away too, so the centred big button dropped while the
new baby's status loaded and came back up when its card was drawn. The emptied card now
keeps its height while it loads (``holdCardSpace``), and so does the invite card while the
baby's members load. The browser test is ``tests/e2e/test_switch_baby_layout.py``.

#96 item 1: if the new baby's status failed, the big button stayed disabled on "Loading…".
It now says "Try again" (a tap reloads the status, never logs a sleep), with one automatic
retry after 5 s. Item 2: "Show older" waits for a running reload with a loop that can't spin
on a finished promise.

The behaviour is checked in node with the real functions from app.js and a fake server
(``tests/js/switch_baby_card.test.cjs``; skipped where node isn't installed, CI has it). The
browser runs (slow and failing status, EN + HE at 360 and 320 px) are listed in the PR; the
code-shape tests below pin the pieces they rely on.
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
TEST = Path(__file__).resolve().parent / "js" / "switch_baby_card.test.cjs"


def _function(name: str) -> str:
    """The source of one top-level function in app.js (up to its closing brace)."""
    js = (STATIC / "app.js").read_text("utf-8")
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", js, flags=re.S)
    assert m, name
    return m.group(0)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_switching_baby_in_node() -> None:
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


def test_switch_hides_the_previous_babys_card_and_link() -> None:
    """#95: never one baby's numbers under another baby's name."""
    select = _function("selectBaby")
    assert 'holdCardSpace($("dash-main"));' in select
    hold = _function("holdCardSpace")
    assert 'card.innerHTML = "";' in hold
    assert 'card.classList.add("pending");' in hold
    assert "hideEarlierLink();" in select
    assert "stopStatusRetry();" in select
    hide = _function("hideEarlierLink")
    assert 'classList.add("pending")' in hide
    assert 'link.textContent = "";' in hide
    # Shown again only by renderStatus, i.e. with the selected baby's own status.
    assert '$("earlier-btn").classList.remove("pending");' in _function("renderStatus")


def test_earlier_link_keeps_its_space_while_hidden() -> None:
    """Hidden with visibility, so the buttons below don't jump; hidden from the first load."""
    css = (STATIC / "styles.css").read_text("utf-8")
    assert ".earlier-link.pending { visibility: hidden; }" in css
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'class="link earlier-link pending" id="earlier-btn"' in html


def test_card_keeps_its_space_while_it_loads() -> None:
    """#108: the emptied card is invisible but keeps its height until it is drawn (or its
    load fails), so the big button above moves at most once on a switch."""
    css = (STATIC / "styles.css").read_text("utf-8")
    assert ".dash.pending, .nudge.pending { visibility: hidden; }" in css
    hold = _function("holdCardSpace")
    # Only a card on screen holds space: a hidden one (no numbers) holds none.
    assert "if (!card.hidden) card.style.minHeight = `${card.offsetHeight}px`;" in hold
    release = _function("releaseCardSpace")
    assert 'card.classList.remove("pending");' in release
    assert 'card.style.minHeight = "";' in release
    # Every way the card's load ends releases it: drawn, or failed.
    fill = _function("fillDashboard")
    assert fill.index("releaseCardSpace(el);") < fill.index("el.hidden = !html;")
    render = _function("renderDashboard")
    assert render.index("releaseCardSpace(el);") < render.index("el.hidden = true;")
    # The invite card keeps its space while the members load, and can't be tapped then.
    invite = _function("refreshInviteCard")
    assert invite.index('card.classList.add("pending");') < invite.index("await api(")
    assert 'finally { card.classList.remove("pending"); }' in invite


def test_failed_status_draws_the_new_babys_card_and_offers_retry() -> None:
    """#95 + #96: the error path draws this baby's card and a "Try again" button."""
    status = _function("refreshStatus")
    catch = status[status.index("catch (e)") : status.index("// Never keep another baby")]
    assert catch.index("if (stale()) return;") < catch.index("showStatusFailed();")
    assert 'renderDashboard($("dash-main"));' in catch
    # One automatic retry, and only while the main screen is shown (review on #107).
    assert 'if (!auto && !$("view-main").hidden) state.statusRetry = setTimeout(' in catch
    failed = _function("showStatusFailed")
    # Usable, unless a big-button tap is still being saved (#16).
    assert "btn.disabled = Boolean(state.tap);" in failed
    assert 't("main.retry")' in failed
    assert "state.status = null;" in failed
    press = _function("onBigButton")
    # Without a status the button only reloads it: it doesn't know whether to start or stop.
    assert press.index("if (!state.status)") < press.index("saveTap(")
    # Leaving the main screen drops a pending retry.
    show = _function("show")
    assert "stopStatusRetry();" in show


def test_retry_strings_in_both_languages() -> None:
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        for key in ("main.retry", "main.retryAria", "main.statusFailed"):
            assert strings.get(key), (lang, key)


def test_service_worker_cache_was_bumped() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 66  # #108
