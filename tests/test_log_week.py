"""The log's week (#312, slice 5 of PRD 0002 "Quiet night"), late answers (#89), and plurals.

The log shows one week at a time: seven sleep days ending with today's, one bar each, and the
chosen day's sleeps under them. A week is one GET /sleep with the API's own ``since`` /
``until`` (``logWeek`` in static/todaybars.js): ``since`` = 07:00 on the day before the
week's first day, ``until`` = 07:00 after its last day (none for this week). The rows say
which sleep day they belong to (``sleep_day``, SLEEP_METRICS §1), and the app keeps the rows
of the week's days. The API tests below ask exactly what the app asks and check that a week
holds every sleep of its days (an early-morning nap on its first day, a night that ends at
07:40 on it, a night that runs into the next week) and that walking back week by week adds up
to the whole log with the same labels. The bars' maths (and the ISO strings of ``since`` /
``until``, also across the clock changes) is ``tests/js/today_bars.test.cjs``; the browser
test is ``tests/e2e/test_log_week.py``. Replaces ``test_log_show_older.py`` ("Show older" and
its 30-day pages, #50, are gone).

#89: ``refreshStatus`` and the log load note the baby and a request number before awaiting,
and drop an answer (including an error) that is no longer the newest one for the baby still
selected, like the stats card since #88.

Plurals (PR #86 QA): "1 more wakings a night" -> "1 more waking a night" (``tn`` in i18n.js).
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from baby_sleep.sleepstats.fake import Profile, generate

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
IL = ZoneInfo("Asia/Jerusalem")  # the test baby's zone (the model's default)
HTML = (STATIC / "index.html").read_text("utf-8")


def _js() -> str:
    return (STATIC / "app.js").read_text("utf-8")


def _function(name: str) -> str:
    """The source of one top-level function in app.js (up to its closing brace)."""
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", _js(), flags=re.S)
    assert m, name
    return m.group(0)


# ---------- the API asked the way the app asks ----------


def _get(client, world, who: str = "mom", **params: object) -> list[dict]:
    r = client.get(f"/api/babies/{world.baby_id}/sleep", params=params, headers=getattr(world, who))
    assert r.status_code == 200, r.text
    rows: list[dict] = r.json()
    return rows


def _today() -> date:
    """Today's sleep day on the baby's clock (07:00 cut)."""
    local = datetime.now(IL)
    return local.date() if local.time() >= time(7) else local.date() - timedelta(days=1)


def _at7(d: date) -> str:
    """07:00 on ``d`` on the baby's clock, as the ISO time the app sends."""
    return datetime.combine(d, time(7), tzinfo=IL).astimezone(UTC).isoformat()


def _week(client, world, back: int, who: str = "mom") -> tuple[list[str], list[dict], bool]:
    """The week ``back`` weeks before this one, as ``loadLogWeek`` in app.js loads it: its
    seven sleep days (newest first), the rows of those days, and whether anything is older."""
    last = _today() - timedelta(days=7 * back)
    days = [(last - timedelta(days=i)).isoformat() for i in range(7)]
    params: dict[str, object] = {"since": _at7(last - timedelta(days=7)), "limit": 1000}
    if back:
        params["until"] = _at7(last + timedelta(days=1))
    rows = _get(client, world, who, **params)
    before = _get(client, world, who, until=params["since"], limit=1)
    older = bool(before) or any(r["sleep_day"] < days[-1] for r in rows)
    return days, [r for r in rows if r["sleep_day"] in days], older


def _add(client, world, start: datetime, end: datetime | None) -> dict:
    body = {"start_at": start.isoformat(), "end_at": end.isoformat() if end else None}
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    row: dict = r.json()
    return row


def _local(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=IL)


def _add_days(client, world, days: int) -> None:
    """``days`` of synthetic sleep (naps, nights with wakings) ending last night."""
    today = datetime.now(IL).date()
    sleeps = generate(today - timedelta(days=days), days, 7.0, IL, Profile.EARLY_WAKING, seed=7)
    for s in sleeps:
        if s.end > datetime.now(UTC):
            break
        _add(client, world, s.start, s.end)


def _labels(rows: list[dict]) -> list[tuple[str, str, bool]]:
    return [(r["id"], r["sleep_day"], r["night"]) for r in rows]


def test_a_week_holds_every_sleep_of_its_days_and_no_other(client, world) -> None:
    # Two weeks back: first day F, last day L.
    last = _today() - timedelta(days=14)
    first = last - timedelta(days=6)
    # The night before the week (F-1) ends at 05:10 on F; the baby is up, then an early nap
    # at 06:20 on F (rule 4a: F's, not F-1's).
    night_before = _add(
        client, world, _local(first - timedelta(days=1), 19, 30), _local(first, 5, 10)
    )
    early_nap = _add(client, world, _local(first, 6, 20), _local(first, 6, 50))
    # F's night ends at 07:40 the next morning (F+1's track, F's sleep).
    night_f = _add(client, world, _local(first, 19), _local(first + timedelta(days=1), 7, 40))
    mid, after = first + timedelta(days=3), last + timedelta(days=1)
    nap = _add(client, world, _local(mid, 10), _local(mid, 11))
    # L's night runs into the next week; the next week's first nap.
    night_l = _add(client, world, _local(last, 19), _local(after, 6, 30))
    next_week = _add(client, world, _local(after, 9), _local(after, 10))

    days, rows, older = _week(client, world, 2)
    assert days[0] == last.isoformat() and days[-1] == first.isoformat()
    by_id = {r["id"]: r for r in rows}
    assert set(by_id) == {early_nap["id"], night_f["id"], nap["id"], night_l["id"]}
    assert by_id[early_nap["id"]]["sleep_day"] == first.isoformat()
    assert not by_id[early_nap["id"]]["night"]
    assert by_id[night_f["id"]]["sleep_day"] == first.isoformat()
    assert by_id[night_l["id"]]["sleep_day"] == last.isoformat()
    assert older, "the night before the week is older"
    # The week after holds the next week's nap, not L's night; the week before, the night
    # before, and nothing is older than it.
    _, after, _ = _week(client, world, 1)
    assert [r["id"] for r in after] == [next_week["id"]]
    _, before, older_before = _week(client, world, 3)
    assert [r["id"] for r in before] == [night_before["id"]]
    assert not older_before, "previous is disabled at the week of the oldest sleep"


def test_walking_back_ten_weeks_adds_up_to_the_whole_log(client, world) -> None:
    _add_days(client, world, 66)
    whole = _get(client, world, limit=1000)
    walked: list[dict] = []
    seen_days: list[str] = []
    for back in range(10):
        days, rows, older = _week(client, world, back)
        seen_days += days
        walked += rows
        if not older:
            break
    assert not older and back >= 9, "about ten weeks, and then nothing older"
    # No sleep missing or twice, each with the same day and night/nap as one big request.
    assert _labels(walked) == _labels(whole)
    # Weeks touch: the days walked are every day from today back, once.
    assert len(set(seen_days)) == len(seen_days)
    assert seen_days[0] == _today().isoformat()


def test_a_week_totals_match_the_stats_from_whole_minutes(client, world) -> None:
    # #92: a day's total on its bar adds its rows' whole_minutes, so it equals /stats.
    _add_days(client, world, 8)
    _, rows, _ = _week(client, world, 0)
    stats = client.get(
        f"/api/babies/{world.baby_id}/stats", params={"days": 30}, headers=world.mom
    ).json()
    totals: dict[str, int] = {}
    for r in rows:
        totals[r["sleep_day"]] = totals.get(r["sleep_day"], 0) + r["whole_minutes"]
    compared = 0
    for d in stats["daily"]:
        if d["date"] in totals and d.get("total_sleep_min") is not None:
            assert totals[d["date"]] == d["total_sleep_min"], d["date"]
            compared += 1
    assert compared >= 4, compared


def test_an_empty_log_has_no_older_week(client, world) -> None:
    days, rows, older = _week(client, world, 0)
    assert len(days) == 7 and rows == [] and not older


def _without_reopen(rows: list[dict]) -> list[dict]:
    """The rows without ``can_reopen``, which depends on the reader's role."""
    return [{k: v for k, v in r.items() if k != "can_reopen"} for r in rows]


def test_consultant_sees_the_same_week_and_outsiders_get_404(client, world) -> None:
    _add_days(client, world, 10)
    for back in (0, 1):
        _, parent, p_older = _week(client, world, back)
        _, consultant, c_older = _week(client, world, back, "consultant")
        assert not any(r["can_reopen"] for r in consultant)
        assert _without_reopen(consultant) == _without_reopen(parent)
        assert c_older == p_older
    r = client.get(
        f"/api/babies/{world.baby_id}/sleep",
        params={"since": _at7(_today() - timedelta(days=7)), "limit": 1000},
        headers=world.stranger,
    )
    assert r.status_code == 404


# ---------- the app code the browser test relies on ----------


def test_the_week_screen_has_its_parts_and_show_older_is_gone() -> None:
    for el_id in ("log-prev-week", "log-next-week", "log-week-range", "log-week", "log-list"):
        assert f'id="{el_id}"' in HTML, el_id
    js = _js()
    for gone in ("LOG_PAGE_DAYS", "log-older", "log.showOlder", "loadOlder", "daysBefore"):
        assert gone not in js, gone
        assert gone not in HTML, gone
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        assert "log.showOlder" not in strings
        assert "30" not in strings["log.empty"], "the empty log no longer says 30 days"


NEW_KEYS = [
    "log.empty",
    "log.emptyWeek",
    "log.dayEmpty",
    "log.thisWeek",
    "log.prevWeek",
    "log.nextWeek",
    "log.legendNight",
    "log.legendNaps",
    "log.tapDay",
    "log.retry",
]


@pytest.mark.parametrize("lang", ["en", "he"])
def test_week_strings_in_both_languages(lang: str) -> None:
    strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for key in NEW_KEYS:
        assert strings.get(key), (lang, key)


def test_one_request_per_week_with_since_until_and_one_sleep_probe() -> None:
    load = _function("loadLogWeek")
    assert "logWeek(last, Date.now(), tz())" in load
    assert "fetchLogRange(week.since, week.until)" in load
    assert 'until: week.since, limit: "1"' in load  # the sleep just before the week
    # Only the week's own days, by each row's sleep_day (#14), never the clock date.
    assert "rows.filter((r) => week.days.includes(r.sleep_day))" in load
    fetch = _function("fetchLogRange")
    assert 'q.set("until", below)' in fetch
    assert "if (part.length < LOG_PAGE_LIMIT) return rows;" in fetch


def test_the_bars_are_buttons_with_data_day_and_today_marked() -> None:
    render = _function("renderLog")
    assert "weekBars(drawn, last, now, tz())" in render
    assert 'class="log-day" data-day="${b.date}"' in render
    assert 'aria-current="date"' in render and "aria-pressed=" in render
    assert '$("log-prev-week").disabled = !older;' in render
    assert '$("log-next-week").disabled = current;' in render
    # The sleep list keeps its day groups (section.day[data-day]) until slice 6 (#313).
    assert '<section class="day" data-day="${day}">' in render
    # The bars' colours come from CSS variables only, so night mode turns them red and amber.
    css = (STATIC / "styles.css").read_text("utf-8")
    assert ".bar-seg { position: absolute;" in css and "var(--chart-naps)" in css
    assert "barSegmentsHtml(b.segments)" in render
    assert "style=" not in _function("barSegmentsHtml").replace('style="left:', "")


def test_reloads_keep_the_week_and_the_day() -> None:
    """An edit, a comment, the other parent's change or coming back to the app keep the place."""
    js = _js()
    for fn in ("onSaveManual", "onConfirmDelete", "onReopenSleep", "saveWhen"):
        assert "openLog({ keepRange: true })" in _function(fn), fn
    assert "close(); openLog({ keepRange: true }); });" in js
    assert '!$("sleep-dialog").open) openLog({ keepRange: true });' in js
    open_log = _function("openLog")
    assert "keep ? (state.log.current ? null : state.log.last) : week" in open_log
    assert "keep ? state.log.day : day" in open_log


def test_an_unread_comment_opens_its_sleeps_week_and_day() -> None:
    body = _function("openUnreadThread")
    assert "openLog({ week: weekEnd(row.sleep_day, Date.now(), tz()), day: row.sleep_day })" in body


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
    assert status.index("if (stale()) return;") < status.index("toast(e.message)")
    assert status.index("if (stale()) return;") < status.index("state.status = withQueued(status)")
    load = _function("loadLogWeek")
    assert 'startRequest("log")' in load
    catch = load[load.index("catch (e)") :]
    assert catch.index("if (stale()) return;") < catch.index("innerHTML")
    assert load.index("if (stale()) return;", load.index("catch (e)") + 30) < load.index(
        "state.log ="
    )
    assert "startRequest(el)" in _function("renderDashboard")
    assert "state.baby?.id !== babyId" in _function("startRequest")


def test_service_worker_cache_was_bumped() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 77  # v76 is #311 (Today); this PR is v77 (#312)


# ---------- plurals ----------


def test_wakings_change_has_a_singular_in_both_languages() -> None:
    for lang in ("en", "he"):
        strings = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
        for dir_ in ("up", "down"):
            assert f"week.night_wakings.{dir_}.one" in strings, (lang, dir_)
    # One change's words live in changeText since #315 (the Trends headline uses them too).
    assert "changeText(ch)" in _function("comparisonHtml")
    assert "tn(key, Math.abs(ch.diff), { size })" in _function("changeText")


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
    assert _tn("en", [("week.bedtime.up", 1, "25m")]) == ["Bedtime 25m later"]
