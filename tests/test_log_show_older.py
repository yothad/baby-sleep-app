"""The log's "Show older" (#50), late answers after switching baby (#89), and plurals.

#50: the log loads 30 days, and "Show older" adds the 30 days before with the API's own
``since`` / ``until``. A page holds every sleep that started after its oldest one, so only
its oldest sleep day can be cut; one request for the single sleep just before
(``limit=1``) tells whether it is (same sleep day = cut, held back until the next page),
and whether there is anything older at all. The API tests below walk the log exactly the
way the app does and check that the pages add up to the whole log, with the same sleep
day and night/nap labels as one big request, so day groups and totals stay right at the
page boundary. The browser check (60-90 days, EN + HE, 360 and 320 px) is a Playwright run
listed in the PR; the code-shape tests pin the pieces it relies on.

#89: ``refreshStatus`` and the log load note the baby and a request number before
awaiting, and drop an answer (including an error) that is no longer the newest one for
the baby still selected, like the stats card since #88.

Plurals (PR #86 QA): "1 more wakings a night" -> "1 more waking a night" (``tn`` in i18n.js).
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from baby_sleep.sleepstats.fake import Profile, generate

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
IL = ZoneInfo("Asia/Jerusalem")


def _js() -> str:
    return (STATIC / "app.js").read_text("utf-8")


def _function(name: str) -> str:
    """The source of one top-level function in app.js (up to its closing brace)."""
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", _js(), flags=re.S)
    assert m, name
    return m.group(0)


# ---------- the API walked the way the app walks it ----------


def _get(client, world, who: str = "mom", **params: object) -> list[dict]:
    r = client.get(f"/api/babies/{world.baby_id}/sleep", params=params, headers=getattr(world, who))
    assert r.status_code == 200, r.text
    rows: list[dict] = r.json()
    return rows


def _range(client, world, who: str, since: str, until: str | None, limit: int) -> list[dict]:
    """Every sleep in [since, until), in requests of ``limit``: ``fetchLogRange`` in app.js."""
    rows: list[dict] = []
    while True:
        params: dict[str, object] = {"since": since, "limit": limit}
        below = rows[-1]["start_at"] if rows else until
        if below:
            params["until"] = below
        part = _get(client, world, who, **params)
        rows += part
        if len(part) < limit:
            return rows


def _shown(loaded: list[dict], older: dict | None) -> list[dict]:
    """What ``renderLog`` shows: everything but a sleep day the next older sleep continues."""
    cut = (
        older["sleep_day"]
        if older and loaded and older["sleep_day"] == loaded[-1]["sleep_day"]
        else None
    )
    return [r for r in loaded if r["sleep_day"] != cut]


def _walk(
    client, world, who: str = "mom", limit: int = 1000, reload_limit: int | None = None
) -> list[list[dict]]:
    """The days the app shows after the first page and after each "Show older".

    Mirrors ``openLog`` / ``loadOlder`` / ``loadLogPage`` / ``renderLog`` in app.js. With
    ``reload_limit``, the last screen is instead what a reload after an edit shows
    (``openLog({ keepRange: true })``: everything back to the oldest ``since`` asked for).
    """
    since = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    until: str | None = None
    loaded: list[dict] = []
    screens: list[list[dict]] = []
    while True:
        page = _range(client, world, who, since, until, limit)
        below = page[-1]["start_at"] if page else (until or since)
        probe = _get(client, world, who, until=below, limit=1)
        ids = {r["id"] for r in loaded}
        loaded += [r for r in page if r["id"] not in ids]
        older = probe[0] if probe else None
        shown = _shown(loaded, older)
        if shown or not older:
            screens.append(shown)
        if not older:
            if reload_limit:
                again = _range(client, world, who, since, None, reload_limit)
                probe = _get(client, world, who, until=again[-1]["start_at"], limit=1)
                screens.append(_shown(again, probe[0] if probe else None))
            return screens
        assert len(screens) < 20, "the walk never ends"
        until = loaded[-1]["start_at"] if loaded else since
        start = datetime.fromisoformat(older["start_at"].replace("Z", "+00:00"))
        since = (start - timedelta(days=30)).isoformat()


def _add_days(client, world, days: int) -> None:
    """``days`` of synthetic sleep (naps, nights with wakings) ending last night."""
    today = datetime.now(IL).date()
    sleeps = generate(today - timedelta(days=days), days, 7.0, IL, Profile.EARLY_WAKING, seed=7)
    for s in sleeps:
        if s.end > datetime.now(UTC):
            break
        body = {"start_at": s.start.isoformat(), "end_at": s.end.isoformat()}
        r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
        assert r.status_code == 201, r.text


def _labels(rows: list[dict]) -> list[tuple[str, str, bool]]:
    return [(r["id"], r["sleep_day"], r["night"]) for r in rows]


def test_pages_add_up_to_the_whole_log_with_the_same_day_labels(client, world) -> None:
    _add_days(client, world, 75)
    whole = _get(client, world, limit=1000)
    screens = _walk(client, world)
    # First page about 30 days, then about 30 more per press, then everything.
    assert len(screens) == 3
    days = [len({r["sleep_day"] for r in s}) for s in screens]
    assert 28 <= days[0] <= 31 and 57 <= days[1] <= 61, days
    # The last screen is the whole log, labelled exactly as one big request labels it:
    # no sleep missing or twice, no day split, "part of …'s night" from the same labels.
    assert _labels(screens[-1]) == _labels(whole)
    # Every screen shows whole sleep days only: each day it shows has all its sleeps.
    for shown in screens:
        for day in {r["sleep_day"] for r in shown}:
            assert [r["id"] for r in shown if r["sleep_day"] == day] == [
                r["id"] for r in whole if r["sleep_day"] == day
            ], day


def test_a_range_bigger_than_one_request_is_fetched_in_parts(client, world) -> None:
    # More sleeps than one request returns (the API's maximum is 1000): the app continues
    # below the oldest sleep so far, so no day is dropped or split. Here 7 per request.
    _add_days(client, world, 12)
    whole = _get(client, world, limit=1000)
    screens = _walk(client, world, limit=7)
    assert len(screens) == 1  # all 12 days fit in the first 30 days
    assert _labels(screens[-1]) == _labels(whole)
    for shown in screens:
        for day in {r["sleep_day"] for r in shown}:
            assert sum(r["sleep_day"] == day for r in shown) == sum(
                r["sleep_day"] == day for r in whole
            )


def test_reload_after_an_edit_keeps_every_day_already_shown(client, world) -> None:
    # QA on PR #91: a reload capped at one request dropped the oldest days after many
    # "Show older" presses. 75 days at 11 sleeps a request = many requests per reload.
    _add_days(client, world, 75)
    whole = _get(client, world, limit=1000)
    screens = _walk(client, world, reload_limit=11)
    assert _labels(screens[-1]) == _labels(screens[-2]) == _labels(whole)


def test_a_gap_longer_than_30_days_still_reaches_the_oldest_sleeps(client, world) -> None:
    now = datetime.now(UTC)
    for days_ago in (100, 3):  # nothing logged in between
        start = now - timedelta(days=days_ago)
        body = {"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()}
        r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
        assert r.status_code == 201, r.text
    screens = _walk(client, world)
    assert [len(s) for s in screens] == [1, 2]


def _without_reopen(screens: list[list[dict]]) -> list[list[dict]]:
    """The screens without each row's ``can_reopen``, which depends on the reader's role."""
    return [[{k: v for k, v in r.items() if k != "can_reopen"} for r in s] for s in screens]


def test_consultant_walks_the_same_pages_and_outsiders_get_404(client, world) -> None:
    _add_days(client, world, 40)
    consultant, parent = _walk(client, world, "consultant"), _walk(client, world)
    # The same rows, except "Still asleep: reopen", which only a parent may use (#175).
    assert not any(r["can_reopen"] for screen in consultant for r in screen)
    assert _without_reopen(consultant) == _without_reopen(parent)
    r = client.get(
        f"/api/babies/{world.baby_id}/sleep",
        params={"until": datetime.now(UTC).isoformat(), "limit": 1},
        headers=world.stranger,
    )
    assert r.status_code == 404


# ---------- the app code the browser check relies on ----------


def test_show_older_uses_until_since_and_one_sleep_probe() -> None:
    page = _function("loadLogPage")
    assert "fetchLogRange(since, until)" in page
    assert 'limit: "1"' in page  # the sleep just before the page
    fetch = _function("fetchLogRange")
    # Keeps asking below the oldest sleep so far while a request comes back full.
    assert 'q.set("until", below)' in fetch
    assert "if (part.length < LOG_PAGE_LIMIT) return rows;" in fetch
    older = _function("loadOlder")
    assert "until:" in older and "since:" in older
    render = _function("renderLog")
    # The oldest day is held back while the sleep just before it has the same sleep day.
    assert "older.sleep_day === rows[rows.length - 1].sleep_day" in render
    # The button only when something older exists.
    assert '(older ? showOlderHtml() : "")' in render
    assert '"log.showOlder"' in _js()


def test_edits_reload_the_range_already_shown() -> None:
    """Editing a sleep from an older page must not throw the parent back to 30 days."""
    js = _js()
    # Deleting happens in the confirmation (#18); reopening in the detail sheet (#18).
    for fn in ("onSaveManual", "onConfirmDelete", "onReopenSleep", "saveWhen"):
        assert "openLog({ keepRange: true })" in _function(fn), fn
    # Closing a sleep (comment counts) and coming back to the app keep the range too.
    assert "close(); openLog({ keepRange: true }); });" in js
    assert '!$("sleep-dialog").open) openLog({ keepRange: true });' in js
    # The reload goes all the way back to the oldest point asked for, with no cap.
    assert "since: keep ? state.log.since" in _function("openLog")
    assert "LOG_RELOAD_LIMIT" not in js


def test_show_older_waits_for_a_running_reload() -> None:
    """Review on PR #91: Show older tapped during a reload must not drop the edit."""
    assert "logLoading = load;" in _function("openLog")
    older = _function("loadOlder")
    # #96: waits again only for a *different* load, so it can't spin on a finished one.
    wait = older.index("logLoading && logLoading !== seen")
    assert wait < older.index("const { rows, older, since } = state.log;")


def test_switching_baby_forgets_the_previous_status() -> None:
    """Review on PR #91: the previous baby's button never shows for the new one."""
    select = _function("selectBaby")
    assert "state.status = null;" in select
    assert '$("big-btn").disabled = true;' in select
    assert '$("big-btn").classList.remove("sleeping");' in select
    when = _function("openWhen")
    assert 'startRequest("when")' in when
    assert when.index("if (stale()) return;") < when.index("state.status = st;")


def test_late_answers_are_dropped_in_status_and_log() -> None:
    """#89: same pattern as the stats card (#88), error path included."""
    status = _function("refreshStatus")
    assert 'startRequest("status")' in status
    # The error path is dropped too when stale (#89), before any toast or "Try again" (#96).
    assert status.index("if (stale()) return;") < status.index("toast(e.message)")
    # The answer is checked before it replaces state.status (the big button reads it; with
    # any taps still waiting on the phone, #26).
    assert status.index("if (stale()) return;") < status.index("state.status = withQueued(status)")
    page = _function("loadLogPage")
    assert 'startRequest("log")' in page
    catch = page[page.index("catch (e)") :]
    assert catch.index("if (stale()) return;") < catch.index("innerHTML")
    assert page.index("if (stale()) return;", page.index("catch (e)") + 30) < page.index(
        "state.log ="
    )
    assert "startRequest(el)" in _function("renderDashboard")
    helper = _function("startRequest")
    assert "state.baby?.id !== babyId" in helper


def test_service_worker_cache_was_bumped() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 25  # v24 is #103 (stay signed in); this PR is v25 (#95)


# ---------- plurals ----------


def test_wakings_change_has_a_singular_in_both_languages() -> None:
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        for dir_ in ("up", "down"):
            assert f"week.night_wakings.{dir_}.one" in strings, (lang, dir_)
    assert "tn(key, Math.abs(ch.diff), { size })" in _function("comparisonHtml")


NODE_HARNESS = """
const fs = require("fs"), path = require("path"), url = require("url");
const [staticDir, lang, cases] = process.argv.slice(1);
globalThis.localStorage = { getItem: () => lang, setItem() {} };
globalThis.fetch = async (p) => {
  const file = path.join(staticDir, p);
  return { ok: fs.existsSync(file), json: async () => JSON.parse(fs.readFileSync(file, "utf8")) };
};
import(url.pathToFileURL(path.join(staticDir, "i18n.js")).href).then(({ tn }) => {
  const out = JSON.parse(cases).map(([key, n, size]) => tn(key, n, { size }));
  process.stdout.write(JSON.stringify(out));
});
"""


def _tn(lang: str, cases: list[tuple[str, float, str]]) -> list[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    run = subprocess.run(  # noqa: S603 - our own node harness and static files
        [node, "-e", NODE_HARNESS, str(STATIC), lang, json.dumps(cases)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    result: list[str] = json.loads(run.stdout)
    return result


def test_tn_picks_singular_for_exactly_one() -> None:
    up, down = "week.night_wakings.up", "week.night_wakings.down"
    assert _tn(
        "en", [(up, 1, "1"), (down, 1.0, "1"), (up, 2, "2"), (up, 0.5, "0.5"), (up, 1.5, "1.5")]
    ) == [
        "1 more waking a night",
        "1 fewer waking a night",
        "2 more wakings a night",
        "0.5 more wakings a night",
        "1.5 more wakings a night",
    ]
    he = _tn("he", [(up, 1, "1"), (down, 1, "1"), (up, 2, "2"), (up, 3, "3")])
    assert he == [
        "1 יקיצה יותר בלילה",
        "1 יקיצה פחות בלילה",
        "2 יקיצות יותר בלילה",
        "3 יקיצות יותר בלילה",
    ]
    # A key with no plural strings is just t().
    assert _tn("en", [("week.bedtime.up", 1, "25m")]) == ["Bedtime 25m later"]
