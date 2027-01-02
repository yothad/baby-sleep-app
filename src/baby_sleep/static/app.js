// Sleep Log phone client. Plain JS, no build step.
// Sign-in: Supabase Auth (bundled supabase-js). Data: our FastAPI backend at /api,
// called with the Supabase access token. All text goes through t() (see i18n.js).

import { t, tn, lang, locale, applyStatic, setLang, setBabySex, isolate } from "/i18n.js";
import { TapQueue, DroppedTaps, projectStatus, statusAfterSync, syncQueue } from "/tapqueue.js";
import { NIGHT_START_H, NIGHT_END_H, hourIn, normalMode, themeFor } from "/nightmode.js";
import { todayBars, yesterdayLine, logWeek, weekBars, weekEnd, sleepDayOf, addDays, nightWakings, earlierDay } from "/todaybars.js";
import { clockText, noonUtc, typicalLine } from "/shared.js";
// The waits, timeouts and small limits Yotam may tune live in tuning.js, each with its unit and
// safe range (#152).
import { UNDO_MS, REFUSALS_TOAST_MS, LOADING_SLOW_MS, LOADING_STUCK_MS, SIGN_IN_WAIT_MS, STATUS_RETRY_MS, MISTAP_MINUTES, TAP_RETRY_MS, TAP_TIMEOUT_MS, TAP_CHECK_WAIT_MS, TAP_CHECK_TIMEOUT_MS, TAP_RECHECK_MS, TAP_MAX_AGE_MS, SYNC_RETRY_MS, SYNC_RETRY_MAX_MS, DASH_DAYS, DASH_MIN_COMPLETE, TAGS_SAVE_TIMEOUT_MS, UNREAD_SHOWN, CHAT_RETRY_DELAY_MS, CHAT_ANSWERING_POLL_MS, CHAT_ANSWERING_MAX_WAIT_MS } from "/tuning.js";

const $ = (id) => document.getElementById(id);
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

// ---------------- night mode ----------------
// At night the whole app turns dim red and amber (styles.css, :root[data-theme="night"]):
// during the baby's night on the baby's clock (no baby chosen yet, e.g. the sign-in screen:
// the phone's clock), or always / never by the choice in Account, kept on this phone.

/** Set the page's look for the time now and the saved choice. Cheap, so it runs at start,
 *  once a minute, when the app comes back to the front and when a baby is chosen; it changes
 *  the page only when the look really changes (at 19:00, at 07:00, or after a new choice). */
function applyTheme() {
  const theme = themeFor(store.get("nightMode"), hourIn(new Date(), babyTimezone()));
  const html = document.documentElement;
  if ((html.dataset.theme || "day") === theme) return;
  if (theme === "night") html.dataset.theme = "night"; else delete html.dataset.theme;
  // The phone's own bar above the page takes the page's background colour.
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", cssColor("--bg"));
  themeChanged?.();
}
/** Set by the trends screen (further down): what to draw again when the look changes. */
let themeChanged = null;
/** The chosen baby's timezone, or undefined. Set once `state` exists (further down): the
 *  first look is set before it, when no baby is known yet. */
let babyTimezone = () => undefined;

/** A colour variable of the page as it is now (day or night), e.g. cssColor("--bg"). */
function cssColor(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** The trends charts' colours, from the page: buildTrends' opts.colors. */
function chartColors() {
  const muted = cssColor("--muted-rgb");
  return {
    night: cssColor("--chart-night"), naps: cssColor("--chart-naps"), center: cssColor("--text"),
    band: `rgba(${muted.split(" ").join(", ")}, 0.18)`, grid: cssColor("--line"), axis: cssColor("--muted"),
    surface: cssColor("--surface"), surface2: cssColor("--surface-2"), bg: cssColor("--bg"),
  };
}

applyTheme();
setInterval(applyTheme, 60_000);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") applyTheme(); });

const VIEWS = ["loading", "offline", "auth", "check-email", "reset", "invite", "pick-baby", "add-baby", "clients",
  "add-family", "main", "log", "chat", "bulk", "import", "trends", "summary", "more"];
// The screens with the tab bar, and each one's tab (#309, More #310). The other screens have none.
const TABS = { main: "tab-today", log: "log-btn", trends: "trends-btn", chat: "chat-btn", more: "tab-more" };
const state = { sb: null, me: null, baby: null, status: null, timer: null, recovering: false, firstPassword: false,
  members: null, openSleep: null, dashTimer: null, dashShown: null, todayBars: null, log: null, loggingOut: false, statusRetry: null,
  tap: null, tapRecheck: null, overdueAnswer: null, chatVisitOver: null, tagsFor: null,
  // invite: the invitation on the invitation screen, for its refusal after Join (#478).
  invite: null,
  // statusDrawn: the big button shows a status or "Try again" for this baby (#431).
  statusDrawn: false,
  // Questions about the log (#30): the one on screen, and those already shown in this run.
  // logChanges counts the changes to the log made on this phone (logChanged, #194).
  prompt: null, promptsShown: new Set(), addingFor: null, logChanges: 0,
  // Comments (#525): the threads (threadKey) with a Send still on its way, and the text of a
  // Send that failed after its sheet was closed, put back in its box when that thread opens
  // again. In memory only, never in the phone's storage.
  commentsSending: new Set(), unsentComments: new Map(),
  // How many times this page was signed out: a Send started before a sign-out belongs to the
  // person no longer signed in, so its answer is dropped (postComment, #525).
  signOuts: 0 };
babyTimezone = () => state.baby?.timezone; // night mode: the baby's night (nightmode.js)

// ---------------- helpers ----------------
function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
/** An email address as HTML for narrow lists: escaped, kept left-to-right inside Hebrew text (<bdi>),
 *  and allowed to break before the "@" rather than mid-word when it doesn't fit (#49). */
function emailHtml(email) {
  return `<bdi>${escapeHtml(email).replace("@", "<wbr>@")}</bdi>`;
}
/** Where the toast goes: inside the open sheet if there is one, else the page body (#151).
 *  A sheet is a <dialog> opened with showModal(), which the browser puts in its top layer,
 *  above every z-index: a toast outside it is hidden behind it (or dimmed by its backdrop), so
 *  "Link copied" on the Family sheet was never seen. With two sheets open (the delete
 *  confirmation over the Add/Edit sheet, the access date over the Family sheet) the one on top
 *  has the focus, since showModal() moves it there and nothing behind can take it; Safari
 *  doesn't focus a tapped button, so without focus in a sheet the last open one in the page is
 *  used (both pairs open in page order). */
function toastHome() {
  const open = [...document.querySelectorAll("dialog[open]")];
  if (!open.length) return document.body;
  return document.activeElement?.closest?.("dialog[open]") ?? open[open.length - 1];
}
/** A sheet closed with the toast still showing inside it: move the toast to the sheet below or
 *  the page body, so it stays on screen for the rest of its time (#151). The "Earlier…" sheet
 *  shows "Sleep started" / "Start time updated" and then closes itself, and a parent may close
 *  a sheet while an Undo is showing. Moving the element keeps its timer and its Undo listener. */
function onSheetClose(ev) {
  const box = $("toast");
  if (!box.hidden && ev.target.contains(box)) toastHome().append(box);
}
// How long a toast with an Undo button stays: UNDO_MS (tuning.js); a plain toast is shorter.
/** Show a short message under the top bar, inside the open sheet if there is one (toastHome,
 *  #151). ``action`` ({ label, run }) adds a button (the Undo after a double tap, #76): the toast then stays UNDO_MS, and a tap hides it before running
 *  the action, so a second tap can't run it twice. A newer toast replaces it, and its button
 *  with it. The button also checks the clock: a phone that froze the page (locked screen)
 *  also freezes the timer, so a toast shown again later must not act on an old tap.
 *  ``ms`` overrides how long it stays (the big button's "trying again", #16). */
function toast(msg, action = null, ms = null) {
  const box = $("toast");
  const home = toastHome();
  if (box.parentNode !== home) home.append(box);
  box.textContent = "";
  const text = document.createElement("span");
  text.textContent = msg;
  box.append(text);
  if (action) {
    const shownAt = Date.now();
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "toast-action"; btn.textContent = action.label;
    btn.addEventListener("click", () => {
      clearTimeout(toast._t); box.hidden = true;
      if (Date.now() - shownAt <= UNDO_MS) action.run();
    }, { once: true });
    box.append(btn);
  }
  box.hidden = false;
  toast._undo = Boolean(action);
  clearTimeout(toast._t); toast._t = setTimeout(() => (box.hidden = true), ms ?? (action ? UNDO_MS : 3200));
}
/** Take an Undo toast away (a plain toast stays): when the app goes to the background or
 *  another baby is chosen, an Undo left on screen would be tapped out of context (QA on #117). */
function hideUndo() {
  if (!toast._undo) return;
  clearTimeout(toast._t); $("toast").hidden = true; toast._undo = false;
}
function show(view) {
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== view;
  showTabs(view);
  stopLoadingNotice(); // the loading screen is only ever the first one (#137)
  if (view !== "offline") stopOfflineRetry();
  if (view !== "main") { stopTimer(); stopStatusRetry(); cancelTap(); }
  // The "Last night" card's minute refresh runs only while Trends is shown (#311).
  if (view !== "trends") { clearInterval(state.dashTimer); state.dashTimer = null; }
  window.scrollTo(0, 0);
}
/** The tab bar (#309): on Today, Log, Trends, Ask and More only, with the current tab marked
 *  (aria-current, which the CSS underlines). Ask is for parents only: chat needs write access
 *  (APP_LOGIC §12). A consultant account gets "‹ Families" in the top bar, back to its list. */
function showTabs(view) {
  const current = TABS[view];
  $("tabbar").hidden = !current;
  document.body.classList.toggle("has-tabs", Boolean(current)); // room for the bar (styles.css)
  if (!current) return;
  for (const id of Object.values(TABS)) {
    if (id === current) $(id).setAttribute("aria-current", "page");
    else $(id).removeAttribute("aria-current");
  }
  $("chat-btn").hidden = !isParent();
  for (const link of document.querySelectorAll(".families-open")) link.hidden = !isConsultantAccount();
}
function busy(btn, on) { if (btn) btn.disabled = on; }
/** Shows why a sheet didn't save in its error line (the element ``id``: "when-error",
 *  "manual-error", "details-error") and scrolls the sheet to it. One helper for the three
 *  sheets (#463; before: #411 on Add / Edit, #485 on the baby's details). Each sheet's Save row
 *  is sticky at its bottom (#314) and the line sits just above it: on a sheet taller than the
 *  screen, or on a short screen (split screen, a phone held sideways, #463), the line would
 *  otherwise be behind the row or below it, and the tap would look like it did nothing.
 *  "center" leaves it clear of the row; near the sheet's end the scroll stops at the bottom,
 *  where the line is just above the row. ``warning`` shows it amber instead of red (Add /
 *  Edit's "Is this right?" question, #236); any other message is red again. Clearing a line
 *  (``textContent = ""``) needs no scroll, so it doesn't come here. */
function showSheetError(id, text, { warning = false } = {}) {
  const err = $(id);
  err.textContent = text;
  err.classList.toggle("is-warning", warning);
  err.scrollIntoView?.({ block: "center", behavior: "smooth" });
}

// The newest request started for each kind of answer ("status", "log", a card element).
const latestRequest = new Map();
/** Note a new request of this kind before awaiting it. Returns ``stale()``: true once a
 *  newer request of the same kind has started, or another baby has been selected. Answers
 *  can arrive out of order (a slow request for the baby shown before a switch), so only
 *  the newest one for the baby still selected may touch the screen, and that includes its
 *  error path (#88, #89). */
function startRequest(kind) {
  const seq = (latestRequest.get(kind) ?? 0) + 1;
  latestRequest.set(kind, seq);
  const babyId = state.baby?.id;
  return () => latestRequest.get(kind) !== seq || state.baby?.id !== babyId;
}

const tz = () => state.baby?.timezone || undefined;
const fmtTime = (iso) => clockText(new Date(iso), locale(), { hour: "2-digit", minute: "2-digit", timeZone: tz() });
const dayKey = (iso) => new Date(iso).toLocaleDateString("en-CA", { timeZone: tz() });
const fmtDay = (iso) => new Date(iso).toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short", timeZone: tz() });
const fmtDate = (iso) => new Date(iso).toLocaleDateString(locale(), { day: "numeric", month: "short", year: "numeric" });
const fmtStamp = (iso) => clockText(new Date(iso), locale(), { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
// fmtHm / fmtSleepDay format values the API already gives in the baby's local time (a
// clock time or a sleep date, no zone), so they use UTC to print them unchanged; fmtTime
// and fmtDay convert UTC instants into the baby's zone with tz().
/** "19:42:00" (the baby's local clock time, from the API) -> "19:42" in the app's locale. */
const fmtHm = (hms) => clockText(new Date(`1970-01-01T${hms}Z`), locale(), { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
/** "2026-12-04" (a sleep day) -> "Fri 4 Dec". */
const fmtSleepDay = (d) => noonUtc(d).toLocaleDateString(locale(), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
/** "2026-12-21" (a date on the baby's clock) -> "Monday 21/12/2026" / "יום שני 21/12/2026":
 *  the weekday written out, then day/month/year with slashes in both languages (Yotam's form
 *  for Today's "since" line, #222). Built by hand, as the locales differ ("12/21/2026" in the
 *  US, "21.12.2026" in he-IL). */
function fmtFullDay(d) {
  const [y, m, day] = d.split("-");
  return `${noonUtc(d).toLocaleDateString(locale(), { weekday: "long", timeZone: "UTC" })} ${day}/${m}/${y}`;
}
/** "Wed 16" / "ד׳ 16": a day's name on the log's week bars (#312). Hebrew's own short form
 *  ("יום ד׳ ה-16") is too long for the bar's label at 320 px, so it takes the narrow weekday. */
function fmtWeekdayDay(d) {
  const date = noonUtc(d);
  if (lang() !== "he") return date.toLocaleDateString(locale(), { weekday: "short", day: "numeric", timeZone: "UTC" });
  return `${date.toLocaleDateString(locale(), { weekday: "narrow", timeZone: "UTC" })} ${date.getUTCDate()}`;
}
/** "Dec 10 – 16" / "10–16 בדצמ׳": the log's week, from its first to its last sleep day, in
 *  the language's own range format (#312). */
const fmtWeekRange = (a, b) => new Intl.DateTimeFormat(locale(), { day: "numeric", month: "short", timeZone: "UTC" })
  .formatRange(noonUtc(a), noonUtc(b));
/** "2026-12-04" (a sleep day) -> "Fri". */
const fmtWeekday = (d) => noonUtc(d).toLocaleDateString(locale(), { weekday: "short", timeZone: "UTC" });
const fmtNum = (x) => x.toLocaleString(locale(), { maximumFractionDigits: 1 });
/** A duration for the screen: "3h 26m" / "3 ש׳ 26 ד׳", or "45m" under an hour.
 *  Its spaces are no-break spaces (#78), so a line never splits it ("3h" over "26m",
 *  "12 ש׳" over "00 ד׳"): the line wraps before or after the whole duration instead. One
 *  place for every screen that shows a duration. Text that leaves the app (the weekly
 *  summary's email and share text) turns them back into plain spaces (summary.js). */
function fmtDur(min) {
  const m = Math.max(0, Math.round(min)); const h = Math.floor(m / 60);
  const text = h ? t("dur.hm", { h, m: String(m % 60).padStart(2, "0") }) : t("dur.m", { m });
  return text.replaceAll(" ", "\u00a0"); // U+00A0, a no-break space
}
// ---- datetime-local pickers in the baby's timezone (#12) ----
// A `datetime-local` value ("2026-12-03T10:00") is a wall-clock time with no zone. The log,
// the status line and the error messages show times in the baby's timezone (tz()), so every
// sleep picker (Add/Edit, "Earlier…", Edit start time) reads and writes in that zone too,
// whatever the phone's own zone is. Before #12 they used the phone's zone, so a parent in
// London typing 10:00 for a baby in Jerusalem saved a sleep the log showed at 12:00.

/** "YYYY-MM-DDTHH:MM": the wall clock of instant `d` (Date, ms or ISO) in `timeZone`
 *  (an IANA name; undefined = the phone's zone). Seconds are dropped, like the picker does. */
function zonedInput(d, timeZone) {
  // One formatter per named zone, kept (building one is the slow part). The phone's own zone
  // (undefined) isn't kept: it can change while the app is open, e.g. after a flight.
  const formats = (zonedInput.formats ||= new Map());
  let fmt = timeZone ? formats.get(timeZone) : null;
  if (!fmt) {
    fmt = new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric",
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
    if (timeZone) formats.set(timeZone, fmt);
  }
  const p = {};
  for (const { type, value } of fmt.formatToParts(new Date(d))) p[type] = value;
  // Some older engines print midnight as "24" despite h23; a picker needs "00".
  if (p.hour === "24") p.hour = "00";
  return `${p.year.padStart(4, "0")}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
/** How far `timeZone`'s clock is ahead of UTC at instant `ms`, in ms (Jerusalem in winter: +2 h). */
function zoneOffsetMs(ms, timeZone) {
  const wall = zonedInput(ms, timeZone);
  return Date.parse(`${wall}:00Z`) - Math.floor(ms / 6e4) * 6e4;
}
/** The instant (ms) a picker value means in the baby's zone, or NaN when it isn't a real
 *  time: empty, half-typed, or a 5-digit year such as "20260-12-07T02:22" (#113).
 *  Clock changes follow the usual rule (JavaScript Temporal's "compatible" option):
 *  - a time that happens twice (clocks go back, e.g. 01:30 on New York's November night)
 *    means the first one, the time before the clocks went back;
 *  - a time that doesn't exist (clocks go forward, e.g. 02:30 in Jerusalem's spring gap)
 *    moves forward by the gap, so 02:30 becomes 03:30, the same instant as "02:30 by the
 *    winter clock". The log then shows 03:30, which is what the clock on the wall said.
 *  (Edit sends a field left at its prefill as the stored time, so an untouched time in the
 *  second pass of a repeated hour isn't moved to the first: see onSaveManual, and
 *  onWhenSubmit for the "when" sheet, #120.) */
function fromBabyInput(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(value || "");
  if (!m) return NaN;
  const [y, mo, d, h, mi, s] = m.slice(1).map(Number);
  const wall = Date.UTC(y, mo - 1, d, h, mi, s || 0);
  // Date.UTC rolls 31 Feb over into March; a picker never sends that, but don't guess.
  if (Number.isNaN(wall) || new Date(wall).getUTCDate() !== d || new Date(wall).getUTCMonth() !== mo - 1) return NaN;
  // The zone's offset a day before and a day after: no zone changes its clock twice in
  // 48 hours, so one of these is the offset that applies (both, on an ordinary day).
  const before = zoneOffsetMs(wall - 864e5, tz()), after = zoneOffsetMs(wall + 864e5, tz());
  const fits = [wall - before, wall - after].filter((ms) => zonedInput(ms, tz()) === value.slice(0, 16));
  if (fits.length) return Math.min(...fits); // two fits: the earlier of a repeated hour
  return wall - before; // in a gap: read by the clock before the change, i.e. moved forward
}
/** A picker value for instant `d` (Date, ms or ISO), on the baby's clock. */
const toBabyInput = (d) => zonedInput(d, tz());
/** Whether picker value `value` is a time that doesn't exist on the baby's clock (the hour
 *  skipped when the clocks go forward): fromBabyInput moves it forward, so it reads back as
 *  another time. False for an empty or half-typed value. */
function isClockGap(value) {
  const ms = fromBabyInput(value);
  return !Number.isNaN(ms) && toBabyInput(ms) !== value.slice(0, 16);
}
/** The words for a sleep refused because its wake-up isn't after its start, given the two
 *  picker values typed. When one of them is in the spring-forward gap, that is the real
 *  reason (02:30 → 03:15 becomes 03:30 → 03:15), so say the time doesn't exist, as the file
 *  upload does (#164). Used by the Add / Edit sheet and by "Add several". */
function wakeBeforeStartKey(startValue, endValue) {
  return isClockGap(startValue) || isClockGap(endValue) ? "import.err.clockGap" : BULK_PROBLEM_KEYS.end_before_start;
}
/** A date-only value ("2026-12-07") on the phone's own clock: birth dates and access end
 *  dates are days the person picks, not baby clock times (and endOfDayIso is the phone's too). */
const toDateInput = (d) => zonedInput(d, undefined).slice(0, 10);
const endOfDayIso = (dateStr) => new Date(`${dateStr}T23:59:59`).toISOString(); // phone's timezone
const inWeeks = (n) => toDateInput(new Date(Date.now() + n * 7 * 864e5));

// ---------------- sign-in session (issue #28) ----------------
// People stay signed in until they log out. supabase-js keeps the session (a short-lived access
// token plus a long-lived refresh token) in localStorage and swaps an expired access token for a
// new one with the refresh token. That swap can fail for two very different reasons:
//   - temporary (no network, Supabase answering 5xx): supabase-js keeps the session, and we show
//     "can't reach the server" (or the screen's usual error) and try again later;
//   - Supabase says the refresh token is no longer valid (invalid_grant, refresh_token_not_found,
//     session_not_found, ...): supabase-js removes the session, and we show log-in with
//     "Please log in again".

/** An API call that failed. `status` is the HTTP status, or 0 when no response arrived at all
 * (offline, server unreachable, connection dropped). `message` is ready to show the user. */
class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
/** The Supabase client, with the session kept in localStorage and refreshed automatically. */
function newSupabaseClient(cfg) {
  return window.supabase.createClient(cfg.supabase_url, cfg.supabase_publishable_key, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    global: { fetch: supabaseFetch },
  });
}
/** The fetch function supabase-js uses. A 429 ("too many requests") answer to a token refresh
 * is temporary, but supabase-js treats every 4xx there as "this refresh token is dead" and signs
 * out. Passed on as a 503 it counts as a server error: supabase-js keeps the session, retries. */
async function supabaseFetch(input, init) {
  const res = await fetch(input, init);
  const url = String(input?.url ?? input);
  if (res.status !== 429 || !url.includes("grant_type=refresh_token")) return res;
  return new Response(await res.text(), { status: 503, statusText: "Service Unavailable", headers: res.headers });
}
/** The ApiError for a refresh that failed for a temporary reason, or null when the refresh
 * failed because Supabase refused the refresh token (supabase-js has then signed out). Temporary:
 * no response or a 5xx (supabase-js's own isAuthRetryableFetchError()), and a refresh result
 * supabase-js threw away because the saved session changed meanwhile (another tab, a sign-out):
 * that says nothing about the refresh token, so never sign out for it. */
function refreshFailure(error) {
  if (error?.name === "AuthRefreshDiscardedError") return new ApiError(t("common.err.network"), 0);
  if (error?.name !== "AuthRetryableFetchError") return null;
  return new ApiError(t(error.status ? "common.err.server" : "common.err.network"), error.status || 0);
}
/** The access token for an API call, or null when signed out.
 * getSession() first swaps an access token that has expired (or is about to) for a new one. If
 * that fails for a temporary reason it returns no session but keeps it saved: throw a temporary
 * ApiError then, so the person sees "can't reach the server" and not the log-in screen. */
async function token() {
  const { data, error } = await state.sb.auth.getSession();
  if (data.session) return data.session.access_token;
  const failure = refreshFailure(error);
  if (failure) throw failure;
  return null;
}
/** Makes the next token refresh really go out (#114). After a refresh fails for a temporary
 * reason, supabase-js answers every refresh of the same refresh token from that failure for 60 s
 * without sending anything (its `lastRefreshFailure`), even once the network is back.
 * refreshSession() goes through the same cache, so it doesn't help. Called only when there's a
 * reason to expect a different answer: "Try again" and the offline screen's automatic retries,
 * the phone coming back online, and coming back to the app. supabase-js's own automatic refresh
 * (every 30 s while the app is open) keeps the 60 s pause. Removing the failure never signs
 * anyone out: the next refresh decides, as usual. The field is internal to supabase-js, so
 * tests/js/session_refresh.test.cjs (which loads the vendored copy) checks it still works after
 * an update. */
function forgetFailedRefresh() {
  if (state.sb) state.sb.auth.lastRefreshFailure = null;
}

// ---------------- API ----------------
/** Sends one request to our API and returns the Response when it succeeded (2xx).
 * Throws an ApiError whose message is ready to show when it didn't: no connection, a server
 * error, or the server's own text for a 4xx. api() (JSON) and the Excel export (a file) both use
 * it, so every screen words failures the same way (issue #48).
 * `auth: false` skips the sign-in token, for the one call made before sign-in (/api/config).
 * `timeoutMs` gives up after that long, as if no answer came (status 0): the big button uses it,
 * so a request stuck on bad Wi-Fi is retried rather than waited on (#16). The limit covers the
 * whole call: getting a fresh access token from Supabase, the request, and the refresh and
 * resend after a 401 (review on #122), so the button can't stay disabled for minutes.
 * `signal` is that limit, passed on to the resend after a 401 (callers use `timeoutMs`). */
async function apiFetch(path, { method = "GET", body, retry = true, auth = true, timeoutMs = null, signal = null, onlyIf = null } = {}) {
  if (timeoutMs) return withTimeLimit(timeoutMs, (limit) => apiFetch(path, { method, body, retry, auth, signal: limit, onlyIf }));
  const headers = {};
  // Never name a local `t`: it would hide the translation function t() (issue #9).
  const accessToken = auth ? await beforeDeadline(token(), signal) : null;
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  // A file to upload (FormData) goes as it is: the browser sets its own Content-Type (#38).
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  let res;
  try { res = await fetch(path, { method, headers, body: body === undefined || isForm ? body : JSON.stringify(body), signal }); }
  // fetch only throws when no response arrived (or it was given up on). Its own text ("Failed
  // to fetch") means nothing to a parent (issue #48).
  catch { throw noAnswer(signal); }
  if (res.status === 401 && accessToken) {
    // ``onlyIf``: the request belongs to one person (a tap waiting on the phone, #26). If
    // someone else has signed in meanwhile, refreshing would refresh *their* session and
    // resend with it, and signing out would sign them out: count it as unanswered instead.
    if (onlyIf && !onlyIf()) throw noAnswer(signal);
    if (retry) {
      // Our server refused the access token: get a new one and send the request once more.
      const { data, error } = await beforeDeadline(state.sb.auth.refreshSession(), signal);
      if (data.session) return apiFetch(path, { method, body, retry: false, auth, signal, onlyIf });
      // No network or Supabase down: keep the session; the caller shows "try again" (#28).
      const failure = refreshFailure(error);
      if (failure) throw failure;
    }
    // Either Supabase refused the refresh token, or our server refused even the brand-new access
    // token Supabase just issued (an account that was deactivated). Both are final answers, so
    // sign out (locally: this works offline too), and the log-in screen says why.
    await state.sb.auth.signOut({ scope: "local" });
    throw new ApiError(t("auth.err.loginAgain"), 401);
  }
  // A server error (a crash, Render restarting, a proxy error page) has no message meant for the
  // user ("Internal Server Error", "Bad Gateway"): say so kindly instead (issue #48).
  if (res.status >= 500) throw new ApiError(t("common.err.server"), res.status);
  if (!res.ok) {
    const answer = await res.json().catch(() => ({}));
    const d = answer.detail;
    // Each problem as text: the app's own translation for a code it knows (API_PROBLEM_KEYS),
    // else the server's English text. Each text once: a start and an end refused for the same
    // reason say it once.
    const text = (x) => (API_PROBLEM_KEYS[x.type] ? t(API_PROBLEM_KEYS[x.type]) : String(x.msg || "").replace(/^Value error, /, ""));
    const e = new ApiError(Array.isArray(d) ? [...new Set(d.map(text))].join("; ") : d || res.statusText, res.status);
    // The list itself, for a screen that shows each problem in its place ("Add several", #38).
    if (Array.isArray(d)) e.detail = d;
    // A refused sleep change's fixed code (a 409's `code`), for a screen with its own words for
    // it (the Add / Edit sheet, sleepRefusalText, #112). The message stays the server's text:
    // the big button still tells its refusals apart by it (#16, #163).
    if (typeof answer.code === "string") e.code = answer.code;
    // The invite rate limit's wait as a number (#360), for words in the page's language.
    if (Number.isInteger(answer.retry_after_minutes)) e.retryAfterMinutes = answer.retry_after_minutes;
    throw e;
  }
  return res;
}
/** A 422 problem's fixed `type` the app has its own words for, so every screen that shows an
 *  error's message shows them in the page's language: a sleep time before 2000 (#156), a
 *  baby name with a line break or another control character ("Add your baby", "Add a family",
 *  #246) or with nothing visible (spaces, a zero-width space, #442). Any other problem shows
 *  the server's English text, as before. */
const API_PROBLEM_KEYS = {
  too_early: "when.err.tooEarly",
  control_character: "addBaby.err.controlChar",
  blank_name: "addBaby.err.blank",
};
/** The "no connection" ApiError (status 0) for a request that got no answer. ``timedOut`` is
 *  set when apiFetch's time limit gave up on it: such a request may still reach the server and
 *  be saved, unlike one that failed to connect (the big button's last look, #16). */
function noAnswer(signal) {
  const e = new ApiError(t("common.err.network"), 0);
  e.timedOut = Boolean(signal?.aborted);
  return e;
}
/** Runs ``run(signal)`` with a signal that aborts after ``ms`` milliseconds, and clears the timer
 *  when it's done. apiFetch's time limit and route()'s wait for the sign-in token use it. */
async function withTimeLimit(ms, run) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), ms);
  try { return await run(abort.signal); }
  finally { clearTimeout(timer); }
}
/** ``promise``, or a temporary ApiError (status 0, "no connection") once ``signal`` aborts
 *  first: apiFetch's time limit for steps fetch can't be told to stop (Supabase's token
 *  refresh). Without a signal, the promise as it is. */
function beforeDeadline(promise, signal) {
  if (!signal) return promise;
  return new Promise((resolve, reject) => {
    const giveUp = () => reject(noAnswer(signal));
    if (signal.aborted) return giveUp();
    signal.addEventListener("abort", giveUp, { once: true });
    promise.then(resolve, reject);
  });
}
/** apiFetch() for the usual JSON endpoints: returns the parsed body, or null for 204 No Content. */
async function api(path, options = {}) {
  const res = await apiFetch(path, options);
  if (res.status === 204) return null;
  return res.json().catch(() => ({}));
}
/** True when the failure is likely to pass by itself: no response at all (offline, server
 * unreachable) or a server error (Render restarting or deploying). A 4xx is a real answer. */
function isTemporary(e) {
  return e instanceof ApiError && (e.status === 0 || e.status >= 500);
}
const babyPath = (p = "") => `/api/babies/${state.baby.id}${p}`;
const isParent = () => state.baby?.role === "parent";
const isConsultantAccount = () => state.me?.account_type === "consultant";

// ---------------- invitations in the URL ----------------
function captureInviteFromUrl() {
  const url = new URL(location.href);
  const inv = url.searchParams.get("invite");
  if (inv) {
    store.set("pendingInvite", inv);
    url.searchParams.delete("invite");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }
}
/** The stored invite and what it's for, or null when there's none.
 * The token is deleted only when the server says the invite doesn't exist (404) or is gone (410).
 * A temporary failure is thrown, so route() shows the "can't connect" screen and keeps the token
 * for when the server answers (issue #62); any other error keeps it and carries on without it. */
async function pendingInviteInfo() {
  const inviteToken = store.get("pendingInvite");
  if (!inviteToken) return null;
  try { return { token: inviteToken, ...(await api(`/api/invitations/${encodeURIComponent(inviteToken)}`)) }; }
  catch (e) {
    if (isTemporary(e)) throw e;
    if (e instanceof ApiError && (e.status === 404 || e.status === 410)) store.del("pendingInvite");
    return null;
  }
}
function roleWords(role) { return t(role === "consultant" ? "role.consultantWord" : "role.parentWord"); }

// ---------------- "can't reach the server" (issue #62) ----------------
// When the server can't be reached at boot, a signed-in person used to land on the log-in
// screen, as if signed out. Now they see this screen, which retries by itself (sooner and then
// less often, up to every 30 s), when the phone comes back online, and on "Try again".
// `retrying`: a retry is running, so a call to showOffline() means it failed (#99).
const offline = { retry: null, timer: null, delayMs: 0, retrying: false };
/** Shows the "can't connect" screen; `retry` is the step to run again (connect or route).
 *  After a failed retry the status says "Still can't connect" rather than going blank, so a
 *  tap on "Try again" visibly did something (#99). */
function showOffline(retry) {
  show("offline");
  offline.retry = retry;
  offline.delayMs = Math.min(Math.max(offline.delayMs * 2, 3000), 30000);
  $("offline-status").textContent = offline.retrying ? t("offline.still") : "";
  offline.timer = setTimeout(retryOffline, offline.delayMs);
}
async function retryOffline() {
  const btn = $("offline-retry");
  // A disabled button means a retry is already running (the timer, a tap and the online event
  // can all fire at once).
  if (!offline.retry || btn.disabled) return;
  clearTimeout(offline.timer);
  forgetFailedRefresh(); // a retry must really ask Supabase again (#114)
  busy(btn, true); $("offline-status").textContent = t("offline.trying");
  // The retried step shows the next screen itself: this one again (with a new timer) if the
  // server still can't be reached.
  offline.retrying = true;
  try { await offline.retry(); } finally { offline.retrying = false; busy(btn, false); }
}
/** Called by show() when any other screen opens: stop retrying and start the backoff afresh. */
function stopOfflineRetry() {
  clearTimeout(offline.timer);
  offline.retry = null; offline.delayMs = 0;
}

// ---------------- the loading screen while the server wakes up (issue #137) ----------------
// On the Render free plan a server that has been idle sleeps, and the first request waits for it
// to wake: up to about a minute (staging and the demo account). The loading screen used to show
// only the logo all that time, as if the app were stuck. A normal start takes well under a
// second, so the logo alone comes first (a flash of text would look jumpy); after LOADING_SLOW_MS
// a line says the server is waking up. After LOADING_STUCK_MS it says this is taking longer than
// usual and shows "Try again", which reloads the app: the requests a waking server is holding
// have no time limit, so starting over is the clean way to retry. A request that fails outright
// still opens the "can't reach the server" screen (#62), which retries by itself.
// LOADING_SLOW_MS and LOADING_STUCK_MS are in tuning.js.
const loadingNotice = { slow: null, stuck: null };
/** Starts the two timers above; called once, at boot, while the loading screen shows.
 *  `sinceOpenMs`: how long ago the app was opened (performance.now()). The waits count from
 *  then, because that's what the person sees: when the server is asleep, the service worker
 *  first waits ~3 s for it before opening the saved copy (sw.js), so app.js starts late and the
 *  line should show at once rather than 2.5 s later. */
function startLoadingNotice(sinceOpenMs = 0) {
  loadingNotice.slow = setTimeout(() => { $("loading-text").hidden = false; }, LOADING_SLOW_MS - sinceOpenMs);
  loadingNotice.stuck = setTimeout(() => {
    $("loading-text").textContent = t("loading.stuck");
    $("loading-text").hidden = false;
    $("loading-retry").hidden = false;
  }, LOADING_STUCK_MS - sinceOpenMs);
}
/** Called by show() when any screen opens: the loading screen is gone, so stop its timers. */
function stopLoadingNotice() {
  clearTimeout(loadingNotice.slow);
  clearTimeout(loadingNotice.stuck);
  loadingNotice.slow = loadingNotice.stuck = null;
}

// ---------------- boot / routing ----------------
async function boot() {
  startLoadingNotice(performance.now());
  captureInviteFromUrl();
  await connect();
}

/** Loads the sign-in settings from our server, starts Supabase Auth, then routes. */
async function connect() {
  let cfg;
  try { cfg = await api("/api/config", { auth: false }); }
  catch (e) {
    if (isTemporary(e)) return showOffline(connect);
    cfg = { error: e.message };
  }
  if (!cfg?.supabase_url) {
    show("auth");
    $("config-error").textContent = cfg?.error || t("auth.configError");
    return;
  }
  state.sb = newSupabaseClient(cfg);
  state.sb.auth.onAuthStateChange(onAuthChange);
  // Errors from email links (e.g. expired confirmation link) arrive in the URL hash.
  const hash = new URLSearchParams(location.hash.slice(1));
  if (openedFromInviteEmail(hash)) askForFirstPassword();
  if (hash.get("error_description")) {
    toast(hash.get("error_description").replace(/\+/g, " "));
    history.replaceState(null, "", location.pathname + location.search);
  }
  await route();
}

/** True when the page was opened from a Supabase "Invite user" email (#172). Its button signs
 * the person in (the session arrives in the URL hash, with type=invite) and lands on our invite
 * link, but their new login has no password yet. Read before supabase-js clears the hash. */
function openedFromInviteEmail(hash) {
  return hash.get("type") === "invite" && Boolean(hash.get("access_token"));
}
/** Shows "Choose a password" before the invitation, so the invited person can sign in again
 * later (on another phone, or after logging out). Uses the password-reset screen: saving it
 * goes on to route(), which opens the invitation. */
function askForFirstPassword() {
  state.recovering = state.firstPassword = true;
  setResetMode(true);
}
/** The password screen as "Choose a password" with a name field (after an invite email), or
 * back to the normal "Set a new password". The invited person never saw the sign-up form, so
 * this is where they give the name the family sees. */
function setResetMode(first) {
  const title = $("reset-title"), name = $("reset-name");
  title.dataset.i18n = first ? "reset.inviteTitle" : "reset.title";
  title.textContent = t(title.dataset.i18n);
  name.hidden = !first;
  name.querySelector("input").required = first;
}

/** Supabase Auth events: a password-reset link was opened, a token refresh worked, or the
 * session ended. */
function onAuthChange(event) {
  if (event === "PASSWORD_RECOVERY") { state.recovering = true; show("reset"); }
  // A refresh still running when route() stopped waiting (SIGN_IN_WAIT_MS) has now worked:
  // open the app at once rather than at the offline screen's next retry (#114).
  if (event === "TOKEN_REFRESHED" && !$("view-offline").hidden) retryOffline();
  // Only the Log out button signs out on purpose. Any other sign-out means Supabase refused the
  // session (its refresh token is no longer valid), so the log-in screen says why (#28). Logging
  // out in another tab of the app also lands here and shows the message: accepted, it's rare and
  // the message is still true for this tab.
  // The toast goes too: an Undo must never be sent after signing out (review on #117).
  // So does the "Log out?" question (#261): it was for the person no longer signed in.
  // And the baby details typed or shown (review on #466), for the next person on the phone.
  // And the comments not sent yet (#525): their text, and the Sends still on their way.
  if (event === "SIGNED_OUT") { cancelTap(); stopSync(); $("toast").hidden = true; $("logout-dialog").close(); forgetBabyDetailsForms(); forgetUnsentComments(); state.me = state.baby = null; setBabySex(null); forgetCard(); applyTheme(); showAuth(state.loggingOut ? "" : t("auth.err.loginAgain")); }
}
/** On sign-out, the comments not sent yet go (#525): a failed comment's text would otherwise be
 *  in the next person's box, one tap from being sent under their name. The Sends still on their
 *  way are dropped when they come back (postComment checks state.signOuts). */
function forgetUnsentComments() {
  state.signOuts += 1;
  state.unsentComments.clear();
  state.commentsSending.clear();
}
/** On sign-out, the baby details (#455) typed or shown go: the "About {baby}" sheet closes
 *  (show() doesn't close dialogs, so it would stay over the log-in screen) and "Add a baby"
 *  forgets its answers, so the next person on a shared phone doesn't see them. Without the
 *  language mark, openAddBaby() draws the questions again, in the next person's language. */
function forgetBabyDetailsForms() {
  // A second guard: the dialog's close event comes after state.me is cleared, so
  // onDetailsClosed already stops there; this also keeps it from seeing the old sheet.
  detailsSheet = null; // closed by the sign-out, not a "Not now"
  detailsKnownSaved.clear();
  $("details-dialog").close();
  $("add-baby-form").reset();
  delete $("add-baby-details").dataset.lang;
}

// How long route() waits for the sign-in token before showing "can't reach the server" (#114).
// When an expired access token can't be refreshed, supabase-js retries for about 25 s (8 tries)
// before giving up; a refresh normally takes well under a second, also on a slow phone network.
// Its retries carry on behind the offline screen, and the screen's own retries join them rather
// than sending a second refresh: on first open by waiting for supabase-js's start-up
// (`initializePromise`, which runs that refresh), afterwards through its running-refresh marker
// (`refreshingDeferred`; tests/js/session_refresh.test.cjs checks both). So "Try again" can show
// "Connecting…" for up to SIGN_IN_WAIT_MS (tuning.js, 10 s) while a refresh is still being tried.

async function route() {
  if (state.recovering) return show("reset");
  // token() throws only when an expired access token couldn't be refreshed for a temporary
  // reason (e.g. it expired while the phone was offline), or took longer than SIGN_IN_WAIT_MS:
  // retry, don't ask to log in (#28).
  let signedIn;
  try { signedIn = Boolean(await withTimeLimit(SIGN_IN_WAIT_MS, (limit) => beforeDeadline(token(), limit))); }
  catch { return showOffline(route); }
  if (!signedIn) return showAuth();
  try { state.me = await api("/api/me"); } catch (e) {
    // Only a real "not signed in" answer leads to the log-in screen (apiFetch signs out on 401).
    if (isTemporary(e)) return showOffline(route);
    // A new Supabase login whose email is on an account linked to another one (409, #289):
    // our own words, kept under the log-in form, since a toast is gone before it's read.
    if (e.code === "email_linked_elsewhere") return showAuth(t("auth.err.emailLinkedElsewhere"));
    toast(e.message); return showAuth();
  }
  noticeEmailClash();

  let inv;
  try { inv = await pendingInviteInfo(); } catch { return showOffline(route); }
  if (inv) return showInvite(inv);

  const usable = state.me.babies.filter((b) => b.has_access);
  if (isConsultantAccount()) return openClients();
  if (!usable.length) return openAddBaby();
  const saved = usable.find((b) => b.id === store.get("babyId"));
  // No baby remembered on this phone (Log out deletes it, a new phone never had it): with two
  // or more babies, ask which one rather than guess (#363, Yotam's answer on PR #476).
  if (!saved && usable.length > 1) return openPickBaby(usable);
  openBaby(saved || usable[0]);
}
/** Open ``baby``'s Today, as the current baby (from route() or the "Which baby?" screen). */
function openBaby(baby) {
  state.baby = baby;
  fillBabyList();
  applyTheme(); // the baby's night, now that the baby is known
  openMain(); // Today, also for a consultant: read-only there (#309)
}
/** The "Which baby?" screen (#363): one row per baby with access, as on More's list but none
 *  marked current. A tap opens that baby and remembers it, so the next opening skips this. */
function openPickBaby(babies) {
  state.baby = null;
  setBabySex(null); // no baby yet: the slash form (#549)
  applyTheme(); // no baby yet: the phone's own night, not a previous baby's
  $("pick-baby-list").innerHTML = babyRows(babies, null);
  show("pick-baby");
}
function onPickBabyClick(ev) {
  const row = ev.target.closest(".baby-row");
  const baby = row && state.me?.babies.find((b) => b.id === row.dataset.id);
  if (!baby) return;
  store.set("babyId", baby.id);
  openBaby(baby);
}

/** Show which baby is current (#310): its name on Today's and the Log's top line and above
 *  More's rows, and More's list of babies (only those with access) to switch, the current one
 *  marked with aria-current and a tick, each with its age when the birth date is known.
 *  dir="auto" on each name: a long name is cut with "…" at its own end, also a Latin name in
 *  Hebrew (#73). Replaces the two baby pickers. */
function fillBabyList() {
  setBabySex(state.baby?.sex); // Hebrew texts about the baby say girl or boy (#549)
  for (const id of ["today-baby", "log-baby", "more-baby-name"]) $(id).textContent = state.baby?.name ?? "";
  $("baby-list").innerHTML = babyRows(state.me.babies.filter((b) => b.has_access), state.baby?.id);
}
/** The buttons of a list of babies (More's list, the "Which baby?" screen): each name with its
 *  age when the birth date is known; ``currentId``'s marked with aria-current and a tick. */
function babyRows(babies, currentId) {
  return babies.map((b) => {
    const current = b.id === currentId;
    const age = b.birth_date ? `<span class="baby-age"> · ${babyAge(b.birth_date)}</span>` : "";
    const tick = current ? `<svg class="baby-tick" aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>` : "";
    return `<button type="button" class="more-row baby-row" data-id="${b.id}"${current ? ' aria-current="true"' : ""}>`
      + `<span class="more-text"><span class="baby-name" dir="auto">${escapeHtml(b.name)}</span>${age}</span>${tick}</button>`;
  }).join("");
}
/** A baby's age for the baby list (#310): "7 months", or "3 weeks" under a month (at least
 *  1 week). Whole calendar months since the birth date, counted on this phone's calendar. */
function babyAge(birthDate, now = new Date()) {
  // The API sends a date ("2026-05-20"): read it as that day on this phone's calendar.
  // new Date("2026-05-20") would be UTC midnight, still the day before west of UTC (#331 review).
  const [y, m, d] = String(birthDate).slice(0, 10).split("-").map(Number);
  const born = new Date(y, m - 1, d);
  let months = (now.getFullYear() - born.getFullYear()) * 12 + now.getMonth() - born.getMonth();
  if (now.getDate() < born.getDate()) months -= 1;
  if (months >= 1) return tn("more.ageMonths", months, { n: months });
  const weeks = Math.max(1, Math.floor((now - born) / (7 * 864e5)));
  return tn("more.ageWeeks", weeks, { n: weeks });
}
/** A tap on a baby in More's list: switch to it (as the old pickers did) and show its Today.
 *  Today is shown before the switch: selectBaby() keeps the last-night card's height while the
 *  new baby's numbers load (#108), and it can only measure the card on screen. */
function onBabyListClick(ev) {
  const row = ev.target.closest(".baby-row");
  if (!row) return;
  if (row.dataset.id !== state.baby?.id) { hideUndo(); show("main"); selectBaby(row.dataset.id); }
  openMain();
}
function selectBaby(id) {
  state.baby = state.me.babies.find((b) => b.id === id);
  store.set("babyId", id);
  applyTheme(); // another baby may be in another timezone
  fillBabyList();
  // Forget the previous baby's status, so its button never shows (or acts) for this baby
  // while this baby's status loads, or if loading it fails (#89).
  state.status = null;
  state.statusDrawn = false;
  stopTimer();
  stopStatusRetry();
  cancelTap(); // a big-button retry is for the baby it was tapped for (#16)
  $("big-btn").disabled = true;
  $("big-btn").classList.remove("sleeping");
  $("big-btn").setAttribute("aria-label", t("common.loading"));
  $("big-text").textContent = t("common.loading");
  $("big-icon").innerHTML = "";
  $("view-main").classList.remove("asleep");
  $("status-label").textContent = t("common.loading");
  $("status-timer").innerHTML = "&nbsp;";
  $("status-timer").hidden = false; // keeps its space while the status loads
  $("status-since").hidden = true;
  // The last-night card (on Trends since #311), Today's bars and the "Woke up / Fell asleep
  // earlier" link are the previous baby's too: hide them until this baby's own answers
  // arrive, so a slow or failed request never leaves one baby's numbers under another
  // baby's name (#95).
  holdCardSpace($("dash-main"));
  forgetCard();
  state.todayBars = null;
  drawTodayBars();
  hideEarlierLink();
  hideUnread(); // the previous baby's "n new comments" (#20)
}
/** Empty the last-night card until the selected baby's numbers arrive (#95), but keep its
 *  height (CSS: `.dash.pending` is invisible), so the centred big button doesn't drop while
 *  they load and then come back up: it moves at most once, when the new card is drawn
 *  (#108). A card that was already hidden (no numbers) holds no space. fillDashboard, or a
 *  failed load, ends the hold (releaseCardSpace). */
function holdCardSpace(card) {
  // Measured before emptying it; box-sizing is border-box, so this is the whole box.
  if (!card.hidden) card.style.minHeight = `${card.offsetHeight}px`;
  card.classList.add("pending");
  card.innerHTML = "";
}
/** End holdCardSpace: the card takes its own content's height again (or is hidden). */
function releaseCardSpace(card) {
  card.classList.remove("pending");
  card.style.minHeight = "";
}

/** "Email not updated" (#13, #289): the person changed their email in Supabase to one another
 *  account here already has, so they sign in with the new email but this app keeps the old
 *  one (what their family and consultant see in the family list). Told once per session
 *  (sessionStorage: a reload doesn't repeat it, reopening the app does), as long as the
 *  server says so. */
function noticeEmailClash() {
  const clash = state.me.email_not_updated;
  if (!clash || $("email-clash-dialog").open) return;
  const seenKey = "emailClashSeen";
  try { if (sessionStorage.getItem(seenKey) === clash) return; sessionStorage.setItem(seenKey, clash); }
  catch { /* private mode: shown on every open instead */ }
  $("email-clash-text").innerHTML = t("account.emailNotUpdated", { new: emailHtml(clash), old: emailHtml(state.me.email) });
  $("email-clash-dialog").showModal();
}

// ---------------- auth screens ----------------
/** The log-in / sign-up screen. `notice` (e.g. "Please log in again") is shown under the form
 * on screen: the log-in form, or the sign-up form when an invite link opened the app. */
async function showAuth(notice = "") {
  show("auth");
  const inv = await pendingInviteInfo().catch(() => null);
  const banner = $("invite-banner");
  if (inv && inv.status === "pending") {
    banner.hidden = false;
    banner.innerHTML = t("auth.inviteBanner", { who: isolate(escapeHtml(inv.invited_by || t("common.someone"))), baby: isolate(escapeHtml(inv.baby_name)), role: roleWords(inv.role) });
    $("signup-form").email.value = inv.email;
    $("login-form").email.value = inv.email;
    $("signup-form").querySelector(`input[value="${inv.role === "consultant" ? "consultant" : "parent"}"]`).checked = true;
    setAuthTab("signup");
  } else {
    banner.hidden = true;
  }
  // Only now: setAuthTab empties the error slots, so a notice set before it was lost (QA on #289).
  if (notice) $($("signup-form").hidden ? "login-error" : "signup-error").textContent = notice;
}
function setAuthTab(which) {
  $("tab-login").classList.toggle("active", which === "login");
  $("tab-signup").classList.toggle("active", which === "signup");
  $("tab-login").setAttribute("aria-selected", which === "login");
  $("tab-signup").setAttribute("aria-selected", which === "signup");
  $("login-form").hidden = which !== "login";
  $("signup-form").hidden = which !== "signup";
  $("forgot-form").hidden = which !== "forgot";
  document.querySelector(".tabs").hidden = which === "forgot";
  for (const id of ["login-error", "signup-error", "forgot-error"]) $(id).textContent = "";
}
function authErrorText(e) {
  const m = e?.message || String(e);
  if (/invalid login credentials/i.test(m)) return t("auth.err.wrongCredentials");
  if (/email not confirmed/i.test(m)) return t("auth.err.notConfirmed");
  if (/rate limit|too many/i.test(m)) return t("auth.err.rateLimit");
  return m;
}
function redirectUrl() {
  const inv = store.get("pendingInvite");
  return location.origin + "/" + (inv ? `?invite=${encodeURIComponent(inv)}` : "");
}

async function onLogin(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  busy(btn, true); $("login-error").textContent = "";
  const { error } = await state.sb.auth.signInWithPassword({ email: f.email.value.trim(), password: f.password.value });
  busy(btn, false);
  if (error) { $("login-error").textContent = authErrorText(error); return; }
  f.password.value = "";
  forgetOldDetailsLater();
  await route();
}

async function onSignup(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  busy(btn, true); $("signup-error").textContent = "";
  const email = f.email.value.trim();
  const { data, error } = await state.sb.auth.signUp({
    email, password: f.password.value,
    options: {
      emailRedirectTo: redirectUrl(),
      data: { display_name: f.display_name.value.trim(), account_type: f.account_type.value },
    },
  });
  busy(btn, false);
  if (error) { $("signup-error").textContent = authErrorText(error); return; }
  f.password.value = "";
  if (data.session) return route(); // email confirmation is switched off in Supabase
  // Supabase returns a user with no identities when the email is already registered.
  const existing = data.user && Array.isArray(data.user.identities) && data.user.identities.length === 0;
  $("check-email-title").textContent = t(existing ? "email.existingTitle" : "email.checkTitle");
  // isolate(): an address that starts with digits ("0501234567@…") flipped around its "@" in Hebrew (#44).
  const shown = isolate(escapeHtml(email));
  $("check-email-text").innerHTML = existing
    ? t("email.existingText", { email: shown })
    : t("email.confirmText", { email: shown });
  show("check-email");
}

async function onForgot(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  busy(btn, true);
  const { error } = await state.sb.auth.resetPasswordForEmail(f.email.value.trim(), { redirectTo: location.origin + "/" });
  busy(btn, false);
  if (error) { $("forgot-error").textContent = authErrorText(error); return; }
  $("check-email-title").textContent = t("email.checkTitle");
  $("check-email-text").innerHTML = t("email.resetText", { email: isolate(escapeHtml(f.email.value.trim())) });
  show("check-email");
}

async function onReset(ev) {
  ev.preventDefault();
  const f = ev.target;
  if (f.password.value !== f.password2.value) { $("reset-error").textContent = t("auth.err.passwordsDontMatch"); return; }
  const changes = { password: f.password.value };
  const first = state.firstPassword;
  if (first) changes.data = { display_name: f.display_name.value.trim() };
  const { error } = await state.sb.auth.updateUser(changes);
  if (error) { $("reset-error").textContent = authErrorText(error); return; }
  // Our server reads the name from the sign-in token when it first sees this person, so get
  // a token that has it before the first API call. If that fails, the name can still be
  // changed under Account; never block joining for it.
  if (first) await state.sb.auth.refreshSession().catch(() => {});
  f.reset(); state.recovering = state.firstPassword = false;
  setResetMode(false);
  toast(t("reset.saved"));
  await route();
}

// ---------------- invitations ----------------
function showInvite(inv) {
  show("invite");
  $("invite-error").textContent = "";
  $("invite-switch").hidden = true; // only on the refusal below (showInviteOtherEmail)
  if (inv.status !== "pending") {
    const used = inv.status === "accepted";
    $("invite-title").textContent = t(used ? "invite.usedTitle" : "invite.invalidTitle");
    $("invite-text").textContent = t(used ? "invite.usedText" : "invite.invalidText");
    $("invite-accept").hidden = true;
    $("invite-decline").textContent = t("common.continue");
    return;
  }
  $("invite-title").textContent = t("invite.joinTitle", { baby: isolate(inv.baby_name) });
  // Only the invited email may join (#478): signed in with another one, say so at once instead
  // of offering a Join the server would refuse. The server checks too (403, invite_other_email).
  if (inv.email.toLowerCase() !== signedInEmail().toLowerCase()) return showInviteOtherEmail(inv);
  $("invite-accept").hidden = false;
  $("invite-decline").textContent = t("invite.notNow");
  let text = t("invite.invitedAs", { who: isolate(inv.invited_by || t("common.someone")), role: roleWords(inv.role) });
  if (inv.role === "consultant" && inv.access_until) text += t("invite.accessUntil", { date: fmtDate(inv.access_until) });
  $("invite-text").textContent = text;
  state.invite = inv;
}
/** The email this person is signed in with, as Supabase has it: after an email change that
 *  clashed (#289) our copy (state.me.email) is the old one, and the new one is in
 *  email_not_updated. The server compares an invitation with the same, the sign-in token's. */
function signedInEmail() {
  return state.me.email_not_updated || state.me.email;
}
/** The invitation screen for someone signed in with another email than the invited one
 *  (#478): why they can't join and what to do, no Join button. "Log out and switch account"
 *  (#522) does what the words say in one tap: onSwitchAccount. */
function showInviteOtherEmail(inv) {
  $("invite-accept").hidden = true;
  $("invite-switch").hidden = false;
  $("invite-decline").textContent = t("common.continue");
  $("invite-text").textContent = t("invite.otherEmailRefused", {
    to: isolate(inv.email), me: isolate(signedInEmail()), who: isolate(inv.invited_by || t("common.someone")),
  });
}
async function onAcceptInvite() {
  const inviteToken = store.get("pendingInvite");
  busy($("invite-accept"), true);
  try {
    const baby = await api(`/api/invitations/${encodeURIComponent(inviteToken)}/accept`, { method: "POST" });
    store.del("pendingInvite");
    store.set("babyId", baby.id);
    toast(t("invite.joined", { baby: isolate(baby.name) }));
    await route();
  } catch (e) {
    // The server's check is the one that counts (#478): our copy of the email can be out of date.
    if (e.code === "invite_other_email" && state.invite) return showInviteOtherEmail(state.invite);
    // Cancelled, expired or used meanwhile (410, #555): the same screen as opening the link
    // now would show, built by showInvite itself, with no Join that can only fail again.
    if (INVITE_GONE_STATUS[e.code]) return showInvite({ ...state.invite, status: INVITE_GONE_STATUS[e.code] });
    $("invite-error").textContent = inviteAcceptRefusalText(e);
  }
  finally { busy($("invite-accept"), false); }
}
/** A refused Join's code (410, #555) and the invitation status it means, for showInvite. */
const INVITE_GONE_STATUS = { invite_accepted: "accepted", invite_revoked: "revoked", invite_expired: "expired" };
/** A refused Join that leaves the invitation pending (409, #555), in the app's words; Join
 *  stays, since asking for a new invitation or trying again is the way on. Anything else (no
 *  code, or one this app doesn't know yet) keeps the server's text, so it's never blank. */
function inviteAcceptRefusalText(e) {
  if (e.code === "invite_family_full") {
    return t("invite.familyFull", { who: isolate(state.invite?.invited_by || t("common.someone")) });
  }
  if (e.code === "invite_accept_retry") return t("invite.acceptRetry");
  return e.message;
}
function onDeclineInvite() { store.del("pendingInvite"); route(); }

// ---------------- baby details (#455) ----------------
// Five optional answers per baby: sex, what milk (breast milk / formula / both), how it is given
// (breast / bottle / both), started solids and a free note. The two milk questions were one until
// Yotam split them (24 Dec on #466). The same fields are on "Add a baby" and in the "About {baby}"
// sheet (More → Baby details). Every question can be set back to "Not answered" (the empty option), which the server stores as null.
/** The longest note, as tuning.BABY_DETAILS_NOTE_MAX on the server (counted after trimming;
 *  tests/test_baby_details.py keeps the two equal). */
const BABY_DETAILS_NOTE_MAX = 500;
/** Each question's answers, in the order shown; the values are the API's. */
const DETAIL_CHOICES = {
  sex: ["girl", "boy"],
  milk: ["breast_milk", "formula", "both"],
  feeding: ["breast", "bottle", "both"],
  solids: ["yes", "no"],
};
/** The five fields as HTML, in the app's language, for a form's container. */
function detailsFieldsHtml() {
  const select = (name) => `<label><span>${t(`details.${name}`)}</span><select name="${name}">`
    + `<option value="">${t("details.notAnswered")}</option>`
    + DETAIL_CHOICES[name].map((v) => `<option value="${v}">${t(`details.${name}.${v}`)}</option>`).join("")
    + "</select></label>";
  return select("sex") + select("milk") + select("feeding") + select("solids")
    + `<label><span>${t("details.note")}</span><textarea name="note" dir="auto" rows="3" maxlength="${BABY_DETAILS_NOTE_MAX}"></textarea>`
    + `<span class="hint">${t("details.noteHint")}</span></label>`;
}
/** The request body from a form with detailsFieldsHtml()'s fields: all five keys, null for
 *  "Not answered" (an empty note, or only spaces, too). */
function detailsFromForm(f) {
  const solids = f.elements.solids.value;
  return {
    sex: f.elements.sex.value || null,
    milk: f.elements.milk.value || null,
    feeding: f.elements.feeding.value || null,
    solids: solids === "yes" ? true : solids === "no" ? false : null,
    note: f.elements.note.value.trim() || null,
  };
}
/** Puts the saved answers `d` (GET …/details) into the form's fields. */
function fillDetailsForm(f, d) {
  f.elements.sex.value = d.sex || "";
  f.elements.milk.value = d.milk || "";
  f.elements.feeding.value = d.feeding || "";
  f.elements.solids.value = d.solids === true ? "yes" : d.solids === false ? "no" : "";
  f.elements.note.value = d.note || "";
}

// ---------------- onboarding (parent) ----------------
function openAddBaby() {
  show("add-baby");
  // Back to More for a parent adding another baby (#310); the first one has nowhere to go back to.
  $("add-baby-back").hidden = !state.me?.babies.some((b) => b.has_access);
  $("add-baby-error").textContent = "";
  $("add-baby-form").birth_date.max = toDateInput(new Date());
  // Drawn again only when the language changed, so the answers stay after Back and
  // "Add a baby" again, as the name and birth date do (QA on #466); a save clears all.
  const fields = $("add-baby-details"), lang = document.documentElement.lang;
  if (fields.dataset.lang !== lang) { fields.innerHTML = detailsFieldsHtml(); fields.dataset.lang = lang; }
}
async function onAddBaby(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  busy(btn, true);
  try {
    // The answers go with the baby, even all blank: that counts as answered (#455), so the
    // pop-up for existing babies (slice 2) won't ask about this one.
    const baby = await api("/api/babies", { method: "POST", body: { name: f.name.value.trim(), birth_date: f.birth_date.value || null, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, details: detailsFromForm(f) } });
    f.reset(); store.set("babyId", baby.id);
    await route();
  } catch (e) { $("add-baby-error").textContent = e.message; }
  finally { busy(btn, false); }
}

// ---------------- consultant: clients ----------------
// "Quiet night" (#319, drawing Consultant): each family a row divided by hairlines, a line
// chevron at its end (mirrored in Hebrew by CSS). Restyle only: who sees what is as before.
const CHEVRON_ICON = '<svg class="chev" aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>';
/** The line under a family's name on "My families": "Your baby"; "Access ended {date}" (from
 *  the server's has_access, never a date worked out here); "Access until {date} · {n} days
 *  left" (#318's daysLeftText, display only, on the same line); or "No end date". */
function clientSub(b) {
  if (b.role === "parent") return `<span class="sub">${t("clients.yourBaby")}</span>`;
  if (!b.has_access) return `<span class="sub ended">${t("clients.accessEnded")}${b.access_until ? " " + fmtDate(b.access_until) : ""}</span>`;
  if (!b.access_until) return `<span class="sub">${t("clients.noEndDate")}</span>`;
  return `<span class="sub">${t("clients.accessUntil", { date: fmtDate(b.access_until) })} · ${daysLeftText(b.access_until)}</span>`;
}
function openClients() {
  show("clients");
  $("add-family-result").hidden = true;
  const list = $("client-list");
  const fams = state.me.babies;
  if (!fams.length) {
    list.innerHTML = `<p class="empty">${t("clients.empty")}</p>`;
    return;
  }
  // isolate(), not dir="auto": the name keeps its own order but stays on the list's side,
  // in line with the "access until" line under it (dir="auto" moved English names left in Hebrew, #44).
  list.innerHTML = fams.map((b) => `<button type="button" class="client" data-id="${b.id}"><span class="who">`
    + `<span class="name">${isolate(escapeHtml(b.name))}</span>${clientSub(b)}</span>${CHEVRON_ICON}</button>`).join("");
  list.querySelectorAll(".client").forEach((el) => el.addEventListener("click", () => {
    const b = state.me.babies.find((x) => x.id === el.dataset.id);
    selectBaby(b.id);
    if (!b.has_access) return openFamily(); // to extend access
    openMain(); // Today, read-only for a consultant (#309)
  }));
}
function openAddFamily() {
  show("add-family");
  const f = $("add-family-form");
  f.reset(); $("add-family-error").textContent = "";
  f.access_until.min = toDateInput(new Date(Date.now() + 864e5));
  f.access_until.value = inWeeks(8);
  f.birth_date.max = toDateInput(new Date());
}
async function onAddFamily(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  busy(btn, true); $("add-family-error").textContent = "";
  try {
    const baby = await api("/api/babies", { method: "POST", body: {
      name: f.name.value.trim(), birth_date: f.birth_date.value || null,
      access_until: endOfDayIso(f.access_until.value),
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone } });
    const typed = [f.parent1.value, f.parent2.value].map((x) => x.trim()).filter(Boolean);
    // The same address twice (in any case) gets one invitation: two at once would both be
    // created, and send two emails (review on #177). Addresses are case-insensitive.
    const emails = typed.filter((e, i) => typed.findIndex((x) => x.toLowerCase() === e.toLowerCase()) === i);
    // The address is isolated left-to-right so it reads in order in Hebrew: <bdi> in the result
    // box (HTML), Unicode isolation marks in the toast (plain text).
    const same = emails.length < typed.length;
    const sameText = same ? t("addFamily.sameEmail", { email: `\u2066${emails[0]}\u2069` }) : "";
    const sameHtml = same ? t("addFamily.sameEmail", { email: emailHtml(emails[0]) }) : "";
    // Both at once: each waits for the email to really go (#172), so the consultant waits
    // for the slower one, not for both one after the other.
    const results = await Promise.allSettled(emails.map((email) =>
      api(`/api/babies/${baby.id}/invitations`, { method: "POST", body: { email, role: "parent" } })));
    const failed = [], notSent = [];
    results.forEach((r, i) => {
      // The refusal in the page's language, as the invite form shows it (#360). The address is
      // isolated left-to-right, so in Hebrew it stays before its colon and reason.
      if (r.status === "rejected") failed.push(`\u2066${emails[i]}\u2069: ${inviteRefusalText(r.reason)}`);
      else if (!r.value.email_sent) notSent.push(r.value);
    });
    state.me = await api("/api/me");
    openClients();
    const withNote = (msg) => (sameText ? `${msg} ${sameText}` : msg);
    // Two or more refusals stay longer, to be read (#548); one keeps the plain toast's time.
    if (failed.length) toast(withNote(t("addFamily.addedBut", { errors: refusalsText(failed) })), null, failed.length > 1 ? REFUSALS_TOAST_MS : null);
    else if (!notSent.length) toast(withNote(t(emails.length > 1 ? "addFamily.addedMany" : "addFamily.addedOne")));
    // An invitation whose email didn't go: say so, with its link to copy (#172).
    if (notSent.length) showAddFamilyResult(notSent, sameHtml);
  } catch (e) { $("add-family-error").textContent = e.message; }
  finally { busy(btn, false); }
}

/** "Add a family"'s refusals ("email: reason" each) as one line of the toast (#548): joined
 * by one space, since every coded reason is a sentence with its own full stop ("; " read
 * ".;"). A reason without an end mark (the server's own text, e.g. "Server says no") gets a
 * full stop only when another refusal follows it, so two never run together and one reads
 * exactly as before. */
function refusalsText(failed) {
  return failed.map((s, i) => (i < failed.length - 1 && !/[.!?]$/.test(s) ? `${s}.` : s)).join(" ");
}

/** On "My families" after Add family: the invitations whose email couldn't be sent, each with
 * its link to copy (#172). ``noteHtml``: an extra sentence, already safe HTML (e.g. "same
 * email twice", with the address escaped by emailHtml). */
function showAddFamilyResult(invs, noteHtml = "") {
  const box = $("add-family-result");
  const extra = noteHtml ? ` ${noteHtml}` : "";
  box.innerHTML = `<p>${t("addFamily.added")}${extra}</p>` + invs.map(inviteResultHtml).join("")
    + `<div class="copy"><button class="link" type="button" data-act="dismiss">${t("common.dismiss")}</button></div>`;
  wireCopyButtons(box, invs);
  box.querySelector("[data-act=dismiss]").addEventListener("click", () => { box.hidden = true; });
  box.hidden = false;
}

// ---------------- Today (the main screen) ----------------
// Parents log here. A consultant gets it read-only (#309, #311): the state, the timer, "since"
// and the two bars, with no big button, no links under it, no invite card, no where/how chips
// and no question. The "Last night" card is on Trends for everyone (#311).
const PARENT_ONLY_TODAY = ["big-btn", "earlier-btn", "manual-btn", "fix-start-btn"];
async function openMain() {
  show("main");
  const parent = isParent();
  for (const id of PARENT_ONLY_TODAY) $(id).hidden = !parent;
  drawBigLinks(state.status?.is_sleeping);
  offerSleepTags(null); // the chips belong to the wake-up just logged here, not to a later visit (#21)
  // Before the status, not after it: from the first moment on a newly selected baby, the
  // previous baby's card must be out of sight and out of reach (#257).
  refreshInviteCard(); // parents only (it checks)
  await refreshStatus();
  if (parent) syncTaps(); // taps kept on the phone while offline go now (#26)
  refreshUnread(); // "n new comments" (#20)
  checkPrompt(); // "Was this right?" / "Did you forget…?" (#30); parents only (it checks)
}
/** The second link under the big button, by the state (#311), for a parent only: awake, "Add a
 *  past sleep"; asleep, "Fix start time" (the running sleep's start). ``asleep`` unknown
 *  (no status yet): the awake one. */
function drawBigLinks(asleep) {
  const parent = isParent();
  $("manual-btn").hidden = !parent || asleep === true;
  $("fix-start-btn").hidden = !parent || asleep !== true;
}
// After a failed status, one automatic retry STATUS_RETRY_MS after (tuning.js, #96); then "Try
// again" waits for a tap (or for coming back to the app), so a phone that's offline isn't hammered.
/** Load the selected baby's status, then draw the button, and load the bars. ``auto``: this
 *  is the automatic retry, which doesn't schedule another one. ``quiet``: a failure (and its
 *  retry's) shows no error toast, so the caller's own toast stays (a dropped tap's, #263). */
async function refreshStatus({ auto = false, quiet = false } = {}) {
  stopStatusRetry();
  // The very first load, before the button shows anything (the app just opened, #431): nothing
  // to tap until it loads, as after a baby switch (#89). renderStatus or showStatusFailed
  // frees the button. Once something is shown it stays tappable during a reload: a status
  // (see the failure path below), or "Try again" during the automatic retry, coming back to
  // the app or a sync's reload, so a hung retry never leaves a button that can't be tapped.
  if (!state.statusDrawn) $("big-btn").disabled = true;
  const stale = startRequest("status");
  let status;
  try { status = await api(babyPath("/sleep/status")); }
  catch (e) {
    if (stale()) return;
    if (!quiet) toast(e.message);
    // Offline or failing: no bars (#311). The button still works: it queues the tap (#26).
    state.todayBars = null;
    drawTodayBars();
    // A status already on screen (e.g. a refresh on coming back to the app, or a press the
    // server refused) stays usable; with none (after a baby switch or a logged press), the
    // button offers "Try again". A press that failed on a network error may still have
    // reached the server; keeping the old status is safe, as the server refuses a wrong
    // start/stop with 409 ("already sleeping" / "not sleeping").
    // Taps waiting on the phone (#26) give a status even when none could be loaded.
    state.status = withQueued(state.status);
    if (state.status) return renderStatus();
    showStatusFailed();
    // Only while the main screen is shown: show() for another screen cancels the retry,
    // but it may have run before this answer arrived (review on #107).
    if (!auto && !$("view-main").hidden) state.statusRetry = setTimeout(() => { state.statusRetry = null; refreshStatus({ auto: true, quiet }); }, STATUS_RETRY_MS);
    return;
  }
  // Never keep another baby's status: the big button acts on state.status (#89).
  if (stale()) return;
  state.status = withQueued(status); // with any taps still waiting on the phone (#26)
  renderStatus();
  loadTodayBars();
}
/** Hide the "Woke up / Fell asleep earlier" link (its text depends on the status) and
 *  empty it, until renderStatus draws it for the selected baby (#95). It keeps its space
 *  (CSS: visibility), so nothing below jumps. The second link goes back to "Add a past sleep",
 *  which needs no status. */
function hideEarlierLink() {
  const link = $("earlier-btn");
  link.classList.add("pending");
  link.textContent = "";
  drawBigLinks(null);
}
function stopStatusRetry() { clearTimeout(state.statusRetry); state.statusRetry = null; }
/** The status didn't load (#96): instead of staying disabled on "Loading…", the big button
 *  says "Try again" and a tap reloads the status. Without a status it can't log anything
 *  (it doesn't know whether the baby is asleep), and the "…earlier" link stays hidden. */
function showStatusFailed() {
  state.status = null;
  state.statusDrawn = true;
  stopTimer();
  const btn = $("big-btn");
  btn.disabled = Boolean(state.tap); // still saving a tap: no second one meanwhile (#16)
  btn.classList.remove("sleeping");
  $("view-main").classList.remove("asleep");
  btn.setAttribute("aria-label", t("main.retryAria"));
  $("big-text").textContent = t("main.retry");
  $("big-icon").innerHTML = bigIcon("retry");
  $("status-label").textContent = t("main.statusFailed");
  $("status-timer").innerHTML = "&nbsp;";
  $("status-timer").hidden = false;
  $("status-since").hidden = true;
  hideEarlierLink();
  renderSyncStatus();
}
// The big button's icons (#311): thin line drawings in the button's own colour (currentColor),
// so night mode turns them red and amber with the rest; no emoji. Drawn from the reference
// screens (docs/design/quiet-night/).
const BIG_ICONS = {
  moon: '<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>',
  sun: '<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  retry: '<svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v4.5h-4.5"/></svg>',
};
/** The big button's icon ("moon", "sun" or "retry") as SVG markup (fixed strings, no input). */
function bigIcon(name) { return BIG_ICONS[name]; }
/** The line under Today's timer for the instant ``iso``: "since 06:00", or with the day first
 *  when it isn't plainly recent (earlierDay's rule): "since Monday 21/12/2026 06:00" (#222).
 *  Without the day, a wake-up three days ago read as this morning over a 91-hour timer. */
function sinceText(iso) {
  const day = earlierDay(Date.parse(iso), Date.now(), tz());
  const time = fmtTime(iso);
  return day ? t("main.sinceDay", { day: fmtFullDay(day), time }) : t("main.since", { time });
}
function renderStatus() {
  const s = state.status, btn = $("big-btn"), asleep = s.is_sleeping;
  state.statusDrawn = true;
  // A status reload while a tap is still being saved (e.g. coming back to the app during the
  // retry's wait) must not free the button for a second tap (#16).
  btn.disabled = Boolean(state.tap);
  // Filled "Start sleep" while awake; outlined "Wake up" on the darker page while asleep (#311).
  btn.classList.toggle("sleeping", asleep);
  $("view-main").classList.toggle("asleep", asleep);
  $("big-text").textContent = t(asleep ? "main.wakeUp" : "main.sleep");
  $("big-icon").innerHTML = bigIcon(asleep ? "sun" : "moon");
  btn.setAttribute("aria-label", t(asleep ? "main.ariaStop" : "main.ariaStart"));
  $("earlier-btn").textContent = t(asleep ? "main.earlierWake" : "main.earlierSleep");
  $("earlier-btn").classList.remove("pending");
  drawBigLinks(asleep);
  stopTimer();
  const since = asleep ? s.current.start_at : s.last_woke_at;
  // "Awake" / "Asleep", and "since 19:42" under the timer (#311); an empty log says so. The
  // "since" line is written by tick() below, as the day it names can appear while Today is open.
  $("status-label").textContent = since ? t(asleep ? "main.asleep" : "main.awake") : t("main.noSleepYet");
  $("status-since").textContent = "";
  $("status-since").hidden = !since;
  // The first day (#317): a short line on what to do; a consultant can't tap, so not for them.
  $("status-first").hidden = Boolean(since) || !isParent();
  // An empty log has no duration: "No sleep logged yet" alone, as in the reference screen.
  $("status-timer").hidden = !since;
  // The timer shows whole minutes, rounded down (12 min 59 s is "12m"), so it changes once a
  // minute; the running bar and the "now" mark move on the clock's minute. Checked every
  // second, so neither is ever a minute late.
  let shownMin = null, shownClock = null;
  const tick = () => {
    const min = since ? Math.floor((Date.now() - Date.parse(since)) / 6e4) : null;
    if (min !== shownMin) {
      shownMin = min;
      if (since) {
        $("status-timer").textContent = fmtDur(Math.max(0, min));
        // Each minute, so at 07:00 "since 06:00" (yesterday's) becomes "since Monday …" (#222).
        $("status-since").textContent = sinceText(since);
      } else $("status-timer").innerHTML = "&nbsp;";
    }
    const clock = Math.floor(Date.now() / 6e4);
    if (clock !== shownClock) { shownClock = clock; drawTodayBars(); }
  };
  tick(); state.timer = setInterval(tick, 1000);
  renderSyncStatus();
}

// ---------------- Today's bars (#311) ----------------
// Today's and yesterday's sleep days as two bars, 07:00 to 07:00 (static/todaybars.js places
// the sleeps), and yesterday's numbers under them, from yesterday's GET /stats row as they are
// (#92: the app never adds up the log's durations for them). For parents and consultants.

/** Load the sleeps of yesterday's and today's sleep days (GET /sleep?since=07:00 at the start
 *  of yesterday's) and the last week's stats, then draw the bars. A failed request hides them. */
async function loadTodayBars() {
  const stale = startRequest("todayBars");
  const babyId = state.baby?.id;
  const { since, today } = todayBars([], Date.now(), tz());
  let rows, stats;
  try {
    [rows, stats] = await Promise.all([
      api(babyPath(`/sleep?since=${encodeURIComponent(since)}`)),
      api(babyPath(`/stats?days=${DASH_DAYS}`)),
    ]);
  } catch {
    if (stale()) return;
    state.todayBars = null;
    drawTodayBars();
    return;
  }
  if (stale()) return;
  state.todayBars = { babyId, rows, daily: stats.daily, day: today.date };
  drawTodayBars();
}
/** Draw the bars from the last load at the time now (the running sleep grows to now), or hide
 *  them when there is nothing loaded for the baby on screen. When the sleep day has turned
 *  (07:00 on the baby's clock) since that load, load again: the new yesterday's numbers come
 *  from a fresh GET /stats (review on #335). Until it answers, the old load is drawn. */
function drawTodayBars() {
  const box = $("today-bars"), data = state.todayBars;
  if (!data || data.babyId !== state.baby?.id) { box.hidden = true; return; }
  const bars = todayBars(data.rows, Date.now(), tz());
  if (bars.today.date !== data.day) { data.day = bars.today.date; loadTodayBars(); }
  // Rewritten only when the hours change (on a day of a clock change), not every minute.
  const ticks = bars.ticks.map((x) => `<span style="left:${x.at}%">${x.label}</span>`).join("");
  if ($("bar-ticks").innerHTML !== ticks) $("bar-ticks").innerHTML = ticks;
  drawBarTrack($("bar-today"), bars.today.segments, bars.today.marker);
  drawBarTrack($("bar-yesterday"), bars.yesterday.segments, null);
  // An empty Today says so at its end; an empty Yesterday says so in the line under it.
  $("bar-today-note").textContent = bars.today.segments.length ? "" : t("today.noNaps");
  const line = yesterdayText(yesterdayLine(data.daily, bars.yesterday.date, !bars.yesterday.segments.length));
  $("yesterday-line").textContent = line ?? "";
  $("yesterday-line").hidden = !line;
  box.hidden = false;
}
/** One bar's pieces (nap: violet, night: grey, by the row's own flag) and, on Today's, the
 *  mark at now. Positions are percentages from the bar's left end: time runs left to right in
 *  Hebrew too, like the Trends charts' time axis (the rows themselves are mirrored). */
function drawBarTrack(el, segments, marker) {
  el.innerHTML = barSegmentsHtml(segments) + (marker == null ? "" : `<span class="bar-now" style="left:${marker}%"></span>`);
}
/** A bar's pieces (todaybars.js segments) as HTML: Today's bars and the log's week (#312).
 *  Coloured by CSS only (--chart-naps, --chart-night), so night mode turns them red and amber. */
function barSegmentsHtml(segments) {
  return segments.map((x) => `<span class="bar-seg ${x.night ? "night" : "nap"}${x.running ? " running" : ""}" style="left:${x.left}%;width:${x.width}%"></span>`).join("");
}
/** "3 naps 3h 03m · night 11h 10m · 1 waking", or "no naps", from yesterdayLine's numbers;
 *  null for no line. While that night is still running (no night numbers yet): naps only. */
function yesterdayText(n) {
  if (!n) return null;
  const parts = [n.naps_count ? tn("today.naps", n.naps_count, { n: n.naps_count, dur: fmtDur(n.nap_min_total) }) : t("today.noNaps")];
  if (n.night_sleep_min != null) {
    parts.push(t("today.night", { dur: fmtDur(n.night_sleep_min) }));
    if (n.night_wakings != null) parts.push(tn("today.wakings", n.night_wakings, { n: n.night_wakings }));
  }
  return parts.join(" · ");
}
function stopTimer() { clearInterval(state.timer); state.timer = null; }
/** Stop the running sleep (isSleeping) or start a new one, then toast. `at` is an ISO time, or
 *  null for "now" by the server's clock. The server refuses a time in the future (#11), so a
 *  phone whose clock runs fast can't log one (the big button then resends without it, #16).
 *  Throws the server's message (e.g. an overlap) for the caller to show.
 *  ``undo``: after a stop that ended a seconds-long sleep, the toast offers Undo (the big
 *  button, #76; not the "Earlier…" sheet). ``babyId``: the baby to log for (the big button
 *  passes the one it was tapped for); ``timeoutMs``: see apiFetch. */
async function logStartOrStop(isSleeping, at = null, { undo = false, babyId = state.baby.id, timeoutMs = null } = {}) {
  toastLogged(isSleeping, await postStartOrStop(isSleeping, at, { babyId, timeoutMs }), undo);
}
/** POST /sleep/stop (isSleeping) or /sleep/start for ``babyId``, with ``at`` if given; returns
 *  the saved sleep. */
function postStartOrStop(isSleeping, at, { babyId, timeoutMs = null, atLimit = false, sleepId = null, onlyIf = null }) {
  let body;
  if (at) {
    body = { at };
    // atLimit: the late WAKE UP popup's "At the automatic stop time" (#189), with ``at`` = the
    // limit. The server then saves that end as an automatic stop ("Was this right?" follows).
    if (atLimit) body.at_limit = true;
    // sleepId: a waiting WAKE UP's sleep (the offline queue, Yotam on #231): the server ends
    // only that one, never a newer sleep the other parent started meanwhile.
    if (isSleeping && sleepId) body.sleep_id = sleepId;
  }
  return api(`/api/babies/${babyId}/sleep/${isSleeping ? "stop" : "start"}`, { method: "POST", body, timeoutMs, onlyIf });
}
/** The "Sleep started" / "Woke up — logged" toast for a saved start or stop, with Undo after a
 *  big-button WAKE UP that ended a seconds-long sleep (#76). */
function toastLogged(isSleeping, sleep, undo) {
  const offer = undo && isSleeping && isMistap(sleep);
  toast(t(isSleeping ? "main.wokeLogged" : "main.sleepStarted"),
    offer ? { label: t("toast.undo"), run: () => undoMistap(sleep) } : null);
  offerSleepTags(isSleeping && !offer ? sleep : null); // where/how chips after a wake-up (#21)
}

// ---------------- Undo a SLEEP → WAKE UP double tap (#76) ----------------
// Yotam (6 Dec): fix the seconds-long "nap" with an undo, not a stats rule. So only a WAKE UP
// that ended a sleep under a minute old gets Undo, and Undo removes that sleep: nothing is
// saved. No Undo after SLEEP, and none after a real wake-up (#18 kept reopen in the log).
// The minute is MISTAP_MINUTES (tuning.js), the same as MISTAP_MAX in services/sleep.py, which
// refuses anything longer.
/** Whether a just-stopped sleep is a mistaken tap Undo may remove: under a minute, with no
 *  note and no comments (those are only deleted through the log, which asks first, #18). */
function isMistap(sleep) {
  // Each time comes from the phone that tapped (#16): when SLEEP and WAKE UP come from the two
  // parents' phones, the gap between their clocks goes into the length (a 70 s sleep may read
  // as under a minute, or a 50 s one as over). Accepted: Undo is a tap the parent chooses, 8 s.
  // `!= null` first: an open sleep has no duration, and `null < 1` would be true in JS.
  return !sleep.notes && !sleep.comment_count && sleep.duration_minutes != null
    && sleep.duration_minutes < MISTAP_MINUTES;
}
/** Run the Undo: POST /sleep/{id}/discard for the baby the tap was for (the server checks it
 *  again: the most recent sleep, finished, under a minute, nothing added). Then reload what is
 *  on screen, if that baby is still selected. */
async function undoMistap(sleep) {
  logChanged();
  try {
    await api(`/api/babies/${sleep.baby_id}/sleep/${sleep.id}/discard`, { method: "POST" });
    toast(t("main.undoneMistap"));
  } catch (e) { toast(e.message); }
  if (state.baby?.id !== sleep.baby_id) return;
  if (!$("view-main").hidden) await refreshStatus();
  else if (!$("view-log").hidden) await openLog({ keepRange: true });
}
// ---------------- the big button: the phone's tap time, one retry (#16) ----------------
// Yotam (5 Dec): the big button sends the time of the tap on the phone, so a slow request
// (bad Wi-Fi at 03:00, a server waking up) logs when the parent tapped, not when the request
// arrived. If sending fails for a temporary reason (no answer, a timeout, a 5xx), it says so
// and tries once more, a few seconds later, with the same time. If that fails too, the tap is
// kept on the phone and sent later (the offline queue, #26, below cancelTap).
//
// A phone clock that runs fast would send a time in the future, which the server refuses
// (strictly, #11/#109). Then the app sends the tap again without a time, and the server's own
// "now" is used: the tap is still logged, a moment late, instead of refused. Only for those two
// "in the future" refusals (review on #122): a request without a time can never be refused for
// "before the start" or "overlaps" (no stored time is later than the server's now), so falling
// back on those would turn a real conflict (the other parent tapped meanwhile) into a wrong
// saved sleep. They are shown as the server's message, or, on the retry, first checked against
// the first request having landed (see saveTap).
// The waits of a tap (TAP_RETRY_MS, TAP_TIMEOUT_MS, TAP_CHECK_WAIT_MS, TAP_CHECK_TIMEOUT_MS,
// TAP_RECHECK_MS, TAP_MAX_AGE_MS) are in tuning.js, each with what it does.
// The server's messages (services/sleep.py) for a time later than the server's clock.
const FUTURE_REFUSALS = ["Start time cannot be in the future", "Wake-up time cannot be in the future"];
// The server's 409s a retry gets when the first request landed after all (only its answer was
// lost): the start / stop is already done, or the other parent tapped on top of it meanwhile
// (a stop then comes before their new start; a start overlaps the sleep they ended).
const ALREADY_SLEEPING = "Baby is already sleeping", NOT_SLEEPING = "Baby is not sleeping";
const WAKE_BEFORE_START = "Wake-up time must be after the sleep start", OVERLAPS = "Overlaps an existing sleep entry";
// An edit of a sleep's start refused because the sleep has ended meanwhile (an automatic stop
// or the other parent's WAKE UP, #159): services/sleep.py's SLEEP_ENDED_MEANWHILE.
const SLEEP_ENDED_MEANWHILE = "This sleep has already ended";
// The app's words for the two start/stop refusals that have no code yet (#163 may add one), told
// apart by their text like above: what the big button and the "Earlier…" sheet show (#253).
const TAP_REFUSAL_KEYS = new Map([[ALREADY_SLEEPING, "main.tapAlreadyAsleep"], [NOT_SLEEPING, "main.tapNotAsleep"]]);

async function onBigButton() {
  const btn = $("big-btn");
  // A tap is still being saved (or waiting to retry): the button is disabled meanwhile, and
  // this guards a tap that lands before the page redraws. A consultant never has the button.
  if (state.tap || !isParent()) return;
  btn.disabled = true;
  // No status (it failed to load): the button is "Try again" (#96).
  if (!state.status) {
    $("big-text").textContent = t("common.loading");
    $("big-icon").textContent = "";
    $("status-label").textContent = t("common.loading");
    return refreshStatus();
  }
  navigator.vibrate?.(40);
  // The tap time, taken before anything is sent: a slow answer must not move it.
  let tappedAt = Date.now();
  const babyId = state.baby.id, isSleeping = state.status.is_sleeping;
  let at = new Date(tappedAt).toISOString();
  // WAKE UP on a sleep past its automatic-stop limit (#29): ask whether it ended now or at the
  // automatic stop time. "Now" keeps the tap time; "at the limit" sends the limit as the tap's time, so
  // the retry and its "did it land?" check (#122) match it like any other tap. If another read
  // has stopped the sleep meanwhile, the server says "not sleeping" and the app offers to fix
  // the end (fixAutoStop below).
  const pressedAt = tappedAt, sleepId = isSleeping ? state.status.current?.id : null;
  const limit = isSleeping ? state.status.auto_stop_at : null;
  // Only "At the automatic stop time" says so to the server (#189): an exact signal, so a
  // WAKE UP that merely lands within a second of the limit stays a button stop.
  let atLimit = false;
  if (limit && tappedAt >= Date.parse(limit)) {
    const choice = await askOverdue(state.status.current.start_at, limit, tappedAt);
    // Another baby, another screen or signed out meanwhile (cancelTap): that screen draws itself.
    if (state.baby?.id !== babyId || $("view-main").hidden) return;
    // Cancel: nothing sent, the button works again (or "Try again" if a reload failed meanwhile).
    if (!choice) { if (state.status) renderStatus(); else showStatusFailed(); return; }
    if (choice === "limit") at = new Date(limit).toISOString();
    tappedAt = Date.now(); // the retry's age limit counts from the answer, not the question
    atLimit = choice === "limit";
  }
  const tap = { babyId, isSleeping, tappedAt, pressedAt, sleepId, at, atLimit, cancelled: false, timer: null, wake: null };
  state.tap = tap;
  logChanged();
  let result;
  try {
    // Taps already waiting on the phone (#26): this one goes behind them, never ahead (a
    // WAKE UP sent before its SLEEP would be refused). The phone knows it is offline: no
    // point trying. Either way it is sent by the next sync.
    if ((queuedTaps().length || navigator.onLine === false) && keepTap(tap)) {
      result = "queued";
      // Online: send the waiting taps now, this one last, rather than after the backoff.
      if (navigator.onLine !== false) { tap.behind = true; syncTaps(); }
    }
    result ??= await saveTap(tap);
    // Not sent after the retry: keep it on the phone instead of "Not saved. Tap again." (#26).
    if ((result === "failed" || result === "unconfirmed") && keepTap(tap)) result = "queued";
  } finally { if (state.tap === tap) state.tap = null; }
  // Switched baby, left the screen or signed out meanwhile: that screen loads its own status.
  if (tap.cancelled) return;
  // Now out of date: if reloading it fails, "Try again" (#96). Only for the baby pressed
  // for: after a switch meanwhile, the status is the new baby's (review on #107).
  if (result === "saved" && state.baby?.id === tap.babyId) state.status = null;
  await refreshStatus();
  // Another baby chosen, or another screen opened, during that reload: "Not saved. Tap again."
  // there would invite a tap for the wrong baby (review on #122). state.tap is already null
  // then, so cancelTap couldn't stop this one.
  if (state.baby?.id !== tap.babyId || $("view-main").hidden) return;
  if (result === "queued") {
    // The sync started for a tap behind others may have sent it already ("All changes synced").
    if (queuedTaps().length) toast(t(tap.behind ? "sync.queuedBehind" : "sync.queued"), null, 6000);
    return;
  }
  // A WAKE UP whose sleep the app has just stopped automatically (#29): the server never
  // replaces that end with the tap (Yotam on PR #157), so offer to fix it with the tap time.
  if (tap.isSleeping && (result === "ended" || result === "failed") && state.status && !state.status.is_sleeping) {
    const auto = await autoStoppedSleep(tap);
    if (tap.cancelled || state.baby?.id !== tap.babyId || $("view-main").hidden) return;
    // "At the automatic stop time" was chosen, and that is where the app stopped it: done.
    if (auto && tap.at && Date.parse(auto.end_at) === Date.parse(tap.at)) { toastLogged(true, auto, false); return; }
    if (auto) { fixAutoStop(auto, tap.pressedAt); return; }
  }
  // After the status reload, whose own error toast would otherwise replace this one.
  if (result === "failed" || result === "ended") {
    // A WAKE UP whose sleep has ended meanwhile (the other parent ended it, or the last
    // look's read did): the button now reads SLEEP, so "Tap again" would start a new sleep
    // (QA on #29). Say when it ended instead.
    const ended = tap.isSleeping && state.status && !state.status.is_sleeping && state.status.last_woke_at;
    // "ended" without a known end time (the status reload failed): "not asleep" in the
    // app's words, never the server's English (#253).
    toast(ended ? t("main.tapNotSavedEnded", { time: fmtTime(ended) })
      : result === "ended" ? t("main.tapNotAsleep") : t("main.tapNotSaved"), null, 6000);
  }
  // A request that timed out may still be saved later: say so instead of "Not saved", show
  // what the server has now (the reload above), and look once more a little later.
  if (result === "unconfirmed") {
    toast(t("main.tapUnconfirmed"), null, 6000);
    // A second tap ending "Couldn't confirm" replaces the first one's later reload.
    clearTimeout(state.tapRecheck);
    state.tapRecheck = setTimeout(() => {
      state.tapRecheck = null;
      if (state.baby?.id === tap.babyId && !$("view-main").hidden) refreshStatus({ auto: true });
    }, TAP_RECHECK_MS);
  }
}
/** WAKE UP on a sleep past its automatic-stop limit (#29): "This has been running 9h 00m. End it
 *  now, or at the automatic stop time (14:30)?" Resolves to "now", "limit", or null (Cancel, or the sheet
 *  closed another way, e.g. Back or cancelTap). */
function askOverdue(startIso, limitIso, tappedAt) {
  $("overdue-question").textContent = t("overdue.question",
    { dur: fmtDur((tappedAt - Date.parse(startIso)) / 6e4), time: fmtTime(limitIso) });
  $("overdue-limit").textContent = t("overdue.endAtLimit", { time: fmtTime(limitIso) });
  return new Promise((resolve) => {
    state.overdueAnswer = resolve;
    $("overdue-dialog").showModal();
  });
}
/** The sleep a WAKE UP tap was for, if the app has stopped it automatically (#29): the baby's
 *  newest sleep, when it is that sleep and its end_reason is auto_limit. Null otherwise, or
 *  when the check fails (the caller then says "not saved", as before). */
async function autoStoppedSleep(tap) {
  let rows;
  try { rows = await api(`/api/babies/${tap.babyId}/sleep?limit=1`, { timeoutMs: TAP_TIMEOUT_MS }); }
  catch { return null; }
  const s = rows?.[0];
  return s && s.end_reason === "auto_limit" && (!tap.sleepId || s.id === tap.sleepId) ? s : null;
}
/** Answer the overdue question once (a button, or the sheet closing) and close the sheet. */
function answerOverdue(choice) {
  const resolve = state.overdueAnswer;
  state.overdueAnswer = null;
  if ($("overdue-dialog").open) $("overdue-dialog").close();
  resolve?.(choice);
}
/** Send a big-button tap, retrying once after a temporary failure. Returns "saved", "refused"
 *  (the server said no: its message is shown), "failed" (no luck twice, and the tap isn't on
 *  the server: the caller says "Not saved. Tap again."), "unconfirmed" (no luck twice, and it
 *  can't be told whether a request still lands: "Couldn't confirm it was saved") or
 *  "cancelled" (baby switch, another screen, sign-out: cancelTap). After a cancel nothing is
 *  shown any more, not even a late success: it would land on another baby's screen. */
async function saveTap(tap) {
  try { return tapSaved(tap, await sendTap(tap)); }
  catch (e) {
    if (tap.cancelled) return "cancelled";
    if (!isTemporary(e)) return refusedTap(tap, e);
    noteTimeout(tap, e);
  }
  // Shown through the wait, the retry and the last check (a later toast replaces it).
  toast(t("main.tapRetrying"), null, TAP_RETRY_MS + TAP_TIMEOUT_MS + TAP_CHECK_WAIT_MS + TAP_CHECK_TIMEOUT_MS);
  await tapPause(tap, TAP_RETRY_MS);
  if (tap.cancelled) return "cancelled";
  // Too old to send again, but the first try may still have landed (it may have timed out in
  // flight): the last look decides what to say, never a blind "Not saved" (review on #122).
  if (Date.now() - tap.tappedAt > TAP_MAX_AGE_MS) return lastLook(tap);
  try { return tapSaved(tap, await sendTap(tap)); }
  catch (e) {
    if (tap.cancelled) return "cancelled";
    // The first request may have reached the server after all (only its answer was lost):
    // then the retry is refused (see ALREADY_SLEEPING above). It was our own tap if one of the
    // baby's newest sleeps starts (or ended) exactly at the tap time: no duplicate, and no
    // error for a tap that was saved. Otherwise the server's message is shown.
    if (mayHaveLanded(tap, e)) {
      let sleep;
      try { sleep = await tapThatLanded(tap); }
      // Can't tell whether it was ours: the server's "already sleeping" would sound sure.
      catch { return tap.cancelled ? "cancelled" : "unconfirmed"; }
      if (tap.cancelled) return "cancelled";
      if (sleep) return tapSaved(tap, sleep);
    }
    if (!isTemporary(e)) return refusedTap(tap, e);
    noteTimeout(tap, e);
  }
  return lastLook(tap);
}
/** Whether ``e`` is a 409 that a repeated tap gets when its first request landed (see saveTap
 *  above; the offline queue's sync uses it too, #26). Only then is tapThatLanded worth asking. */
function mayHaveLanded(tap, e) {
  const hints = tap.isSleeping ? [NOT_SLEEPING, WAKE_BEFORE_START] : [ALREADY_SLEEPING, OVERLAPS];
  // A waiting WAKE UP that names its sleep (#231) gets "a different sleep is running" when it
  // landed and the other parent started a new sleep after it.
  const landedThenNewer = tap.isSleeping && e?.code === "different_sleep_open";
  return e instanceof ApiError && e.status === 409 && (hints.includes(e.message) || landedThenNewer);
}
/** The server refused the tap. A WAKE UP refused as "not sleeping" is "ended" (no toast yet):
 *  the sleep has ended meanwhile, maybe stopped automatically (#29), and onBigButton says how
 *  after the status reload. Anything else: the refusal in the app's words (#253), "refused". */
function refusedTap(tap, e) {
  if (tap.isSleeping && e instanceof ApiError && e.status === 409 && e.message === NOT_SLEEPING) return "ended";
  toast(startStopRefusalText(e));
  return "refused";
}
/** Both tries failed for a temporary reason. A slow server may still have saved the first one
 *  (it finishes after the app stopped waiting, QA on #122), so look once more, shortly after
 *  and under its own time limit, before saying anything: saved, "failed" when the server
 *  answered and has no such sleep while nothing can still land, else "unconfirmed". */
async function lastLook(tap) {
  await tapPause(tap, TAP_CHECK_WAIT_MS);
  if (tap.cancelled) return "cancelled";
  let sleep = null, checked = false;
  if (tap.at) {
    try { sleep = await tapThatLanded(tap, TAP_CHECK_TIMEOUT_MS); checked = true; } catch { /* unsure */ }
  }
  if (tap.cancelled) return "cancelled";
  if (sleep) return tapSaved(tap, sleep);
  // Not found is only a sure "not saved" when neither try was given up on while in flight.
  return checked && !tap.timedOut ? "failed" : "unconfirmed";
}
/** The tap was saved as ``sleep``: its toast (with Undo after a double tap, #117), unless the
 *  tap was cancelled meanwhile. */
function tapSaved(tap, sleep) {
  if (tap.cancelled) return "cancelled";
  toastLogged(tap.isSleeping, sleep, true);
  return "saved";
}
/** Remember that a try was given up on by the time limit: that request may still land. */
function noteTimeout(tap, e) { if (e.timedOut) tap.timedOut = true; }
/** Wait ``ms``, or less when the tap is cancelled (cancelTap wakes it). */
function tapPause(tap, ms) {
  return new Promise((resolve) => { tap.wake = resolve; tap.timer = setTimeout(resolve, ms); });
}
/** POST the tap with its time and return the saved sleep (no toast: saveTap decides). When
 *  the server refuses that time as in the future (a phone clock that runs fast, see above),
 *  send it once more without a time, unless the tap was cancelled meanwhile (another baby,
 *  another screen, signed out).
 *  Known gap (QA S4-3 on #122): after that fallback the tap has no time of its own, so if the
 *  fallback's answer is lost the retry's 409 can't be matched to it and shows the server's
 *  message; the status reload then shows the truth (one sleep, no duplicate). Matching it
 *  would need the server's clock, which the app doesn't know. */
async function sendTap(tap) {
  const opts = { babyId: tap.babyId, timeoutMs: TAP_TIMEOUT_MS };
  try { return await postStartOrStop(tap.isSleeping, tap.at, { ...opts, atLimit: tap.atLimit }); }
  catch (e) {
    if (!(tap.at && e instanceof ApiError && e.status === 409 && FUTURE_REFUSALS.includes(e.message))) throw e;
    if (tap.cancelled) throw e;
    // From now on (the retry too) the server's clock decides.
    tap.at = null;
    return postStartOrStop(tap.isSleeping, null, opts);
  }
}
/** This tap's sleep if the tap is already saved: among the baby's 2 newest sleeps (the other
 *  parent may have added one on top), a sleep that starts at exactly the tap time (open or
 *  already ended by the other parent) for SLEEP, or that ended at exactly the tap time for
 *  WAKE UP. Null otherwise, or when the tap was sent without a time. Throws (an ApiError) when
 *  the check itself fails. */
async function tapThatLanded(tap, timeoutMs = TAP_TIMEOUT_MS) {
  if (!tap.at) return null;
  const rows = await api(`/api/babies/${tap.babyId}/sleep?limit=2`, { timeoutMs });
  const want = Date.parse(tap.at);
  const same = (iso) => iso != null && Date.parse(iso) === want;
  return (rows || []).find((s) => (tap.isSleeping ? same(s.end_at) : same(s.start_at))) ?? null;
}
/** Stop a big-button tap from retrying (another baby chosen, another screen, signed out): a
 *  retry must never log for a baby or a person no longer on screen. A request already sent
 *  can't be called back; its answer is ignored (no toast). Also drops a pending status
 *  reload after "Couldn't confirm". */
function cancelTap() {
  // The later status reload after "Couldn't confirm" is for the screen the tap was made on.
  clearTimeout(state.tapRecheck); state.tapRecheck = null;
  answerOverdue(null); // and so is the "end it now or at the limit?" question (#29)
  // and the "stopped automatically: when did the baby wake up?" sheet (#29), and the
  // questions about the log (#30): they are about the baby they were asked for.
  if ((when.mode === "fixEnd" || when.mode === "review") && $("when-dialog").open) $("when-dialog").close();
  if ($("prompt-dialog").open) $("prompt-dialog").close();
  const tap = state.tap;
  if (!tap) return;
  tap.cancelled = true;
  clearTimeout(tap.timer);
  tap.wake?.();
  state.tap = null;
  // "Trying again…" would stay up to ~30 s over the next screen, though nothing will be tried
  // (QA on #122).
  hideTapRetrying();
}
/** Take "Couldn't save — trying again…" away once nothing more will be tried. Any other toast
 *  (e.g. the Undo, which hideUndo handles) stays. */
function hideTapRetrying() {
  const box = $("toast");
  if (!box.hidden && box.textContent === t("main.tapRetrying")) { clearTimeout(toast._t); box.hidden = true; }
}

// ---------------- the offline queue: taps kept on the phone (#26) ----------------
// A SLEEP / WAKE UP that couldn't be sent, even after the retry above, is kept in localStorage
// (tapqueue.js) and sent later, in order, with its own tap time: when the phone is back online,
// when the app opens or comes back to the screen, and on a timer meanwhile. The status line
// says "1 change waiting to sync", and the button follows the waiting taps (after a waiting
// SLEEP it offers WAKE UP). Only these two taps are queued, never an edit or a delete.
// No duplicates: a waiting tap that already landed (only its answer was lost) is refused by
// the server with 409, and sendQueued recognises it as this tap, like the retry does.
const tapQueue = new TapQueue(store);
// Waiting taps the server refused, listed on this phone only until dismissed (Yotam on #231).
const droppedTaps = new DroppedTaps(store);
// After a sync that left taps waiting, try again SYNC_RETRY_MS after, doubling each time up to
// SYNC_RETRY_MAX_MS (both in tuning.js).
// forgets: how many times Log out deleted someone's taps (#261); a sync compares it before and after.
const sync = { running: false, timer: null, delayMs: 0, forgets: 0 };

/** The signed-in person's waiting taps, oldest first; only ``babyId``'s if given. */
function queuedTaps(babyId = null) {
  if (!state.me?.id) return [];
  const items = tapQueue.forUser(state.me.id);
  return babyId ? items.filter((i) => i.babyId === babyId) : items;
}
/** ``status`` (the server's, or null) as the selected baby's waiting taps leave it. */
function withQueued(status) {
  return state.baby ? projectStatus(status, queuedTaps(state.baby.id)) : status;
}
/** Keep a big-button tap on the phone. False when it can't be kept (no tap time after the
 *  fast-clock fallback, nobody signed in, Log out running, or a phone that stores nothing):
 *  the caller then says what it said before the queue existed. */
function keepTap(tap) {
  // Log out running: it has just deleted this person's taps (#261), so a tap failing meanwhile
  // isn't kept either. Today the Account sheet is only reached through another screen, which
  // cancels the tap first; this keeps it so if Log out is ever reachable over Today.
  if (!state.me?.id || state.loggingOut || !tap.at) return false;
  // sleepId: the sleep on screen when WAKE UP was tapped (null when that sleep was itself
  // waiting on the phone: the sync names it once its SLEEP is sent).
  const item = tapQueue.add({ userId: state.me.id, babyId: tap.babyId, isSleeping: tap.isSleeping, at: tap.at,
    atLimit: tap.atLimit, sleepId: tap.sleepId });
  if (!item) return false;
  hideTapRetrying();
  if (state.baby?.id === tap.babyId) state.status = withQueued(state.status);
  // The server can't be reached: Today's bars would miss this tap, so they go until the next
  // status that loads (#311).
  state.todayBars = null;
  drawTodayBars();
  renderSyncStatus();
  scheduleSync();
  return true;
}
/** The line under the status: "1 change waiting to sync" for the baby on screen (another
 *  baby's taps are counted on that baby's screen), hidden when nothing waits. */
function renderSyncStatus() {
  const n = state.baby ? queuedTaps(state.baby.id).length : 0;
  const line = $("sync-status");
  line.hidden = !n;
  line.textContent = n ? tn("sync.waiting", n, { n }) : "";
  renderDroppedTaps();
}
/** The notice under it: "1 tap not saved: see the log", with each refused tap's kind, time and
 *  why, for the person signed in and the baby on screen; hidden when there is none. */
function renderDroppedTaps() {
  const list = state.me?.id && state.baby ? droppedTaps.forBaby(state.me.id, state.baby.id) : [];
  $("dropped-taps").hidden = !list.length;
  $("dropped-title").textContent = list.length ? tn("sync.notSaved", list.length, { n: list.length }) : "";
  const ul = $("dropped-list");
  ul.textContent = "";
  for (const x of list) {
    const li = document.createElement("li");
    li.textContent = t("sync.notSavedItem", { kind: t(x.isSleeping ? "main.wakeUp" : "main.sleep"),
      when: `${fmtDay(x.at)} ${fmtTime(x.at)}`, why: t(`sync.why.${x.kind}`) });
    ul.append(li);
  }
}
/** Dismiss: forget this person's not-saved taps for this baby (only on the phone: they were
 *  never on the server). */
function dismissDroppedTaps() {
  if (state.me?.id && state.baby) droppedTaps.dismiss(state.me.id, state.baby.id);
  renderDroppedTaps();
}
/** Try the waiting taps again a little later (unless a try is already planned or running). */
function scheduleSync() {
  if (sync.timer || sync.running) return;
  sync.delayMs = Math.min(Math.max(sync.delayMs * 2, SYNC_RETRY_MS), SYNC_RETRY_MAX_MS);
  sync.timer = setTimeout(syncTaps, sync.delayMs);
}
/** Forget the planned try and start the backoff afresh (signed out: nothing of theirs to send). */
function stopSync() {
  clearTimeout(sync.timer);
  sync.timer = null; sync.delayMs = 0;
}
/** Whether ``item`` belongs to the person signed in now: requests go out with the current
 *  sign-in, so another person's tap must never be sent with it (QA on #231). */
function ownTap(item) { return state.me?.id === item.userId; }
/** Send the waiting taps now (one sync at a time). Then: "All changes synced", or why a tap
 *  was dropped; the status reloaded if anything changed; another try later if some still wait. */
async function syncTaps() {
  clearTimeout(sync.timer); sync.timer = null;
  if (sync.running || !state.me?.id) return;
  const userId = state.me.id, forgets = sync.forgets;
  sync.running = true;
  let result;
  try { result = await syncQueue(tapQueue, userId, sendQueued, FUTURE_REFUSALS, ownTap); }
  finally { sync.running = false; }
  // Listed on the phone for the person who tapped, also if they were signed out meanwhile
  // (a forced sign-out keeps their taps); not once Log out deleted their taps (#261).
  if (sync.forgets === forgets) for (const { item, kind } of result.dropped) droppedTaps.add(item, kind);
  // Signed out meanwhile: nothing of theirs to show. Someone else signed in: their own
  // waiting taps couldn't start while this sync ran, so plan a try for them (QA on #231).
  if (state.me?.id !== userId) { if (state.me) scheduleSync(); return; }
  renderSyncStatus();
  if (result.waiting) scheduleSync(); else sync.delayMs = 0;
  if (!result.sent.length && !result.dropped.length) return;
  // The status on screen may come from a tap just dropped: never kept, also when the reload
  // fails (#263; access ended: 404, or no connection).
  if (state.baby) state.status = statusAfterSync(state.status, state.baby.id, result);
  const dropped = result.dropped.at(-1);
  // Quiet: the drop toast below says what happened; a "Baby not found" from the reload, or
  // from its retry 5 s later, would replace it.
  if (state.baby && !$("view-main").hidden) await refreshStatus({ quiet: Boolean(dropped) });
  // After the reload, whose own error toast would otherwise replace this one.
  if (dropped) toast(t(`sync.dropped.${dropped.kind}`), null, 8000);
  else if (!result.waiting) toast(t("sync.done"));
}
/** Send one waiting tap with its own time; returns the saved sleep. A 409 that is this tap
 *  having landed already (an earlier try whose answer was lost) counts as sent: no duplicate.
 *  Never resent without its time: hours later, the server's "now" would be wrong. */
async function sendQueued(item) {
  const onlyIf = () => ownTap(item); // and never with someone else's session (apiFetch's 401)
  const opts = { babyId: item.babyId, timeoutMs: TAP_TIMEOUT_MS, atLimit: item.atLimit, sleepId: item.sleepId, onlyIf };
  try { return await postStartOrStop(item.isSleeping, item.at, opts); }
  catch (e) {
    // Not for the check either once someone else has signed in: syncQueue then keeps it.
    if (!mayHaveLanded(item, e) || !ownTap(item)) throw e;
    const sleep = await tapThatLanded(item); // a failed check is temporary: kept for later
    if (sleep) return sleep;
    throw e;
  }
}

// ---------------- "Earlier…": fell asleep / woke up X min ago, fix an ongoing start (#17) ----------------
// Parents often notice late ("she fell asleep 20 minutes ago and I forgot to press").
// One sheet, three uses, decided when it opens:
//   "start"     – baby awake: start a sleep in the past     (POST /sleep/start, at)
//   "stop"      – baby asleep: end it in the past           (POST /sleep/stop, at)
//   "editStart" – "Edit start time" on an ongoing sleep     (PATCH /sleep/{id}, start_at only, stays open)
//   "fixEnd"    – a WAKE UP met a sleep the app had just stopped automatically (#29): "When did
//                 the baby wake up?", prefilled with the tap time (PATCH /sleep/{id}, end_at only)
//   "review"    – "Was this right?" about an automatic stop, asked when the app opens (#30):
//                 That's right / Still asleep / a wake-up time (POST /sleep/prompt/review)
const EARLIER_MINUTES = [5, 10, 15, 30];
// earliest: the first allowed time (ms) or null if unknown; strict: the time must be *after* it.
// pressedAt: for "fixEnd", when WAKE UP was tapped (that minute may be picked, though it is now).
// prefill: the real instant (ISO) the picker was filled with; Save with the picker still showing
// it uses this instant, not a re-read of the picker (#120, see onWhenSubmit).
const when = { mode: null, sleep: null, earliest: null, strict: false, busy: false, pressedAt: null, prefill: null };

/** Open the sheet. Pass the ongoing sleep to edit its start; nothing to log a start/stop. */
async function openWhen(sleepToEdit = null) {
  // Fresh status: the other parent may have pressed the button since this screen loaded.
  // Its own kind, so a status refresh meanwhile doesn't cancel the sheet; a baby switch
  // does: the sheet would be for the wrong baby (#89).
  const stale = startRequest("when");
  let st;
  try { st = await api(babyPath("/sleep/status")); } catch (e) { if (!stale()) toast(e.message); return; }
  if (stale()) return;
  state.status = st;
  if (!$("view-main").hidden) renderStatus();
  when.mode = sleepToEdit ? "editStart" : st.is_sleeping ? "stop" : "start";
  when.sleep = sleepToEdit || st.current;
  when.busy = false;
  // Bounds, so we can grey out options and explain the problem before asking the server.
  // The server checks them too: it refuses an overlap and a future start, stop or edited
  // start (#11, _reject_future in services/sleep.py). Our own future check uses the phone's
  // clock, so a phone whose clock runs fast can still send one; the server then refuses it.
  if (when.mode === "stop") {
    when.earliest = new Date(st.current.start_at).getTime(); when.strict = true;
  } else {
    // A start may touch the last wake-up but not go before it. When editing a sleep that
    // isn't the current one any more, we don't know its neighbour: the server decides.
    const known = when.mode === "start" || st.current?.id === sleepToEdit.id;
    when.earliest = known && st.last_woke_at ? new Date(st.last_woke_at).getTime() : null;
    when.strict = false;
  }

  $("when-title").textContent = t(when.mode === "stop" ? "when.stopTitle" : "when.startTitle", { baby: isolate(state.baby.name) });
  $("when-close").hidden = true;
  $("when-pick-label").textContent = t("when.pickTime");
  $("when-cancel").textContent = t("common.cancel");
  $("when-error").textContent = "";
  // "Now" is only offered for start/stop: moving a running sleep's start to "now" would
  // wipe out the sleep so far, which is never the fix a parent is after.
  const minutes = (when.mode === "editStart" ? [] : [0]).concat(EARLIER_MINUTES);
  $("when-options").innerHTML = minutes.map((n) => {
    const ok = whenProblem(Date.now() - n * 6e4) === null;
    return `<button type="button" class="btn-option" data-min="${n}"${ok ? "" : " disabled"}>${n ? t("when.minAgo", { n }) : t("when.now")}</button>`;
  }).join("");
  $("when-options").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => onWhenQuick(Number(b.dataset.min))));

  // The picker, its prefill and its max/min are on the baby's clock, like the status line
  // ("Awake since …") and the error messages (#12).
  // Only minutes before the current one can be picked (Yotam, 5 Dec): "now" has its own
  // button, and anything later is the future. So the picker starts one minute ago.
  const f = $("when-form");
  const lastPickable = new Date(Date.now() - 6e4);
  when.prefill = when.mode === "editStart" ? sleepToEdit.start_at : lastPickable.toISOString();
  f.at.value = toBabyInput(when.prefill);
  f.at.max = toBabyInput(lastPickable);
  f.at.min = when.earliest !== null ? toBabyInput(when.earliest) : "";
  $("when-dialog").showModal();
}

/** A WAKE UP met a sleep the app had just stopped automatically (#29): the server keeps that
 *  end (Yotam on PR #157), so ask "This sleep was stopped automatically at 10:14. When did Mia
 *  wake up?" with the tap time filled in. Save edits the sleep's end (PATCH, so the server's
 *  usual checks apply and end_reason becomes manual); Cancel, ✕ or Back keep the automatic end. */
function fixAutoStop(sleep, pressedAt) {
  when.mode = "fixEnd"; when.sleep = sleep; when.busy = false; when.pressedAt = pressedAt;
  when.earliest = Date.parse(sleep.start_at); when.strict = true;
  $("when-title").textContent = t("when.autoStoppedTitle", { time: fmtTime(sleep.end_at), baby: isolate(state.baby.name) });
  $("when-pick-label").textContent = t("when.wokeAt");
  $("when-cancel").textContent = t("common.cancel");
  $("when-error").textContent = "";
  $("when-options").innerHTML = "";
  $("when-close").hidden = false; // only this question has the ✕ (#159)
  // Both WAKE UP tries may have failed first: their "trying again…" would stay up to ~30 s
  // behind the sheet, though nothing more is tried (#159).
  hideTapRetrying();
  const f = $("when-form");
  when.prefill = new Date(pressedAt).toISOString();
  f.at.value = toBabyInput(when.prefill);
  f.at.max = toBabyInput(Math.max(pressedAt, Date.now()));
  f.at.min = toBabyInput(when.earliest);
  $("when-dialog").showModal();
}

/** Why time `ms` can't be used (a message), or null if it's fine. */
function whenProblem(ms) {
  if (ms > Date.now()) return t("when.err.future");
  if (when.earliest === null) return null;
  if (when.strict ? ms <= when.earliest : ms < when.earliest) {
    // "Was this right?" about an earlier day names the start's day too (#196).
    const startDay = when.mode === "review" ? state.prompt?.started_on : null;
    if (startDay) return t("when.err.beforeStartOnDay", { day: fmtSleepDay(startDay), time: fmtTime(when.earliest) });
    const key = ["stop", "fixEnd", "review"].includes(when.mode) ? "when.err.beforeStart" : "when.err.beforeLastWake";
    return t(key, { time: fmtTime(when.earliest) });
  }
  return null;
}

/** A quick button: log "minutesAgo" minutes before now (phone clock); 0 means the server's "now". */
function onWhenQuick(minutesAgo) {
  if (minutesAgo === 0) return saveWhen(null); // "now": the server's clock
  const ms = Date.now() - minutesAgo * 6e4;
  const problem = whenProblem(ms);
  if (problem) { showSheetError("when-error", problem); return; }
  saveWhen(new Date(ms).toISOString());
}

/** "Save" with a picked time (on the baby's clock, #12): check it, then send it. */
function onWhenSubmit(ev) {
  ev.preventDefault();
  const value = $("when-form").at.value;
  // Still showing its prefill: the prefill's own instant (#120), as the Add/Edit sheet's kept()
  // does. The picker drops seconds and reads a time that happens twice on the night the clocks
  // go back as the first one, so re-reading it would move an untouched time (an hour, in the
  // second pass). A time picked or typed by hand is read from the picker (the first pass).
  const untouched = when.prefill !== null && value === toBabyInput(when.prefill);
  let ms = untouched ? Date.parse(when.prefill) : fromBabyInput(value);
  // The form has `novalidate`, so these messages (from the locale files) show instead of
  // the browser's own tooltips, which aren't translated and can't explain an overlap.
  // Empty, half-typed or not a real time (a 5-digit year, #113): the same message.
  if (Number.isNaN(ms)) { showSheetError("when-error", t("when.err.pickTime")); return; }
  if (when.mode === "review" && Math.floor(ms / 6e4) === Math.floor(Date.parse(when.sleep.end_at) / 6e4)) {
    return answerReview("right"); // the time left as the app stopped it: nothing to change (#30)
  }
  if (untouched) {
    // A real instant from the past (or the WAKE UP tap's): whenProblem below still checks it.
  } else if (when.mode === "fixEnd" && Math.floor(ms / 6e4) === Math.floor(when.pressedAt / 6e4)) {
    // The tap's own minute (the prefill): the exact tap time, which is never in the future.
    ms = when.pressedAt;
  } else if (Math.floor(ms / 6e4) >= Math.floor(Date.now() / 6e4)) {
    // Otherwise a picked time must be before the current minute (by the real clock).
    showSheetError("when-error", t("when.err.pickPast")); return;
  }
  // The picker only has whole minutes, the last wake-up has seconds: picking that same
  // minute means "right when the baby woke", so use the exact wake-up time. That goes for an
  // untouched "Fell asleep earlier…" too (no gap of a few seconds after the wake-up), but not
  // for an untouched Edit start time: the stored start stays as it is.
  const keepStart = untouched && when.mode === "editStart";
  if (when.earliest !== null && !when.strict && !keepStart && Math.floor(ms / 6e4) === Math.floor(when.earliest / 6e4)) {
    ms = when.earliest;
  }
  const problem = whenProblem(ms);
  if (problem) { showSheetError("when-error", problem); return; }
  // Untouched and not moved up to the wake-up: the stored text itself, so an edited start
  // keeps its seconds exactly.
  const at = untouched && ms === Date.parse(when.prefill) ? when.prefill : new Date(ms).toISOString();
  if (when.mode === "review") return answerReview("woke_at", at);
  saveWhen(at);
}

/** Whether an edit of the start of ``sleep`` (open when the sheet opened) was refused because
 *  that sleep has ended since (#159): an automatic stop or the other parent's WAKE UP. The
 *  server says so when it happened during the edit itself; when this phone was simply out of
 *  date, it gives the usual 409 (WAKE_BEFORE_START, an overlap), so the status
 *  is read to tell. False when that read fails: the server's message then shows, as before. */
async function endedMeanwhile(sleep, e) {
  if (!(e instanceof ApiError && e.status === 409)) return false;
  if (e.message === SLEEP_ENDED_MEANWHILE) return true;
  try {
    const st = await api(`/api/babies/${sleep.baby_id}/sleep/status`);
    return st?.current?.id !== sleep.id;
  } catch { return false; }
}
/** Send the chosen time (ISO, or null for "now"); say why in the app's words if the server
 *  refuses it (startStopRefusalText, #253). */
async function saveWhen(at) {
  if (when.busy) return; // a double tap must not log twice
  const sleep = when.sleep;
  when.busy = true;
  $("when-error").textContent = "";
  logChanged();
  let fixed = null; // the sleep whose end "stopped automatically" fixed (#159)
  try {
    if (when.mode === "editStart") {
      await api(babyPath(`/sleep/${when.sleep.id}`), { method: "PATCH", body: { start_at: at } });
      toast(t("when.startUpdated"));
    } else if (when.mode === "fixEnd") {
      fixed = await api(babyPath(`/sleep/${when.sleep.id}`), { method: "PATCH", body: { end_at: at } });
      toast(t("when.endUpdated"));
    } else {
      await logStartOrStop(when.mode === "stop", at);
    }
  } catch (e) {
    if ((when.mode === "editStart" || when.mode === "fixEnd") && isSleepGone(e)) {
      if (!$("when-dialog").open || when.sleep?.id !== sleep.id) return; // closed meanwhile
      closeGoneSleep("comments.sleepGone"); return; // deleted meanwhile (#412)
    }
    if (when.mode === "editStart" && await endedMeanwhile(when.sleep, e)) {
      // The sheet is about a sleep that is no longer running: every retry would be refused
      // again. Close it, say so in plain words, and show what the server has now (#159).
      if (!$("when-dialog").open || when.sleep?.id !== sleep.id) return; // closed meanwhile
      $("when-dialog").close();
      toast(t("when.endedMeanwhile"));
      $("view-log").hidden ? refreshStatus() : openLog({ keepRange: true });
      return;
    }
    showSheetError("when-error", startStopRefusalText(e));
    // A start or stop refused by the server (409: "already asleep", "not asleep", an overlap):
    // the other phone changed the state meanwhile. The sheet keeps its message, and Today behind it reloads quietly, so it
    // never says the opposite (#491). Not on a lost connection: the save may still have landed.
    if ((when.mode === "start" || when.mode === "stop") && e instanceof ApiError && e.status === 409) {
      refreshStatus({ quiet: true });
    }
    return;
  }
  finally { when.busy = false; }
  $("when-dialog").close();
  // That wake-up gets the where/how chips, as a WAKE UP just logged does (#21, #159); not
  // after a baby switch while saving: the card would show on the other baby's screen.
  if (fixed && state.baby?.id === fixed.baby_id && !$("view-main").hidden) offerSleepTags(fixed);
  $("view-log").hidden ? refreshStatus() : openLog({ keepRange: true });
}
// ---------------- questions about the log (#30) ----------------
// When a parent opens the app (or comes back to it), the server may have one question:
//   "review_auto_stop" – "Was this right?" after an automatic stop (#29): the "Earlier…" sheet
//                        in "review" mode (That's right / Still asleep / a wake-up time);
//   "missing_night"    – "No night sleep logged for last night. Add it now?";
//   "forgot_sleep"     – "Awake 6h 10m, longer than usual. Did you forget to log a sleep?".
// The last two use #prompt-dialog; "Add it" opens the Add sheet, prefilled, which then saves
// through the question's endpoint. Whoever answers first resolves it for both parents (the
// server). "Not now" (or closing the sheet) waits until the app is next opened from scratch:
// each question is shown at most once per run (state.promptsShown). Consultants never get one.
// The server's answer when the other parent has answered first (services/prompts.py, 409);
// tests/test_log_prompts.py keeps the two equal.
const ALREADY_ANSWERED = "This question has already been answered";
// The code of the server's 409 for an answer about an automatic stop older than the lookback
// (services/prompts.py REVIEW_TOO_OLD_CODE, #245): closed with its own toast, not "another phone".
const REVIEW_TOO_OLD = "review_too_old";
const promptKey = (p) => `${state.baby.id}:${p.kind}:${p.gap_key}`;
const promptPath = (p) => babyPath(`/sleep/prompt/${p.kind === "missing_night" ? "missing-night" : "forgot-sleep"}`);

/** True when nothing may open over the screen now: Today isn't shown (another screen, the
 *  invitation), a big-button tap is still being saved, or a sheet is open (a question, "Did
 *  she fall asleep?", Add…). The rule for the questions about the log and for "Tell us about
 *  {baby}" (#455): they wait for the next check. */
function mainScreenBusy() {
  return Boolean($("view-main").hidden || state.tap || document.querySelector("dialog[open]"));
}
/** Ask the question the server has for this baby, if any, on the main screen. Quiet on any
 *  failure (the question can wait for the next open), and never over another sheet or while
 *  a big-button tap is still being saved. With no question to ask, "Tell us about {baby}"
 *  may come instead (checkDetailsPrompt, #455): never both in one check. */
async function checkPrompt() {
  if (!isParent() || mainScreenBusy()) return;
  const stale = startRequest("prompt"), changesBefore = state.logChanges;
  let res;
  try { res = await api(babyPath("/sleep/prompt")); } catch { return; }
  const p = res?.prompt;
  // The log changed on this phone while the answer was on its way (a SLEEP tap, an undo, an
  // edit): the server worked the question out before that, so it may no longer apply (#194).
  // Dropped without marking it shown: if it still applies, the next check asks it.
  if (stale() || state.logChanges !== changesBefore) return;
  if (mainScreenBusy()) return;
  if (!p || state.promptsShown.has(promptKey(p))) return checkDetailsPrompt();
  state.promptsShown.add(promptKey(p));
  state.prompt = p;
  if (p.kind === "review_auto_stop") openReview(p);
  else openGapPrompt(p);
}
/** Note a change to the log made on this phone, before it is sent: a SLEEP / WAKE UP tap (also
 *  one kept on the phone to send later), an undo, a sleep added, edited, reopened or deleted.
 *  A question still on its way from the server is then dropped (checkPrompt, #194). */
function logChanged() {
  state.logChanges += 1;
}

/** "We stopped Mia's nap at 14:30, after 3h 00m … When did Mia wake up?" ("… nap on Mon 7 Dec
 *  at 14:30 …" for an earlier day, #196) in the "Earlier…"
 *  sheet: the picker holds the automatic end; "That's right" and "Still asleep" (only when the
 *  server says the sleep can be reopened) are the quick buttons. */
function openReview(p) {
  const sleep = p.sleep;
  when.mode = "review"; when.sleep = sleep; when.busy = false; when.pressedAt = null;
  when.earliest = Date.parse(sleep.start_at); when.strict = true;
  // A stop on an earlier day names its day (#196): beside a running sleep, "at 13:00" alone
  // reads as today. The server decides when (stopped_on, by the sleep-day rules).
  const key = `prompt.review.${p.night ? "night" : "nap"}${p.stopped_on ? "OnDay" : ""}`;
  const day = p.stopped_on ? { day: fmtSleepDay(p.stopped_on) } : {};
  $("when-title").textContent = t(key, { baby: isolate(state.baby.name), ...day, time: fmtTime(sleep.end_at), dur: fmtDur(sleep.duration_minutes) });
  $("when-pick-label").textContent = t("when.wokeAt");
  $("when-cancel").textContent = t("prompt.notNow");
  $("when-close").hidden = true;
  $("when-error").textContent = "";
  const answers = [["right", "prompt.review.right"]].concat(p.can_still_asleep ? [["still_asleep", "prompt.review.stillAsleep"]] : []);
  $("when-options").innerHTML = answers.map(([a, key]) => `<button type="button" class="btn-option" data-answer="${a}">${t(key)}</button>`).join("");
  $("when-options").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => answerReview(b.dataset.answer)));
  const f = $("when-form");
  when.prefill = sleep.end_at;
  f.at.value = toBabyInput(when.prefill);
  f.at.max = toBabyInput(Date.now() - 6e4);
  f.at.min = toBabyInput(when.earliest);
  $("when-dialog").showModal();
}

/** Send the answer to "Was this right?" ("right", "woke_at" with an ISO time, "still_asleep"). */
async function answerReview(answer, wokeAt = null) {
  if (when.busy) return; // a double tap must not answer twice
  when.busy = true;
  $("when-error").textContent = "";
  const sleep = when.sleep;
  const body = { sleep_id: sleep.id, answer, ...(answer === "woke_at" ? { woke_at: wokeAt } : {}) };
  try { await api(babyPath("/sleep/prompt/review"), { method: "POST", body }); }
  catch (e) {
    if (isSleepGone(e)) {
      // The other parent deleted the sleep meanwhile (#537, as on the other sheets, #412). A
      // late answer after the sheet closed or moved to another sleep changes nothing.
      if (!$("when-dialog").open || when.sleep?.id !== sleep.id) return;
      closeGoneSleep("comments.sleepGone"); return;
    }
    if (e.code === REVIEW_TOO_OLD) answer = "tooOld";
    else if (e.message === ALREADY_ANSWERED) answer = "answered";
    // Any other refusal in the app's words when it has them ("already asleep": the other
    // parent tapped SLEEP meanwhile; a coded refusal of the wake-up time), as on the rest of
    // this sheet (#253, #527); else the server's text, as before.
    else { showSheetError("when-error", startStopRefusalText(e)); return; }
  } finally { when.busy = false; }
  $("when-dialog").close();
  toast(t({ right: "prompt.review.kept", woke_at: "when.endUpdated", still_asleep: "sleep.reopened", answered: "prompt.answered", tooOld: "prompt.tooOld" }[answer]));
  refreshStatus();
}

/** "No night sleep logged for last night" / "Awake 6h 10m, longer than usual…": Add it / No. */
function openGapPrompt(p) {
  const night = p.kind === "missing_night";
  $("prompt-question").textContent = night
    ? t("prompt.night.question", { baby: isolate(state.baby.name), day: fmtSleepDay(p.night_date) })
    : t("prompt.forgot.question", { baby: isolate(state.baby.name), dur: fmtDur((Date.now() - Date.parse(p.awake_since)) / 6e4) });
  $("prompt-add").textContent = t("prompt.add");
  $("prompt-no").textContent = t(night ? "prompt.night.no" : "prompt.forgot.no", { baby: isolate(state.baby.name) });
  $("prompt-error").textContent = "";
  $("prompt-dialog").showModal();
}

/** "No": the log is right as it is; not asked again, on either parent's phone. */
async function onPromptNo() {
  const p = state.prompt, btn = $("prompt-no");
  busy(btn, true);
  try { await api(promptPath(p), { method: "POST", body: { gap_key: p.gap_key, answer: "no" } }); }
  catch (e) { if (e.message !== ALREADY_ANSWERED) { $("prompt-error").textContent = e.message; return; } }
  finally { busy(btn, false); }
  $("prompt-dialog").close();
}

/** "Add it": the Add sheet, prefilled with the server's suggestion, saving through the question. */
function onPromptAdd() {
  const p = state.prompt;
  $("prompt-dialog").close();
  openManual(null, p);
}

/** The invite card on Today, from the selected baby's members (parents only). Only the
 *  newest call for the baby still selected may touch the card, its "pending" state or
 *  state.members: a late answer (or error) for the baby shown before a switch, or from an
 *  older call, changes nothing (#257, like startRequest's other answers, #88/#89). */
async function refreshInviteCard() {
  const card = $("invite-card");
  const stale = startRequest("inviteCard");
  if (!isParent() || store.get(`inviteCardDismissed:${state.baby.id}`)) {
    card.classList.remove("pending"); card.hidden = true; return;
  }
  // While this baby's members load, a card on screen stays invisible but keeps its space
  // (CSS: `.nudge.pending`): hiding it for that moment moved the big button down and back
  // up on a baby switch (#108). It can't be tapped while invisible.
  card.classList.add("pending");
  let m;
  try { m = await api(babyPath("/members")); }
  catch { if (!stale()) { card.classList.remove("pending"); card.hidden = true; } return; }
  if (stale()) return;
  state.members = m;
  card.classList.remove("pending");
  card.hidden = true;
  const parents = m.members.filter((x) => x.role === "parent").length;
  const hasConsultant = m.members.some((x) => x.role === "consultant" && x.has_access) || m.invitations.some((i) => i.role === "consultant");
  const partnerInvited = m.invitations.some((i) => i.role === "parent");
  if (parents < 2 && !partnerInvited && m.can_invite_parent) {
    $("invite-card-text").textContent = t("main.invitePartner");
    card.dataset.role = "parent"; card.hidden = false;
  } else if (!hasConsultant && m.can_invite_consultant) {
    $("invite-card-text").textContent = t("main.inviteConsultant");
    card.dataset.role = "consultant"; card.hidden = false;
  }
}

// ---------------- "Last night" card + "today so far" (#32) ----------------
// Every number comes from GET /stats (sleepstats, docs/SLEEP_METRICS.md); this code only
// picks which ones to show and formats them. Read-only, so the consultant sees it too.
// The window (DASH_DAYS) and the complete days an average needs (DASH_MIN_COMPLETE) are in
// tuning.js.
const dashCenter = () => (store.get("dashCenter") === "mean" ? "mean" : "median"); // default: median

/** The baby's calendar date today and yesterday, as "YYYY-MM-DD". */
function calendarDays() {
  const today = dayKey(new Date().toISOString());
  const y = noonUtc(today); y.setUTCDate(y.getUTCDate() - 1);
  return { today, yesterday: y.toISOString().slice(0, 10) };
}

async function renderDashboard(el) {
  forgetCard(); // until this baby's answers arrive (or if they fail), nothing to redraw
  // Only the newest render for the baby still selected may touch the card (#88): each
  // card element is its own kind, so the main screen's and the log's don't cancel out.
  const stale = startRequest(el);
  let data, week, hints;
  // One GET /stats/compare for the card's "This week" block and Trends' headline (#315).
  const weekRequest = api(babyPath("/stats/compare")).then((r) => r.week, () => null);
  showHeadline(weekRequest);
  try {
    // The week comparison (#34) and the data-quality hints (#36) are optional: if only
    // they fail, the card still shows.
    [data, week, hints] = await Promise.all([
      api(babyPath(`/stats?days=${DASH_DAYS}`)),
      weekRequest,
      api(babyPath(`/stats/hints?days=${DASH_DAYS}`)).catch(() => null),
    ]);
  } catch {
    if (stale()) return;
    releaseCardSpace(el);
    el.hidden = true; // the card is extra: never block the screen on it
    syncCenterSwitch(); // no card averages now: the switch is for the charts only
    return;
  }
  if (stale()) return;
  fillDashboard(el, data, week, hints);
}
function fillDashboard(el, data, week, hints) {
  // The card's answers and whose they are, so Trends' median / mean switch (#315) redraws it
  // without fetching (redrawCard), and never for another baby.
  state.dashShown = { babyId: state.baby?.id, el, data, week, hints };
  // The card already says "n of 7 days complete" for the same 7 days; the week block
  // doesn't repeat it when it has nothing else to say (sparse data).
  const cardCount = !!data.summary && data.summary.days === week?.days;
  const unsaved = unsavedStop(hints, { parent: isParent() });
  const html = dashboardHtml(data, unsaved) + (week ? weekHtml(week, cardCount) : "") + hintsHtml(hints, { canEdit: isParent(), baby: isolate(state.baby?.name) });
  releaseCardSpace(el);
  el.hidden = !html;
  el.innerHTML = html;
  syncCenterSwitch();
  // Mean / median: the one switch on Trends (#trends-center, #315) re-fills the card from dashShown.
}

function dashStat(label, value, typical) {
  return `<div class="dash-stat"><dt>${label}</dt><dd>${value}${typical ? `<span class="typical">${typical}</span>` : ""}</dd></div>`;
}

/** The card's HTML, or "" when there's nothing to show (then the card is hidden).
 *  ``unsaved``: an automatic stop shown but not saved yet (``unsavedStop``, #199), which
 *  these numbers leave out; the card then says so under them. */
function dashboardHtml(data, unsaved = null) {
  const { summary: sum, centers, today } = data;
  const { today: calToday, yesterday } = calendarDays();
  const center = dashCenter();
  const showTypical = !!sum && sum.complete_days >= DASH_MIN_COMPLETE;
  // "7-day median: …" / "7-day mean: …" under a number (shared.js). The translate function
  // goes in wrapped, as for the trends screen: app.js only ever calls it (#9).
  const typicalText = (value) => typicalLine((key, vars) => t(key, vars), center, sum.days, value);
  const typ = (key, fmt) => {
    const v = showTypical ? centers[key][center] : null;
    return v == null ? "" : typicalText(fmt(v));
  };
  const parts = [];

  const night = sum && data.daily.find((d) => d.date === sum.end);
  if (night) {
    // "Last night" = the night that started yesterday evening. Until that night is over
    // (SLEEP_METRICS §6) the newest completed night is older, so it's shown with its date.
    const title = sum.end === yesterday ? t("card.lastNight") : t("card.nightOf", { day: fmtSleepDay(sum.end) });
    const val = (v, fmt) => (v == null ? "–" : fmt(v));
    parts.push(`<div class="dash-head"><h3>${title}</h3></div>
      <dl class="dash-grid">
        ${dashStat(t("card.bedtime"), val(night.bedtime, fmtHm), typ("bedtime", fmtHm))}
        ${dashStat(t("card.wokeUp"), val(night.wake_time, fmtHm), typ("wake_time", fmtHm))}
        ${dashStat(t("card.nightSleep"), val(night.night_sleep_min, fmtDur), typ("night_sleep_min", fmtDur))}
        ${dashStat(t("card.wakings"), val(night.night_wakings, fmtNum), typ("night_wakings", fmtNum))}
        ${dashStat(t("card.longest"), val(night.longest_stretch_min, fmtDur), typ("longest_stretch_min", fmtDur))}
      </dl>`);
    const notes = [t("card.complete", { n: sum.complete_days, days: sum.days })];
    if (!showTypical) notes.push(t("card.tooFew"));
    // A night stopped automatically but not saved yet is over in the log the consultant
    // reads (#176): the note below says why the card doesn't have it, not "once it's over".
    if (today.night_pending && !unsaved?.night) notes.push(t("card.pending"));
    parts.push(`<p class="dash-note">${notes.join(" · ")}</p>`);
  }

  const day = today.day;
  if (day && (day.naps_count || today.awake_since)) {
    const title = today.date === calToday ? t("card.todaySoFar") : t("card.daySoFar", { day: fmtSleepDay(today.date) });
    const naps = day.naps_count ? t("card.napsValue", { n: day.naps_count, dur: fmtDur(day.nap_min_total) }) : t("card.noNaps");
    const napsTyp = showTypical && centers.naps_count[center] != null
      ? typicalText(t("card.napsValue", { n: fmtNum(centers.naps_count[center]), dur: fmtDur(centers.nap_min_total[center] ?? 0) }))
      : "";
    const stats = [dashStat(t("card.naps"), naps, napsTyp)];
    if (today.awake_since) {
      stats.push(dashStat(t("card.awakeNow"), fmtDur(today.current_wake_window_min), t("card.since", { time: fmtTime(today.awake_since) })));
    }
    parts.push(`<div class="dash-today"><h4>${title}</h4><dl class="dash-grid">${stats.join("")}</dl></div>`);
  }
  if (parts.length) parts.push(unsavedStopHtml(unsaved));
  return parts.join("");
}

/** Trends' median / mean switch (#315): the card again from its last answers, only if they are
 *  the baby on screen's. A consultant who moved from one family to another never sees the
 *  first family's numbers by tapping the switch. */
function redrawCard() {
  const d = state.dashShown;
  if (d && d.babyId === state.baby?.id) fillDashboard(d.el, d.data, d.week, d.hints);
}
/** Forget the card's answers: while a new render loads, on a baby switch and on signing out. */
function forgetCard() {
  state.dashShown = null;
}

// ---------------- a stop shown but not saved yet (#199) ----------------
// A consultant's read never saves anything, so a forgotten sleep past its automatic stop
// shows stopped in their log (#176) while the card's numbers, from the saved stats, leave it
// out until a parent opens the app. GET /stats/hints already has that stop, marked
// ``running`` (shown, not saved): the card reuses it to say so (Yotam's option 3), in line
// with the hints block (#36). A parent's own read saves the stop first, so they never get it.

/** The automatic stop that is shown but not saved yet, from GET /stats/hints, or null: for
 *  a parent (``parent``), when there is none, or when the hints didn't load. */
function unsavedStop(hints, { parent = false } = {}) {
  if (parent || !Array.isArray(hints?.auto_stopped)) return null;
  return hints.auto_stopped.find((h) => h?.running) ?? null;
}
/** The card's note for ``stop`` (``unsavedStop``), or "" without one. */
function unsavedStopHtml(stop) {
  if (!stop) return "";
  return `<p class="dash-note dash-unsaved">${t(stop.night ? "card.unsavedNight" : "card.unsavedNap")}</p>`;
}

// ---------------- this week vs last week, in plain words (#34) ----------------
// GET /stats/compare (sleepstats.compare) gives every change and whether it is big enough
// to report ("up" / "down") or "same" (below the thresholds in tuning.py, STABLE_*); this
// code only turns them into words. Wording keys: week.<metric>.<up|down|same|none>.

/** "25m" / "1h 05m" for clock times and durations; "0.7" for wakings per night. */
const changeSize = (ch) => (ch.kind === "count" ? fmtNum(Math.abs(ch.diff)) : fmtDur(Math.abs(ch.diff)));

/** One change in plain words: "Night sleep up 48m", "1 more waking a night". Also the Trends
 *  headline's phrases (#315), so the two always say the same. */
function changeText(ch) {
  const dir = ch.direction ?? "none"; // none: a number missing on one side
  const size = dir === "up" || dir === "down" ? changeSize(ch) : "";
  // Wakings are counted: "1 more waking", "2 more wakings" (tn picks the plural form).
  const key = `week.${ch.metric}.${dir}`;
  return ch.kind === "count" && size ? tn(key, Math.abs(ch.diff), { size }) : t(key, { size });
}

/** One comparison: its plain-words lines, or "last week: 2 of 7 days complete" when the
 * earlier period has too few complete days to compare with. */
function comparisonHtml(c) {
  const title = `<h5>${t(`week.vs.${c.against}`)}</h5>`;
  if (!c.enough_data) {
    const short = t(`week.baselineComplete.${c.against}`, { n: c.complete_days, days: c.days });
    return `${title}<p class="dash-note">${short} · ${t("week.tooFew")}</p>`;
  }
  const lines = c.changes.map((ch) => `<li class="change-${ch.direction ?? "none"}">${changeText(ch)}</li>`);
  return `${title}<ul class="dash-changes">${lines.join("")}</ul>`;
}

/** The comparison block under the card: "This week" and how many of its days are
 * complete, then vs last week and vs the last 30 days. With too few complete days this
 * week, one line saying so instead (shared dashboard rule); ``cardCount``: the card above
 * already shows the complete-day count, so it isn't repeated then. */
function weekHtml(week, cardCount) {
  const title = `<h4>${t("week.title")}</h4>`;
  const complete = t("card.complete", { n: week.complete_days, days: week.days });
  if (week.complete_days < week.min_complete_days) {
    const note = cardCount ? t("week.tooFewAlone") : `${complete} · ${t("week.tooFew")}`;
    return `<div class="dash-week">${title}<p class="dash-note">${note}</p></div>`;
  }
  return `<div class="dash-week">${title}<p class="dash-note">${complete}</p>${week.comparisons.map(comparisonHtml).join("")}</div>`;
}

// ---------------- trends screen (#33) ----------------
// Charts of the last 7 / 14 / 30 sleep days from GET /stats (the same numbers as the card,
// sleepstats), with the typical range for the baby's age from GET /stats/typical (staging,
// and production while tuning.TYPICAL_RANGES_IN_PRODUCTION is on). trends.js builds the
// figures; the chart library (Plotly, about 1 MB) is loaded only when this screen first opens, and
// the service worker keeps it for offline use (sw.js, VENDOR_CACHE).
const PLOTLY_SRC = "/vendor/plotly-basic-4.3.1.min.js";
const TRENDS_PERIODS = [7, 14, 30];
// Plotly settings for a phone: no toolbar, no zoom or pan (a swipe scrolls the page), and
// every number is also written above its chart, so nothing is only in the tap-up box.
const PLOTLY_CONFIG = { displayModeBar: false, responsive: true, scrollZoom: false, doubleClick: false };
const trends = { days: 7, data: null, typical: null, plotly: null, figures: null, averages: false };
// Charts are drawn with fixed colours, so when the look changes (night mode) an open trends
// screen is drawn again with the page's new ones.
themeChanged = () => { if (trends.data && trends.plotly && !$("view-trends").hidden) drawTrends(); };
let plotlyLoading = null;

/** The chart library, loaded once with a <script> tag (it sets window.Plotly). A failed
 *  load (offline before it was ever saved) is forgotten, so "Try again" loads it again. */
function loadPlotly() {
  if (globalThis.Plotly) return Promise.resolve(globalThis.Plotly);
  plotlyLoading ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = PLOTLY_SRC;
    s.onload = () => resolve(globalThis.Plotly);
    s.onerror = () => { plotlyLoading = null; s.remove(); reject(new Error("chart library didn't load")); };
    document.head.append(s);
  });
  return plotlyLoading;
}

/** A day under a chart: "Fri" for a week, "4 Dec" for longer windows; days = 0 is the full
 *  "Fri 4 Dec" (in the box a tap shows). */
function trendsTick(d, days) {
  if (days === 0) return fmtSleepDay(d);
  if (days <= 7) return fmtWeekday(d);
  return noonUtc(d).toLocaleDateString(locale(), { day: "numeric", month: "short", timeZone: "UTC" });
}

function openTrends() {
  show("trends");
  $("trends-headline").hidden = true; // until this opening's answer (showHeadline)
  // The "Last night" card first (#32; here since #311, for parents and consultants). Its wake
  // window is "as of" the server's clock: refreshed every minute while Trends is shown (show()
  // stops it on any other screen).
  renderDashboard($("dash-main"));
  clearInterval(state.dashTimer);
  state.dashTimer = setInterval(() => renderDashboard($("dash-main")), 60_000);
  const saved = Number(store.get("trendsDays"));
  trends.days = TRENDS_PERIODS.includes(saved) ? saved : 7;
  loadTrends();
}

/** The headline (#315): this week vs last week, from the card's own GET /stats/compare
 *  (`weekRequest`, renderDashboard: one request per opening, then once a minute with the card;
 *  the 7 / 14 / 30 tabs don't change it). Hidden while Trends opens (openTrends), when the
 *  request fails (null) and when there isn't enough to compare (buildHeadline in trends.js). */
async function showHeadline(weekRequest) {
  const stale = startRequest("headline");
  let week, figures;
  try {
    [week, figures] = await Promise.all([weekRequest, import("/trends.js")]);
  } catch {
    week = null; // trends.js didn't load: the headline is extra, never block the screen on it
  }
  if (stale()) return;
  const box = $("trends-headline");
  const h = week ? figures.buildHeadline(week, { phrase: changeText, translate: (key) => t(key) }) : null;
  box.hidden = !h;
  if (!h) return;
  const label = box.querySelector(".headline-label");
  const small = box.querySelector(".headline-small");
  label.textContent = h.label;
  label.hidden = !h.label;
  box.querySelector(".headline-big").textContent = h.big;
  small.textContent = h.small;
  small.hidden = !h.small;
}

/** Fetch the window (and the typical range), load the chart code, then draw. */
async function loadTrends() {
  const stale = startRequest("trends");
  trends.data = null;
  $("trends-charts").innerHTML = "";
  trends.averages = false;
  syncCenterSwitch();
  $("trends-faded").hidden = true;
  $("trends-retry").hidden = true;
  $("trends-note").textContent = t("common.loading");
  markPressed("trends-days", "days", String(trends.days));
  let data, typical, plotly, figures;
  try {
    [data, typical, plotly, figures] = await Promise.all([
      api(babyPath(`/stats?days=${trends.days}`)),
      // The typical range is extra: without it the charts still show.
      api(babyPath("/stats/typical")).then((r) => r.range, () => null),
      loadPlotly(),
      // A failed dynamic import stays failed in the browser until the page reloads, so
      // "Try again" can't recover this one part. It is unlikely: trends.js is in the
      // service worker's app shell, saved with the other app files at install.
      import("/trends.js"),
    ]);
  } catch {
    if (!stale()) showTrendsFailed();
    return;
  }
  if (stale()) return;
  Object.assign(trends, { data, typical, plotly, figures });
  drawTrends();
}

/** "Couldn't load the charts" with Try again, instead of the charts. */
function showTrendsFailed() {
  $("trends-charts").innerHTML = "";
  trends.averages = false;
  syncCenterSwitch();
  $("trends-faded").hidden = true;
  $("trends-note").textContent = t("trends.loadFailed");
  $("trends-retry").hidden = false;
}

/** The median / mean switch (#315) is shown when it changes something: the charts have an
 *  average line, or the "Last night" card has its averages (also while the charts load or
 *  after they failed, so the card's numbers can still be switched). */
function syncCenterSwitch() {
  const d = state.dashShown;
  const card = d && d.babyId === state.baby?.id ? d.data?.summary : null;
  const cardAverages = !!card && card.complete_days >= DASH_MIN_COMPLETE;
  $("trends-center").hidden = !(trends.averages || cardAverages);
  markPressed("trends-center", "center", dashCenter());
}

/** Show which button of a toggle group is on. */
function markPressed(groupId, attr, value) {
  $(groupId).querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset[attr] === value)));
}

/** Draw (or redraw, after the mean / median toggle) the charts from the data already loaded. */
function drawTrends() {
  const { data, typical, plotly, figures } = trends;
  const center = dashCenter(); // the same choice as the main-screen card, remembered on this phone
  const built = figures.buildTrends(data, typical, {
    center, colors: chartColors(), minComplete: DASH_MIN_COMPLETE, translate: (key, vars) => t(key, vars), fmtDur, fmtHm, fmtNum, fmtTick: trendsTick,
  });
  const box = $("trends-charts");
  box.innerHTML = "";
  if (!built) {
    $("trends-note").textContent = t("trends.noData");
    return;
  }
  const notes = [t("card.complete", { n: built.complete, days: built.days })];
  if (!built.enough) notes.push(t("card.tooFew"));
  $("trends-note").textContent = notes.join(" · ");
  trends.averages = built.enough;
  syncCenterSwitch();
  $("trends-faded").hidden = !built.faded;
  markPressed("trends-center", "center", center);
  try {
    for (const chart of built.charts) {
      const card = document.createElement("section");
      card.className = "trend-card";
      card.dataset.chart = chart.key;
      card.innerHTML = `<h3>${escapeHtml(chart.title)}</h3>${
        chart.center ? `<p class="trend-center">${escapeHtml(chart.center)}</p>` : ""}${
        chart.band ? `<p class="trend-band">${escapeHtml(chart.band)}</p>` : ""}<div class="trend-plot"></div>`;
      box.append(card);
      plotly.react(card.querySelector(".trend-plot"), chart.data, chart.layout, PLOTLY_CONFIG);
    }
  } catch {
    // The library loaded but couldn't draw (a damaged saved copy, an old phone browser):
    // offer Try again rather than leaving half-drawn charts.
    showTrendsFailed();
  }
}

// ---------------- weekly summary (#23) ----------------
// One page a consultant or parent can print, save as PDF or send: this week vs the week
// before, from GET /stats/weekly (sleepstats.summarize, the same numbers as GET /stats and
// GET /stats/compare), and the week's comments. summary.js builds the table and the text;
// the "vs last week" lines are the main-screen card's own (comparisonHtml, #34).
// "Send by email" is a mailto: link: the phone's own mail app opens with the summary filled
// in and the baby's current members as recipients. Our server sends nothing (#172: Render
// blocks SMTP; #177: invitations go through Supabase only).
const weekly = { data: null, members: null, figures: null, share: null, from: "more" };

/** Open the weekly summary. ``from``: "log" from the log's Weekly summary (#313), anything
 *  else (More's row passes its click event) is More; its Back returns there. */
function openWeekly(from) {
  weekly.from = from === "log" ? "log" : "more";
  show("summary");
  loadWeekly();
}
/** "‹ Back" on the weekly summary: to the screen it was opened from. The log comes back on
 *  the week and day it showed. */
function onWeeklyBack() {
  if (weekly.from !== "log") return openMore();
  const log = state.log?.babyId === state.baby?.id ? state.log : null;
  return openLog({ week: log?.last ?? null, day: log?.day ?? null, sameStats: true });
}

/** Fetch the summary (and the members, for the email's recipients), load summary.js, draw. */
async function loadWeekly() {
  const stale = startRequest("weekly");
  weekly.data = null;
  $("weekly").hidden = true;
  $("weekly-actions").hidden = true;
  $("weekly-retry").hidden = true;
  $("weekly-note").textContent = t("common.loading");
  let data, members, figures;
  try {
    [data, members, figures] = await Promise.all([
      api(babyPath("/stats/weekly")),
      // The recipients are extra: without them the email opens with an empty "To".
      api(babyPath("/members")).catch(() => null),
      import("/summary.js"),
    ]);
  } catch {
    if (!stale()) {
      $("weekly-note").textContent = t("weekly.loadFailed");
      $("weekly-retry").hidden = false;
    }
    return;
  }
  if (stale()) return;
  Object.assign(weekly, { data, members, figures });
  drawWeekly();
}

/** "Mon 23 Nov – Sun 29 Nov" for a week from the API. */
const weekRange = (w) => t("weekly.range", { from: fmtSleepDay(w.start), to: fmtSleepDay(w.end) });

/** One comment's parts: its day, night / nap / general note, author (role), and text. */
function weeklyComment(c) {
  const where = c.night == null ? t("weekly.onNote") : t(c.night ? "weekly.onNight" : "weekly.onNap");
  const role = c.author_role ? ` (${t(`role.badge.${c.author_role}`)})` : "";
  return { day: fmtSleepDay(c.sleep_day), where, author: c.author_name, role, body: c.body };
}
/** A comment as one line of the email text: "Thu 3 Dec · nap · Dana (parent): text". */
const commentLine = (c) => `${[c.day, c.where, c.author + c.role].join(" · ")}: ${c.body}`;
/** A comment on the page. The name is typed text inside a line of the page, so isolate();
 *  the comment is a block of typed text, so dir="auto" (#254): a Latin name or note in the
 *  Hebrew page, or the reverse, keeps its punctuation in place. */
function commentHtml(c) {
  const meta = [escapeHtml(c.day), escapeHtml(c.where), `${isolate(escapeHtml(c.author))}${escapeHtml(c.role)}`].join(" · ");
  return `<li><span class="weekly-comment-meta">${meta}</span><span class="weekly-comment-body" dir="auto">${escapeHtml(c.body)}</span></li>`;
}

/** "vs last week" on the page: the card's own lines (comparisonHtml, #34). When this week
 *  has too few complete days to compare, one line says so, as on the card (weekHtml), rather
 *  than "Last week: 7 of 7 days complete · not enough to compare yet". */
function weeklyChangesHtml(thisWeek, c) {
  if (thisWeek.complete_days < c.min_complete_days) {
    return `<h5>${t(`week.vs.${c.against}`)}</h5><p class="dash-note">${t("week.tooFewAlone")}</p>`;
  }
  return comparisonHtml(c);
}

/** The "vs last week" lines as plain text, read from the HTML the card uses (#34), so the
 *  email says exactly what the page shows. */
function changeLines(html) {
  const box = document.createElement("div");
  box.innerHTML = html;
  const items = [...box.querySelectorAll("li")].map((li) => li.textContent);
  return items.length ? items : [...box.querySelectorAll(".dash-note")].map((p) => p.textContent);
}

function drawWeekly() {
  const { data, members, figures } = weekly;
  const table = figures.summaryRows(data, {
    minComplete: DASH_MIN_COMPLETE, translate: (key, vars) => t(key, vars), fmtHm, fmtDur, fmtNum,
  });
  if (!table) {
    $("weekly-note").textContent = t("weekly.noData");
    return;
  }
  $("weekly-note").textContent = "";
  const baby = state.baby?.name ?? "";
  const title = t("weekly.heading", { baby });
  const range = t("weekly.ranges", { current: weekRange(data.this_week), previous: weekRange(data.previous_week) });
  // isolate(): a Latin name keeps its place in the Hebrew heading (#254). The email and
  // share text (`title`) keep the plain name: FSI/PDI marks are invisible on the screen,
  // but some mail apps show them as boxes.
  $("weekly-heading").textContent = t("weekly.heading", { baby: isolate(baby) });
  $("weekly-range").textContent = range;

  // Each value on one line ("3h 23m" never splits, QA on #347); a cell of two values
  // ("3 · 3h 23m", naps) may wrap only at the "·". The text is the same as before.
  const val = (v) => escapeHtml(v).split(" · ").map((p) => `<span class="weekly-val">${p}</span>`).join(" · ");
  const tr = (label, cur, prev, key) =>
    `<tr data-row="${key}"><th scope="row">${escapeHtml(label)}</th><td>${val(cur)}</td><td>${val(prev)}</td></tr>`;
  $("weekly-rows").innerHTML = table.rows.map((r) => tr(r.label, r.current, r.previous, r.key)).join("")
    + tr(t("weekly.complete"), table.complete.current, table.complete.previous, "complete");
  const notes = table.sparse ? [t("weekly.sparse", { min: DASH_MIN_COMPLETE })] : [];
  $("weekly-sparse").textContent = notes.join(" ");
  $("weekly-sparse").hidden = !notes.length;

  const changesHtml = data.changes ? weeklyChangesHtml(data.this_week, data.changes) : "";
  $("weekly-changes").innerHTML = changesHtml;
  $("weekly-changes").hidden = !changesHtml;

  const comments = data.comments.map(weeklyComment);
  // Only the newest comments come (WEEKLY_COMMENTS_MAX on the server); say how many more.
  const moreLine = data.more_comments ? tn("weekly.moreComments", data.more_comments, { n: data.more_comments }) : "";
  $("weekly-comments").innerHTML = comments.length
    ? comments.map(commentHtml).join("") + (moreLine ? `<li class="dash-note">${escapeHtml(moreLine)}</li>` : "")
    : `<li class="dash-note">${escapeHtml(t("weekly.noComments"))}</li>`;
  $("weekly-footer").textContent = t("weekly.footer", { date: fmtDate(new Date().toISOString()) });

  // The same text for the email and the share sheet; the email may be shortened (comments
  // first, never the table), the share sheet always gets it whole.
  const parts = figures.summaryParts(table, {
    title, range, notes, translate: (key, vars) => t(key, vars),
    changes: changesHtml ? changeLines(changesHtml) : [],
    comments: [...comments.map(commentLine), ...(moreLine ? [moreLine] : [])],
  });
  const subject = t("weekly.subject", { baby, range: weekRange(data.this_week) });
  const to = figures.recipients(members?.members);
  try {
    // Phones take long mailto: links; a desktop (Windows above all) may ignore one over
    // about 2,000 characters, so there the cap is lower, with a one-line fallback body.
    const phone = figures.isPhone(navigator, (q) => window.matchMedia?.(q));
    $("weekly-email").href = figures.mailtoHref(
      { to, subject, parts, shortened: t("weekly.shortened"), tooLong: phone ? null : t("weekly.tooLongForLink") },
      phone ? figures.MAILTO_MAX_PHONE : figures.MAILTO_MAX_DESKTOP,
    );
  } catch {
    // The email link is extra: whatever goes wrong building it, the page still shows, and
    // the button opens an email to the same people with the subject only.
    $("weekly-email").href = `mailto:${to.map((a) => encodeURIComponent(a).replace(/%40/g, "@")).join(",")}?subject=${encodeURIComponent(subject)}`;
  }
  weekly.share = { title: subject, text: figures.joinParts(parts) };
  // The share sheet (Web Share API) where the phone has one: any mail or chat app, no
  // recipients filled in.
  $("weekly-share").hidden = typeof navigator.share !== "function";
  $("weekly").hidden = false;
  $("weekly-actions").hidden = false;
}

// ---------------- "some days look incomplete" (#36) ----------------
// GET /stats/hints decides everything: which days had an implausibly long time awake for
// the age (the "Did you forget to log a sleep?" check, #30) and which sleeps the automatic
// stop ended (#29) with nobody confirming the time yet. This code only words them, gently:
// they are hints at the bottom of the card, never errors.
// An open sleep past its limit comes as stopped (``running``), and is worded as stopped:
// that is how the log shows it to a consultant (#176) and how a parent's next read saves it.

/** The hints block's HTML, or "" when there is nothing to say (or the hints didn't load).
 * ``canEdit``: a parent, who is told how to fix things in the log; a consultant can't edit,
 * so they get the facts only. ``baby``: the baby's name, for "set when {baby} woke up". */
function hintsHtml(hints, { canEdit = false, baby = "" } = {}) {
  // Extra on the card: a malformed answer must never take the rest of the card with it.
  try {
    if (!hints) return "";
    const fix = canEdit ? ` ${t("hints.autoFix", { baby })}` : "";
    const items = [
      ...hints.long_awake.map((h) => ({ date: h.date, text: t("hints.longAwake", { day: fmtSleepDay(h.date), dur: fmtDur(h.longest_awake_min), usual: fmtDur(h.usual_max_min) }) })),
      ...hints.auto_stopped.map((h) => ({
        date: h.date,
        text: t(h.night ? "hints.autoNight" : "hints.autoNap", { day: fmtSleepDay(h.date), dur: fmtDur(h.minutes) }) + fix,
      })),
    ];
    if (!items.length) return "";
    // Oldest day first, as the log reads; a stable sort keeps a day's own order.
    items.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
    const list = items.map((i) => `<li>${escapeHtml(i.text)}</li>`).join("");
    const footer = canEdit ? `<p class="dash-note">${t("hints.footer")}</p>` : "";
    return `<div class="dash-hints"><h4>${t("hints.title")}</h4><ul class="dash-hint-list">${list}</ul>${footer}</div>`;
  } catch {
    return "";
  }
}

// ---------------- chat (sleep assistant) ----------------
/** One chat message as HTML. The bubble follows the page (its side of the screen and its
 *  rounded corner); the text inside has dir="auto", so an English question or answer reads
 *  left to right with "?" at its end also in Hebrew, and a Hebrew one right to left (#44).
 *  A "not sent" line added later (markChatFailed) sits outside the text, in the app's language. */
function chatBubble(m) {
  const fallback = m.role === "assistant" && m.kind === "fallback";
  const kind = m.kind === "emergency" ? " emergency" : fallback ? " fallback" : "";
  const cls = m.role === "user" ? "user" : `assistant${kind}`;
  // A "can't answer" reply (#294): the server's canned text is English and comes in two kinds
  // (the assistant is unavailable / its numbers didn't match the log) that the screen can't
  // tell apart, so it shows its own words, which fit both, in the app's language (option A).
  const text = fallback ? t("chat.fallback") : m.content;
  return `<div class="chat-msg ${cls}"><div class="chat-text" dir="auto">${escapeHtml(text)}</div></div>`;
}
/** Give the newest question a "Try again" button if its answer is a "can't answer" reply (#294),
 * and take it away from any older one: only the newest question offers it. Called whenever the
 * end of the chat changes (history loaded, an answer arrived). Try again asks the question as a
 * new one (onChatSend gives it a new request id, as it isn't a "not sent" bubble): the failed
 * turn is saved, so its own id would only bring the same reply back (#71). */
function offerChatRetry(list) {
  list.querySelectorAll(".chat-msg.can-retry").forEach((el) => {
    el.classList.remove("can-retry");
    el.querySelector(".chat-failed")?.remove();
  });
  const answer = list.lastElementChild, question = answer?.previousElementSibling;
  if (!answer?.matches(".chat-msg.assistant.fallback") || !question?.matches(".chat-msg.user")) return;
  question.classList.add("can-retry");
  question.dataset.text = question.querySelector(".chat-text").textContent;
  question.insertAdjacentHTML("beforeend", `<span class="chat-failed"><button type="button" class="chat-retry">${t("chat.retry")}</button></span>`);
}
/** Scroll the page to the end of the chat, so the newest message (with its "Not sent" marker)
 * sits just above the sticky send box and error line. The page scrolls, not #chat-list: the list
 * grows with its messages, so setting its scrollTop did nothing (#70). While the chat is shown,
 * every other view is hidden (display: none), so the chat's end is the page's end.
 * Does nothing once the parent has left the chat: the history or an answer can arrive after they
 * tapped Back, and scrolling then would jump the screen they are on to its bottom. */
function scrollChatToEnd() {
  if ($("view-chat").hidden) return;
  window.scrollTo(0, document.documentElement.scrollHeight);
}
/** Start a new visit to the chat screen and return ``over()``: true once the parent has left
 *  the chat (Back), opened it again, or switched baby (#102). An answer (or an error) can arrive
 *  long after the question was sent; only the visit that sent it may touch the chat list, the
 *  error line, the text box and the Send button. Like startRequest() (#88, #89), plus "left the
 *  chat": the list, the box and the button are the same elements on every visit. */
function startChatVisit() {
  const replaced = startRequest("chat");
  state.chatVisitOver = () => replaced() || $("view-chat").hidden;
  return state.chatVisitOver;
}
async function openChat() {
  const over = startChatVisit();
  // Forget the previous visit's (or another baby's) messages. Until the history loads we can't
  // tell an old saved question from a new one, so savedChatTurn() won't guess.
  state.chatIds = null;
  show("chat");
  $("chat-error").textContent = "";
  // Send waits until the history has loaded (or failed): loading it replaces the list, which
  // would wipe a question sent meanwhile, and its answer would then have nowhere to go (#148).
  // This visit now owns the button, even if an earlier visit's question is still waiting (#102).
  const btn = $("chat-form").querySelector("button");
  busy(btn, true);
  const list = $("chat-list");
  list.innerHTML = `<p class="empty">${t("common.loading")}</p>`;
  let rows;
  try { rows = await api(babyPath("/chat")); }
  catch (e) {
    // A slow history from a visit the parent has already left must not touch the current one.
    if (!over()) { list.innerHTML = ""; $("chat-error").textContent = e.message; busy(btn, false); }
    return;
  }
  if (over()) return;
  // Messages already on screen, so a failed send can tell a new saved question from old ones.
  state.chatIds = new Set(rows.map((r) => r.id));
  list.innerHTML = rows.length ? rows.map(chatBubble).join("") : `<p class="empty">${t("chat.empty")}</p>`;
  offerChatRetry(list);
  busy(btn, false);
  scrollChatToEnd();
}

// Before resending or checking a failed question the chat waits CHAT_RETRY_DELAY_MS (tuning.js).
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** If the server has saved `text` since the chat opened, return that turn ({ question, answer }),
 * so it is shown rather than asked again: asking twice counts twice against the daily limit,
 * saves the question twice and pays for two answers (issue #48).
 * The server saves the question and its answer together, only once the answer is ready. So this
 * finds a request that already finished (the connection dropped on the way back), but not one
 * the server is still answering: that one returns null here and is saved a few seconds later.
 * Returns null if the question isn't there. Throws if the conversation can't be loaded, or if it
 * never loaded when the chat opened (then an older identical question can't be told apart).
 * `chat`: the conversation the question was sent in ({ path, ids }, see askChat). Its own ids,
 * not state.chatIds: after the parent leaves, state.chatIds is another visit's (maybe another
 * baby's), and would make an older identical question look new (#102). */
async function savedChatTurn(text, chat) {
  if (!chat.ids) throw new Error("chat history not loaded");
  const fresh = (await api(chat.path)).filter((r) => !chat.ids.has(r.id));
  const question = fresh.find((r) => r.role === "user" && r.content === text);
  const answer = fresh.filter((r) => r.role === "assistant").pop();
  return question ? { question, answer } : null;
}

/** Errors from our own app that mean nothing was saved, so sending again is safe: 500 (the app
 * crashed, and the save is its last step) and 503 (the chatbot isn't available). */
const CHAT_RESEND_STATUSES = new Set([500, 503]);

/** 409: the server is still answering an earlier send of this question (same request id, #71).
 * Check again every few seconds, for about as long as an answer can take (at most ~2 minutes),
 * then stop and let the parent tap "Try again". The server treats a request still "in progress"
 * after 3 minutes as dead (its server restarted) and lets the same id ask again (STALE_AFTER in
 * services/chat_requests.py), so it must stay longer than this wait: a "Try again" between 2 and
 * 3 minutes waits again, and one from 3 minutes on is answered. The poll (CHAT_ANSWERING_POLL_MS)
 * and the wait (CHAT_ANSWERING_MAX_WAIT_MS) are in tuning.js. */

/** A new id for one question (#71): 122 random bits from the browser's secure random source,
 * never made from the text, the time or a counter, so it can't match another question's.
 * Undefined where the browser has no crypto.randomUUID (a page over plain http, not the app):
 * the question is then sent without an id, as older app versions do. */
const newChatRequestId = () => globalThis.crypto?.randomUUID?.();
/** True if `text` has something that shows on screen: not only separators (spaces, line breaks),
 * control characters or format characters such as a zero-width space (U+200B) or a word joiner
 * (U+2060), which trim() keeps. The same rule as the server (schemas.py `_stripped_text`, #119). */
const hasVisibleText = (text) => /[^\p{Z}\p{Cc}\p{Cf}]/u.test(text);

/** Send a question and return the server's turn ({ question, answer }) (issue #48: retry where
 * it's safe, otherwise "Please try again later").
 * `requestId` is the question's id (#71). Every send of this question, here and on "Try again",
 * uses the same id, so the server answers it once: a send that arrives after the answer is saved
 * gets the saved turn back, and one that arrives while it is still answering gets 409.
 * - 409: still answering. It waits and checks again by sending the same id, until the saved
 *   turn comes back (or about 2 minutes have passed: then the parent can tap "Try again").
 * - 500 / 503: nothing was saved, so it waits briefly and sends once more.
 * - No response, 502, 504 (or another 5xx): the question may have arrived and the server may still
 *   be answering it, so sending again could ask twice. It waits briefly and checks the history
 *   instead: a saved turn is returned, otherwise the error is thrown and the parent can tap
 *   "Try again". If the check itself fails, the error is thrown too.
 * - 4xx (daily limit, signed out, invalid message): never resent; the server refused before
 *   saving anything and would refuse again.
 * `chat`: the conversation the question was sent in, fixed at send time: `path`, the baby's
 * /chat path, and `ids`, the messages on screen in that visit (Set, or null if its history didn't
 * load). Every resend and check goes to that baby, even if the parent has switched baby meanwhile
 * (#102); it keeps going after they leave the chat, so the question is answered once and shows
 * the next time the chat opens. */
async function askChat(text, requestId, chat) {
  const body = { message: text, request_id: requestId };
  let resent = false, answeringSince = null;
  for (;;) {
    try { return await api(chat.path, { method: "POST", body }); }
    catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        answeringSince ??= Date.now();
        if (Date.now() - answeringSince >= CHAT_ANSWERING_MAX_WAIT_MS) throw new ApiError(t("chat.err.stillAnswering"), 409);
        await wait(CHAT_ANSWERING_POLL_MS);
        continue;
      }
      if (!(e instanceof ApiError) || (e.status !== 0 && e.status < 500)) throw e;
      await wait(CHAT_RETRY_DELAY_MS);
      if (CHAT_RESEND_STATUSES.has(e.status)) {
        if (resent) throw e;
        resent = true;
        continue;
      }
      let saved;
      try { saved = await savedChatTurn(text, chat); } catch { throw e; }
      if (saved) return saved;
      throw e;
    }
  }
}

/** Mark a question bubble as not sent, with a "Try again" button (issue #48). It keeps the
 * question's request id, so "Try again" sends the same id (#71). */
function markChatFailed(bubble, text, requestId) {
  bubble.classList.add("failed");
  bubble.dataset.text = text;
  if (requestId) bubble.dataset.requestId = requestId;
  bubble.insertAdjacentHTML("beforeend", `<span class="chat-failed">${t("chat.notSent")} · <button type="button" class="chat-retry">${t("chat.retry")}</button></span>`);
}

/** A question answered after its chat visit ended (#102). The server saved it, so the chat
 * shows it the next time it opens. If the parent is back in the same baby's chat and the history
 * on screen was loaded before the answer was saved, it is added at the end now, so they see it
 * and don't ask it again. Never in another baby's chat, never before that history has loaded, and
 * not while a newer question waits (it would land between that question and its answer). */
function showLateChatTurn(turn, babyId) {
  const list = $("chat-list");
  if (state.baby?.id !== babyId || $("view-chat").hidden || !state.chatIds) return;
  if (state.chatIds.has(turn.question.id) || list.querySelector(".chat-msg.typing")) return;
  list.querySelector(".empty")?.remove();
  state.chatIds.add(turn.question.id);
  list.insertAdjacentHTML("beforeend", chatBubble(turn.question));
  if (turn.answer) {
    state.chatIds.add(turn.answer.id);
    list.insertAdjacentHTML("beforeend", chatBubble(turn.answer));
  }
  offerChatRetry(list);
  scrollChatToEnd();
}

/** Send a question: the text in the box (Send, Enter), or ``retryText``, the question of a
 *  bubble whose "Try again" was tapped (onChatListClick). Try again sends its own text and leaves
 *  the box alone, so words the parent has started typing there stay (#482); only when the box
 *  holds exactly the retried question is it cleared, like after Send. */
async function onChatSend(ev, retryText = null) {
  ev.preventDefault();
  const form = ev.target, typed = form.message.value.trim();
  const text = retryText ?? typed;
  if (!hasVisibleText(text)) return;
  const btn = form.querySelector("button"), list = $("chat-list");
  // Enter submits the form even while Send is disabled: the history is still loading (#148) or
  // a question is still waiting. Keep the text in the box; it can be sent once Send is back.
  if (btn.disabled) return;
  // This question belongs to this visit and this baby (#102): the parent can tap Back, switch
  // baby and open the chat again before the answer arrives.
  const over = state.chatVisitOver, babyId = state.baby.id;
  const chat = { path: babyPath("/chat"), ids: state.chatIds };
  busy(btn, true); $("chat-error").textContent = "";
  list.querySelector(".empty")?.remove();
  // Sending again replaces an earlier failed question, so it never shows twice.
  const failed = [...list.querySelectorAll(".chat-msg.failed")];
  const earlier = failed.find((el) => el.dataset.text === text);
  const resending = Boolean(earlier);
  // One id per question (#71): sending a failed question again ("Try again") reuses its id, so
  // the server answers it once; a new question always gets a new id.
  const requestId = earlier?.dataset.requestId || newChatRequestId();
  failed.forEach((el) => el.remove());
  list.insertAdjacentHTML("beforeend", chatBubble({ role: "user", content: text }));
  const bubble = list.lastElementChild;
  list.insertAdjacentHTML("beforeend", `<div class="chat-msg assistant typing">${t("chat.typing")}</div>`);
  // Kept as an element, not looked up by id later: a newer visit has its own "typing" bubble.
  const typing = list.lastElementChild;
  offerChatRetry(list); // an older question's Try again goes: this one is now the newest
  scrollChatToEnd();
  if (typed === text) form.message.value = "";
  try {
    // "Try again" after an unclear failure: the first request may have been saved since (the
    // server was still answering it). Show that instead of asking twice. If the check fails
    // (likely still offline), just send: the send will say so.
    let turn = resending ? await savedChatTurn(text, chat).catch(() => null) : null;
    turn ??= await askChat(text, requestId, chat);
    if (over()) { showLateChatTurn(turn, babyId); return; }
    chat.ids?.add(turn.question.id);
    if (turn.answer) { chat.ids?.add(turn.answer.id); typing.outerHTML = chatBubble(turn.answer); }
    else typing.remove();
    offerChatRetry(list);
  } catch (e) {
    // The parent has left this visit: the error line and the text box now belong to another
    // chat (maybe another baby's), so say nothing and never put the question back (#102).
    if (over()) return;
    typing.remove();
    markChatFailed(bubble, text, requestId);
    $("chat-error").textContent = e instanceof ApiError && e.status === 429 ? t("chat.err.limit") : e.message;
    // Back in the box only if it is empty: the parent may have started the next question while
    // this one was on its way, and the failed bubble keeps its own Try again (#482).
    if (!hasVisibleText(form.message.value)) form.message.value = text;
  } finally { if (!over()) { busy(btn, false); scrollChatToEnd(); } }
}
/** "Try again" on a question that wasn't sent, or that got a "can't answer" reply (#294): send
 * its text again, straight from the bubble rather than through the box, so the box keeps what
 * the parent has typed (#482). The request id follows onChatSend's rule: a "not sent" bubble's
 * own id (#71), a new one for a "can't answer" reply. */
function onChatListClick(ev) {
  const bubble = ev.target.closest(".chat-retry")?.closest(".chat-msg.failed, .chat-msg.can-retry");
  const form = $("chat-form");
  if (!bubble || form.querySelector("button").disabled) return;
  // A stand-in for the form's submit event: onChatSend only cancels it and reads its form.
  return onChatSend({ preventDefault() {}, target: form }, bubble.dataset.text);
}

// ---------------- log ----------------
// The log shows one week at a time (#312, slice 5 of PRD 0002 "Quiet night"): seven sleep days
// ending with today's, newest first, one bar each on a 07:00-to-07:00 track (static/todaybars.js,
// the same tracks as Today's bars) with the day's total, and under the bars the sleeps of the
// chosen day (by default the week's two newest days, today and yesterday on this week).
// Previous / next step by seven days. A week is one request with the API's own `since` /
// `until` (todaybars.js logWeek), so it is never shown half-loaded; one more request for the
// single sleep just before it (`limit=1`) says whether there is anything older. The days, their
// totals and the row groups all come from each row's own `sleep_day` (#14), never from clock
// dates; a day's total adds its rows' `whole_minutes`, the /stats rounding (#92).
// Rows and header (#313, slice 6): one row per sleep divided by hairlines (time range, "nap" or
// "night", the comment count, the duration); each shown day's header has the day's total (the
// same number as its bar, never the app's own rounding) and its night's wakings from one
// GET /stats?days=30 per log opening (left out for older days, PRD 0002). At the top: "+",
// a "more" menu (add several, import, downloads), Weekly summary and Notes.
const LOG_PAGE_LIMIT = 1000; // the API's maximum per request
const LOG_STATS_DAYS = 30; // the days of GET /stats whose wakings the log's headers show

/** Open the log. ``keepRange``: reload the week and the day on screen (after an edit, a
 *  comment, the other parent's change or coming back to the app) and keep the scroll position,
 *  instead of starting again at this week. ``week`` (its last sleep day, "YYYY-MM-DD") and
 *  ``day``: open that week with that day chosen (an unread comment's sleep). */
async function openLog({ keepRange = false, week = null, day = null, sameStats = false } = {}) {
  const keep = keepRange && !$("view-log").hidden && state.log?.babyId === state.baby?.id;
  setLogMenu(false);
  renderLogHead();
  if (!keep) {
    show("log");
    $("log-week-box").hidden = true; // until the week is loaded: never the previous baby's bars
    $("log-list").innerHTML = `<p class="empty">${t("common.loading")}</p>`;
  }
  refreshUnread(); // "n new comments" in the header (#20)
  const now = Date.now();
  // This week follows the clock: after 07:00 it is the week that ends with the new day.
  const last = keep ? (state.log.current ? null : state.log.last) : week;
  await loadLogWeek(last ? weekEnd(last, now, tz()) : sleepDayOf(now, tz()), keep ? state.log.day : day, keep, sameStats);
}
/** The log's top controls for who is looking: a consultant reads only, so no "+", no add
 *  several and no import; the downloads stay (as on More, APP_LOGIC §11). */
function renderLogHead() {
  $("log-add").hidden = !isParent();
  $("log-bulk").hidden = !isParent();
  $("log-import").hidden = !isParent();
}
/** Open or close the log's "more" menu; ``aria-expanded`` on its button says which. */
function setLogMenu(open) {
  $("log-menu").hidden = !open;
  $("log-more").setAttribute("aria-expanded", String(open));
}
/** A tap in the menu: close it and do what the item does (the downloads have their own
 *  listeners, onExport / onExportCsv, the same as More's rows). */
function onLogMenuClick(ev) {
  const item = ev.target.closest(".log-menu-item");
  if (!item) return;
  setLogMenu(false);
  if (item.id === "log-bulk") openBulk();
  else if (item.id === "log-import") $("import-file").click(); // the Add several screen's picker
}
/** A tap anywhere else, or Escape, closes the menu. */
function onLogMenuOutside(ev) {
  if ($("log-menu").hidden) return;
  if (ev.type === "keydown" ? ev.key === "Escape" : !ev.target.closest?.(".log-menu-wrap")) setLogMenu(false);
}

/** Previous (-1) or next (+1) week. */
function stepWeek(n) {
  if (!state.log || state.log.babyId !== state.baby?.id) return;
  openLog({ week: addDays(state.log.last, 7 * n), sameStats: true });
}

/** Every sleep in the range (newest first): those that end after ``since`` and start before
 *  ``until`` (or now). More than one request when the range holds more than LOG_PAGE_LIMIT. */
async function fetchLogRange(since, until) {
  const rows = [];
  for (;;) {
    const q = new URLSearchParams({ since, limit: String(LOG_PAGE_LIMIT) });
    const below = rows.length ? rows[rows.length - 1].start_at : until;
    if (below) q.set("until", below);
    const part = await api(babyPath(`/sleep?${q}`));
    rows.push(...part);
    if (part.length < LOG_PAGE_LIMIT) return rows;
  }
}

/** Load the week that ends with sleep day ``last`` and the sleep just before it, then show it
 *  with ``day`` chosen (null: the two newest days). ``reload``: the week is on screen already,
 *  so a failure keeps it there (and says why in a toast). The headers' wakings come from
 *  GET /stats?days=30, asked again unless ``sameStats`` (another week of the same opening) and
 *  already loaded; if it fails, the wakings are left out and the log shows as usual. */
async function loadLogWeek(last, day, reload = false, sameStats = false) {
  const stale = startRequest("log");
  const babyId = state.baby.id;
  const week = logWeek(last, Date.now(), tz());
  const kept = sameStats && state.log?.babyId === babyId ? state.log.daily : null;
  const stats = kept ? null : api(babyPath(`/stats?days=${LOG_STATS_DAYS}`)).catch(() => null);
  let rows, before, daily = kept;
  try {
    rows = await fetchLogRange(week.since, week.until);
    [before] = await api(babyPath(`/sleep?${new URLSearchParams({ until: week.since, limit: "1" })}`));
    if (stats) daily = (await stats)?.daily ?? null;
  } catch (e) {
    if (stale()) return;
    if (reload) { toast(e.message); return; } // keep what is shown
    $("log-week-box").hidden = true;
    $("log-list").innerHTML = `<p class="empty">${escapeHtml(e.message)}</p>
      <button class="btn-ghost log-retry" id="log-retry" type="button">${t("log.retry")}</button>`;
    $("log-retry").addEventListener("click", () => openLog({ week: last, day }));
    return;
  }
  if (stale()) return;
  // The request starts at 07:00 the day before the week, so it may bring that day's sleeps:
  // drawn where they fall on the first day's track (a night ending at 07:40), but not the
  // week's. They, or a sleep before `since`, mean there is an older week.
  const first = week.days[week.days.length - 1];
  state.log = {
    babyId, last, current: week.current, day: week.days.includes(day) ? day : null,
    drawn: rows, rows: rows.filter((r) => week.days.includes(r.sleep_day)),
    older: Boolean(before) || rows.some((r) => r.sleep_day < first), daily,
  };
  renderLog();
}

/** The week's header, bars and the chosen day's sleeps. */
function renderLog() {
  const { rows, drawn, last, older, current, daily } = state.log;
  const now = Date.now();
  const week = weekBars(drawn, last, now, tz());
  const shownDays = state.log.day ? [state.log.day] : week.days.slice(0, 2);
  $("log-week-range").textContent = fmtWeekRange(week.days[week.days.length - 1], week.days[0]);
  $("log-week-note").textContent = current ? t("log.thisWeek") : "";
  $("log-prev-week").disabled = !older;
  $("log-next-week").disabled = current;
  const ticks = week.ticks.map((x) => `<span style="left:${x.at}%">${x.label}</span>`).join("");
  if ($("log-ticks").innerHTML !== ticks) $("log-ticks").innerHTML = ticks;
  // One button per sleep day: a tap shows that day's sleeps below. Today: "Today", in bold
  // (aria-current="date"). Pressed: the days shown below.
  $("log-week").innerHTML = week.bars.map((b) => `<button type="button" class="log-day" data-day="${b.date}"
    aria-pressed="${shownDays.includes(b.date)}"${b.today ? ' aria-current="date"' : ""}>
    <span class="lw-name">${b.today ? t("today.today") : fmtWeekdayDay(b.date)}</span>
    <span class="bar-track" aria-hidden="true">${barSegmentsHtml(b.segments)}</span>
    <span class="lw-total">${b.total == null ? "" : fmtDur(b.total)}</span></button>`).join("");
  $("log-week-box").hidden = false;
  const list = $("log-list");
  if (!rows.length) {
    // An empty log, or only an empty week (the previous week button still works then).
    list.innerHTML = `<p class="empty">${t(older ? "log.emptyWeek" : "log.empty")}</p>`;
    return;
  }
  // Group by sleep day (#14): the API labels each sleep with its sleep_day and night/nap
  // (from sleepstats, SLEEP_METRICS §1), so a 02:30 sleep sits under the evening before,
  // exactly as on the dashboard. Rows come newest first, so the days do too.
  // The header's total is the day's bar total: its rows' whole_minutes added up (#92), so it
  // equals /stats total_sleep_min on a complete day. The wakings: that day's /stats row.
  const totals = new Map(week.bars.map((b) => [b.date, b.total]));
  list.innerHTML = shownDays.map((day) => {
    const items = rows.filter((r) => r.sleep_day === day);
    const total = totals.get(day), wakings = nightWakings(daily, day);
    const sub = [
      total == null ? null : `<span class="day-total">${fmtDur(total)}</span>`,
      wakings == null ? null : `<span class="day-wakings">${tn("today.wakings", wakings, { n: wakings })}</span>`,
    ].filter(Boolean).join(" · ");
    // data-day: the sleep day, for the browser checks that compare each group with /stats.
    return `<section class="day" data-day="${day}"><h4><span class="day-name">${fmtSleepDay(day)}</span><span class="day-sub">${sub}</span></h4>
      ${items.length ? `<ul>${items.map((r) => entryHtml(r, now)).join("")}</ul>` : `<p class="empty day-empty">${t("log.dayEmpty")}</p>`}</section>`;
  }).join("");
  list.querySelectorAll(".entry").forEach((li) =>
    li.addEventListener("click", () => openSleep(rows.find((r) => r.id === li.dataset.id))));
}
/** A tap on a day's bar: show only that day's sleeps below. */
function onLogDayClick(ev) {
  const btn = ev.target.closest(".log-day");
  if (!btn || !state.log) return;
  state.log.day = btn.dataset.day;
  renderLog();
}
// The comment line icon (a speech bubble, in the text colour, hidden from readers): on a log
// row next to its count, and in the unread card's head (#320, where it replaced the emoji).
const COMMENT_ICON = '<svg aria-hidden="true" focusable="false" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-5 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/></svg>';
function entryHtml(r, now) {
  const ongoing = !r.end_at;
  const dur = ongoing ? (now - new Date(r.start_at)) / 6e4 : r.duration_minutes;
  // A night sleep that starts after midnight belongs to the evening before (#14): say so.
  const partOf = r.night && dayKey(r.start_at) !== r.sleep_day
    ? `<span class="part-of">${t("log.partOfNight", { day: fmtWeekday(r.sleep_day) })}</span>` : null;
  // Ended by the app at the age limit (#29), not by WAKE UP: the time is a guess.
  const auto = r.end_reason === "auto_limit" ? `<span class="auto-stopped">${t("log.autoStopped")}</span>` : null;
  // "added manually" is in the sleep's own sheet (#313, PRD 0002 question 4), not on every row.
  const meta = [partOf, auto, escapeHtml(sleepTagsText(r)), r.notes ? isolate(escapeHtml(r.notes)) : null].filter(Boolean).join(" · ");
  // The comment count with a line icon (a speech bubble, inline SVG in the text colour).
  const comments = r.comment_count ? `<span class="comments" role="img" aria-label="${escapeHtml(tn("log.comments", r.comment_count, { n: r.comment_count }))}">${COMMENT_ICON}${r.comment_count}</span>` : "";
  return `<li class="entry ${ongoing ? "ongoing" : ""}" data-id="${r.id}">
    <span class="range">${fmtTime(r.start_at)} – ${ongoing ? t("common.now") : fmtTime(r.end_at)}</span>
    <span class="kind">${r.night ? t("log.night") : t("log.nap")}</span>${comments}
    <span class="dur">${fmtDur(dur)}${ongoing ? " …" : ""}</span>
    ${meta ? `<span class="meta">${meta}</span>` : ""}</li>`;
}

// ---------------- where and how the baby fell asleep (#21) ----------------
// Two optional tags on every sleep, for the consultant ("two naps in the crib, on their own").
// Yotam (7 Dec): where = crib / contact / stroller / car / other; how = on their own / breast /
// bottle / rocked / other (the same lists as FellAsleepWhere / FellAsleepHow in models.py).
// After WAKE UP, a small card under the button offers them as chips: each tap saves at once
// (PATCH), tapping a pressed chip clears it, and nothing is needed to carry on. The phone
// remembers each baby's last choice, so "Same as last time" logs both in one tap. The edit sheet
// has the same chips with the sleep's own tags.
const SLEEP_TAGS = { where: ["crib", "contact", "stroller", "car", "other"], how: ["on_their_own", "breast", "bottle", "rocked", "other"] };
const TAG_FIELDS = { where: "fell_asleep_where", how: "fell_asleep_how" };

/** The tags of a sleep from the API, as { where, how } (null when not said). */
const sleepTags = (sleep) => ({ where: sleep?.fell_asleep_where ?? null, how: sleep?.fell_asleep_how ?? null });
/** { where, how } as the API's body fields. */
const tagsBody = (tags) => ({ [TAG_FIELDS.where]: tags.where ?? null, [TAG_FIELDS.how]: tags.how ?? null });

/** The tags as words for the log ("Crib · Breast"); "" when none. "Other" alone would be unclear
 *  there, so it reads "other place" / "other way". */
function sleepTagsText(sleep) {
  const { where, how } = sleepTags(sleep);
  return [
    where && (where === "other" ? t("tags.logWhereOther") : t(`tags.where.${where}`)),
    how && (how === "other" ? t("tags.logHowOther") : t(`tags.how.${how}`)),
  ].filter(Boolean).join(" · ");
}

/** This baby's last choice on this phone, { where, how }; each part null until first chosen. */
function lastSleepTags(babyId) {
  let saved = null;
  try { saved = JSON.parse(store.get(`sleepTags:${babyId}`)); } catch { /* not JSON: start afresh */ }
  const known = (group, v) => (SLEEP_TAGS[group].includes(v) ? v : null);
  return { where: known("where", saved?.where), how: known("how", saved?.how) };
}
/** Remember the tags just chosen for this baby. A tag left empty keeps the earlier choice, so
 *  "Same as last time" still offers it. */
function rememberSleepTags(babyId, tags) {
  const last = lastSleepTags(babyId);
  const next = { where: tags.where || last.where, how: tags.how || last.how };
  if (next.where || next.how) store.set(`sleepTags:${babyId}`, JSON.stringify(next));
}

/** Two rows of chips (Where, How) with ``tags`` pressed. One choice per row. */
function tagChipsHtml(tags) {
  return Object.keys(SLEEP_TAGS).map((group) => `<div class="tag-group" role="group" aria-label="${t(`tags.${group}`)}" data-group="${group}">
    <span class="tag-label">${t(`tags.${group}`)}</span>
    <div class="tag-chips">${SLEEP_TAGS[group].map((v) => `<button type="button" class="tag-chip" data-value="${v}" aria-pressed="${tags[group] === v}">${t(`tags.${group}.${v}`)}</button>`).join("")}</div>
  </div>`).join("");
}
/** The pressed chips in ``box`` as { where, how }. */
function readTagChips(box) {
  const tags = { where: null, how: null };
  box.querySelectorAll(".tag-group").forEach((g) => {
    tags[g.dataset.group] = g.querySelector('.tag-chip[aria-pressed="true"]')?.dataset.value ?? null;
  });
  return tags;
}
/** Draw the chips in ``box`` with ``sleep``'s tags pressed, and make a tap press that chip (and
 *  release the others in its row) or, on a pressed chip, release it. ``onPick(group, value)``
 *  hears each change (value null = cleared). */
function fillTagChips(box, sleep, onPick = null) {
  box.innerHTML = tagChipsHtml(sleepTags(sleep));
  box.querySelectorAll(".tag-chip").forEach((chip) => chip.addEventListener("click", () => {
    const group = chip.closest(".tag-group").dataset.group;
    const value = chip.getAttribute("aria-pressed") === "true" ? null : chip.dataset.value;
    box.querySelectorAll(`.tag-group[data-group="${group}"] .tag-chip`).forEach((c) =>
      c.setAttribute("aria-pressed", String(c.dataset.value === value)));
    onPick?.(group, value);
  }));
}

// A chip's save gives up after TAGS_SAVE_TIMEOUT_MS (tuning.js): the saves of one card run one
// after another, so a request that hangs must not hold back every later tap.

/** Show the chips card for ``sleep`` (just ended), or hide it (null): a new sleep started,
 *  another baby or screen, or a wake-up that may be a mistaken tap (it offers Undo instead). */
function offerSleepTags(sleep) {
  const card = $("tags-card");
  // Never for a consultant: the chips save to the sleep (#309, a consultant's Today is read-only).
  if (!sleep || !isParent()) { state.tagsFor = null; card.hidden = true; return; }
  // Saves for this sleep run one after another (queue), so the last tap is what the server
  // keeps. ``saved``: the tags the server has; ``pending``: taps per row not answered yet.
  state.tagsFor = { babyId: sleep.baby_id, sleepId: sleep.id, queue: Promise.resolve(),
    saved: sleepTags(sleep), pending: { where: 0, how: 0 } };
  $("tags-title").textContent = t("tags.title", { baby: isolate(state.baby.name) });
  drawOfferedChips(sleepTags(sleep));
  const last = lastSleepTags(sleep.baby_id);
  const same = $("tags-same");
  const tagged = sleep.fell_asleep_where || sleep.fell_asleep_how;
  same.hidden = Boolean(tagged) || !(last.where || last.how);
  same.textContent = t("tags.same", { tags: sleepTagsText(tagsBody(last)) });
  card.hidden = false;
}
/** Draw the card's chips with ``tags`` ({ where, how }) pressed; each tap saves that row. */
function drawOfferedChips(tags) {
  fillTagChips($("tags-chips"), tagsBody(tags), (group, value) => saveOfferedTags({ [group]: value }));
}
/** "Same as last time": press and save both remembered tags in one tap. */
function onSameTags() {
  const target = state.tagsFor;
  if (!target) return Promise.resolve();
  const last = lastSleepTags(target.babyId);
  drawOfferedChips(last);
  return saveOfferedTags(last);
}
/** Save the changed tags (``{ where }``, ``{ how }`` or both) on the card's sleep. The baby and
 *  the sleep come from the card, never from what is selected now. Only a save the server
 *  confirmed is remembered for "Same as last time". If it fails (offline, a timeout, the sleep
 *  deleted on the other phone), the rows go back to what the server has and the toast says so,
 *  unless a later tap on that row is still on its way (its own answer decides). */
function saveOfferedTags(changes) {
  const target = state.tagsFor;
  if (!target) return Promise.resolve();
  const person = state.me?.id;
  $("tags-same").hidden = true;
  const groups = Object.keys(changes);
  const body = {};
  for (const group of groups) { body[TAG_FIELDS[group]] = changes[group]; target.pending[group]++; }
  target.queue = target.queue.then(async () => {
    let ok = true;
    try {
      await api(`/api/babies/${target.babyId}/sleep/${target.sleepId}`, { method: "PATCH", body, timeoutMs: TAGS_SAVE_TIMEOUT_MS });
      Object.assign(target.saved, changes);
      // Not if the person logged out meanwhile (or is logging out): Log out has just deleted
      // this baby's tags from the phone and nothing of theirs may come back (#363).
      if (state.me?.id === person && !state.loggingOut) rememberSleepTags(target.babyId, changes);
    } catch { ok = false; }
    for (const group of groups) target.pending[group]--;
    if (ok || state.tagsFor !== target) return;
    toast(t("tags.notSaved"));
    // Rows with no later tap waiting go back to the saved value.
    const shown = readTagChips($("tags-chips"));
    for (const group of groups) if (!target.pending[group]) shown[group] = target.saved[group];
    drawOfferedChips(shown);
  });
  return target.queue;
}

// ---------------- one sleep + comments ----------------
async function openSleep(entry) {
  state.openSleep = entry;
  const ongoing = !entry.end_at;
  // "Night" or "Nap" over the times (#314), from the log row's own flag (sleepstats); a row
  // without it (an older cached log) shows neither.
  const kind = typeof entry.night === "boolean" ? t(entry.night ? "sleep.night" : "sleep.nap") : "";
  $("sleep-kind").textContent = kind; $("sleep-kind").hidden = !kind;
  $("sleep-title").textContent = `${fmtTime(entry.start_at)} – ${ongoing ? t("common.now") : fmtTime(entry.end_at)}`;
  $("sleep-sub").textContent = [fmtDay(entry.start_at), ongoing ? t("log.stillAsleep") : fmtDur(entry.duration_minutes),
    entry.end_reason === "auto_limit" ? t("log.autoStopped") : null, sleepTagsText(entry),
    entry.source === "manual" ? t("log.addedManually") : null, isolate(entry.notes)].filter(Boolean).join(" · ");
  $("sleep-edit").hidden = !isParent() || ongoing;
  // An ongoing sleep has no end to edit yet, but its start can be fixed (#17).
  $("sleep-edit-start").hidden = !isParent() || !ongoing;
  // "Still asleep: reopen" (#18) only where the server says it would accept it: the log row's
  // can_reopen, worked out by the reopen endpoint's own rule (#175). That is the most recent
  // sleep, ended, with nothing running, before its automatic stop time (#29); later the parent
  // edits the end instead. A row without the flag (an older cached log) gets no button.
  $("sleep-reopen").hidden = !isParent() || ongoing || entry.can_reopen !== true;
  $("sleep-error").textContent = "";
  const params = { sleep_session_id: entry.id };
  openCommentBox($("sleep-comment-form"), threadKey(params));
  $("sleep-dialog").showModal();
  await loadThread($("sleep-comments"), params);
}
/** The general notes sheet (from the log's "💬 Notes", or a badge's "in Notes", #20). */
function openNotes() {
  const params = { general: true };
  openCommentBox($("notes-form"), threadKey(params));
  $("notes-error").textContent = "";
  $("notes-dialog").showModal();
  loadThread($("notes-thread"), params);
}
/** Ready a sheet's comment box for the thread ``key`` (#525): empty, or with this thread's
 *  comment that failed after its sheet was closed (then forgotten: it is in the box again, like
 *  any typed text); Send disabled only while this thread's own Send is on its way. */
function openCommentBox(form, key) {
  form.reset();
  const unsent = state.unsentComments.get(key);
  if (unsent) { form.body.value = unsent; state.unsentComments.delete(key); }
  busy(form.querySelector("button[type=submit]"), state.commentsSending.has(key));
}
// A thread shows its newest THREAD_SHOWN comments (the API's default limit). The sheet asks for
// one more: when it comes, the thread is longer, so the oldest one is left out and a line says
// older comments aren't shown (#232; loading them is not built).
const THREAD_SHOWN = 200;
/** Which thread a sheet shows: the baby and the sleep (or the general notes). */
const threadKey = (params) => `${state.baby?.id}:${params.sleep_session_id ?? "general"}`;
/** True while ``el``'s sheet is open on the thread ``key``. The sheets' thread boxes are
 *  reused for every sleep and baby, so an answer that comes back after the sheet was closed,
 *  or opened on another thread, must not touch them (#441). */
const threadOpen = (el, key) => el.closest("dialog").open && el.dataset.thread === key;
/** Load a thread (``params``: { sleep_session_id } or { general: true }) into ``el``, newest at
 *  the bottom, and mark it read up to the newest comment shown. An answer (or an error) is used
 *  only while that thread is still the open one: the same baby and thread, its sheet still
 *  open, and no newer load into the sheet (startRequest). Otherwise it is dropped: nothing
 *  drawn, nothing marked read (#441, like #88/#89 and #401). */
async function loadThread(el, params) {
  const key = threadKey(params);
  el.dataset.thread = key;
  const stale = startRequest(el);
  const dropped = () => stale() || !threadOpen(el, key);
  el.innerHTML = `<p class="empty-thread">${t("common.loading")}</p>`;
  let rows;
  try { rows = await api(babyPath(`/comments?${new URLSearchParams({ ...params, limit: THREAD_SHOWN + 1 })}`)); }
  catch (e) { if (!dropped()) el.innerHTML = `<p class="empty-thread">${escapeHtml(e.message)}</p>`; return; }
  if (dropped()) return;
  if (!rows.length) { el.innerHTML = `<p class="empty-thread">${t("comments.empty")}</p>`; return; }
  const cut = rows.length > THREAD_SHOWN;
  if (cut) rows = rows.slice(-THREAD_SHOWN);
  el.innerHTML = (cut ? `<p class="thread-cut">${t("comments.olderNotShown")}</p>` : "") + rows.map((c) => `<div class="bubble ${c.is_mine ? "mine" : ""}" data-id="${c.id}">
    <div class="who"><span dir="auto">${escapeHtml(c.is_mine ? t("comments.you") : c.author_name)}</span>${c.author_role === "consultant" ? `<span class="role">${t("role.badge.consultant")}</span>` : ""}<span>${fmtStamp(c.created_at)}</span>${c.is_mine ? `<button class="del" type="button">${t("common.delete")}</button>` : ""}</div>
    <p dir="auto">${escapeHtml(c.body)}</p></div>`).join("");
  el.scrollTop = el.scrollHeight;
  markThreadSeen(params, rows[rows.length - 1].created_at); // on screen now: read (#20)
  el.querySelectorAll(".del").forEach((b) => b.addEventListener("click", async () => {
    const id = b.closest(".bubble").dataset.id;
    // Reload only if this thread is still the open one when the Delete comes back (#441).
    try { await api(babyPath(`/comments/${id}`), { method: "DELETE" }); if (threadOpen(el, key)) await loadThread(el, params); }
    catch (e) { toast(e.message); }
  }));
}
/** Send a comment to the thread ``params`` shown in ``el``. The sheets are reused for every
 *  sleep and baby, so the Send belongs to its thread (threadKey), not to the sheet: when it
 *  comes back after the sheet was closed or opened on another thread, it touches nothing in
 *  the sheet (its box, error line and Send button are the other thread's now, #525). A late
 *  failure is told in a toast instead, and its text kept for its thread (openCommentBox); a
 *  late success shows nothing. A Send whose answer comes after a Log out (or any sign-out) is
 *  the previous person's: nothing is shown, kept or changed (forgetUnsentComments). */
async function postComment(form, el, params, errEl) {
  const body = form.body.value.trim();
  if (!body) return;
  const btn = form.querySelector("button[type=submit]");
  const key = threadKey(params);
  // Enter submits the form even while Send is disabled: one Send per thread at a time.
  if (state.commentsSending.has(key)) return;
  const signOuts = state.signOuts;
  const samePerson = () => state.signOuts === signOuts;
  busy(btn, true); errEl.textContent = "";
  state.commentsSending.add(key);
  try {
    await api(babyPath("/comments"), { method: "POST", body: { body, ...(params.sleep_session_id ? { sleep_session_id: params.sleep_session_id } : {}) } });
    if (!samePerson()) return;
    // The reset and the reload go only into this thread's own sheet: not if it was closed, or
    // opened on another sleep or baby, while the comment was on its way (#441, #525). The box
    // is emptied only if it still holds the sent text: reopened meanwhile, new words stay.
    if (threadOpen(el, key)) {
      if (form.body.value.trim() === body) form.reset();
      await loadThread(el, params);
    }
  } catch (e) {
    if (!samePerson()) return; // the previous person's comment: no toast on the next one's screen
    // A comment on a sleep's thread gets a 404 when the sleep was deleted meanwhile (the other
    // parent, another tab), and also when this user lost access to the baby (a consultant past
    // access_until, a parent removed from the family: "Baby not found"). One wording fits all of
    // them, in the app's words rather than the server's English (#253).
    const sleepGone = params.sleep_session_id && e instanceof ApiError && e.status === 404;
    if (threadOpen(el, key)) {
      errEl.textContent = sleepGone ? t("comments.sleepGone") : e.message;
      // Reopened on this thread while the Send was out: the box was emptied, so put it back.
      if (!form.body.value) form.body.value = body;
    } else {
      // The sheet shows another thread, or none: say which comment failed, not the sheet's.
      toast(t(sleepGone ? "comments.sleepGone" : "comments.notSent"));
      if (!sleepGone) state.unsentComments.set(key, body); // that sleep can't take it any more
    }
  } finally {
    if (samePerson()) state.commentsSending.delete(key);
    // Only this thread's own Send button: another thread's may have its own Send out.
    if (samePerson() && threadOpen(el, key)) busy(btn, false);
  }
}

// ---------------- unread comments (#20) ----------------
// "n new comments" on the main screen and in the log header: comments by others written
// since the member last opened their thread (GET /comments/unread; the rule, with "never
// your own" and "never an ended consultant's", is in services/unread_comments.py). Each
// thread links to its sleep or to the general notes; opening a thread marks it read.
// Threads listed in the badge: UNREAD_SHOWN (tuning.js); the rest are counted in "and n more".
const UNREAD_BADGES = ["unread-main", "unread-log"];

/** The badge's HTML for GET /comments/unread's answer, or "" when nothing is new. */
function unreadHtml(data) {
  if (!data?.count) return "";
  const items = data.threads.slice(0, UNREAD_SHOWN).map((th) => {
    // isolate(): a typed name keeps its own direction inside the translated line (#44).
    const who = th.authors.map((a) => isolate(escapeHtml(a.name)) + (a.role === "consultant" ? ` (${t("role.badge.consultant")})` : "")).join(", ");
    const where = th.sleep_session_id
      ? t("unread.onSleep", { time: fmtTime(th.sleep_start_at), day: fmtDay(th.sleep_start_at) })
      : t("unread.inNotes");
    const n = th.count > 1 ? ` <span class="unread-n">${th.count}</span>` : "";
    return `<li><button type="button" class="unread-item" data-sleep="${th.sleep_session_id ?? ""}" data-start="${th.sleep_start_at ?? ""}"><span class="unread-who">${who}</span> <span class="unread-where">${where}</span>${n}</button></li>`;
  }).join("");
  const more = data.threads.length - UNREAD_SHOWN;
  return `<div class="unread-head"><strong>${COMMENT_ICON}<span>${tn("unread.count", data.count, { n: data.count })}</span></strong>`
    + `<button type="button" class="link unread-all">${t("unread.markAll")}</button></div>`
    + `<ul class="unread-list">${items}</ul>`
    + (more > 0 ? `<p class="unread-more">${tn("unread.more", more, { n: more })}</p>` : "");
}
/** Load the selected baby's unread comments and draw both badges. The badge is extra: if the
 *  request fails, what was shown stays (the screen's own request reports the problem). */
async function refreshUnread() {
  const stale = startRequest("unread");
  let data;
  try { data = await api(babyPath("/comments/unread")); } catch { return; }
  if (stale()) return; // another baby was chosen meanwhile (#88, #89)
  state.unread = data;
  const html = unreadHtml(data);
  for (const id of UNREAD_BADGES) { $(id).innerHTML = html; $(id).hidden = !html; }
  drawNotesCount();
}
/** Take the badges away (another baby was chosen) until its own answer arrives. */
function hideUnread() {
  state.unread = null;
  for (const id of UNREAD_BADGES) { $(id).hidden = true; $(id).innerHTML = ""; }
  drawNotesCount();
}
// The buttons that open the general notes with their unread number (#310; the log's, #313).
const NOTES_COUNTS = ["today-notes", "more-notes", "notes-btn"];
/** The unread comments in the general notes (GET /comments/unread's threads with no sleep):
 *  the number next to "Notes", so it matches what the Notes sheet shows (#310). Comments on
 *  sleeps are in the "n new comments" box only. */
function generalUnread(data) {
  return (data?.threads ?? []).filter((th) => !th.sleep_session_id).reduce((sum, th) => sum + th.count, 0);
}
/** Draw the Notes number on Today's top line, on More and on the log: hidden at 0, and while another
 *  baby's answer loads (hideUnread). The button's label says it in words for screen readers. */
function drawNotesCount() {
  const n = generalUnread(state.unread);
  for (const id of NOTES_COUNTS) {
    const count = $(id).querySelector(".notes-count");
    count.textContent = n ? String(n) : "";
    count.hidden = !n;
    if (n) $(id).setAttribute("aria-label", tn("more.notesNew", n, { n }));
    else $(id).removeAttribute("aria-label");
  }
}
/** A thread's comments are on screen: read up to the newest one shown (``upTo``, its
 *  created_at as the server sent it), so a comment that arrives meanwhile stays new. Then the
 *  badges update. ``params``: loadThread's ({ sleep_session_id } or { general: true }). */
async function markThreadSeen(params, upTo) {
  const body = { ...(params.sleep_session_id ? { sleep_session_id: params.sleep_session_id } : {}), up_to: upTo };
  try { await api(babyPath("/comments/seen"), { method: "POST", body }); } catch { return; } // marked next time it opens
  refreshUnread();
}
/** A tap in a badge: "Mark all as read", or one thread. */
async function onUnreadClick(ev) {
  if (ev.target.closest(".unread-all")) {
    try { await api(babyPath("/comments/seen-all"), { method: "POST" }); }
    catch (e) { toast(e.message); return; }
    return refreshUnread();
  }
  const item = ev.target.closest(".unread-item");
  if (item) await openUnreadThread(item.dataset.sleep || null, item.dataset.start || null);
}
/** Open a thread from the badge: the general notes (no sleep), or the sleep's sheet over the
 *  log, as when its row is tapped (so Edit and "Still asleep" work as usual there). */
async function openUnreadThread(sleepId, startAt) {
  if (!sleepId) return openNotes();
  const onLog = !$("view-log").hidden && state.log?.babyId === state.baby?.id;
  let row = onLog ? state.log.rows.find((r) => r.id === sleepId) : null;
  if (!row) {
    try { row = await findSleep(sleepId, startAt); } catch (e) { toast(e.message); return; }
    if (!row) { toast(t("unread.sleepGone")); return refreshUnread(); } // deleted meanwhile
    // The log opens at the sleep's week with its day chosen (#312), the sheet over it.
    await openLog({ week: weekEnd(row.sleep_day, Date.now(), tz()), day: row.sleep_day });
    row = state.log?.rows?.find((r) => r.id === sleepId) ?? row;
  }
  openSleep(row);
}
/** One sleep as the log shows it, older than the log's loaded days: the log's own request for
 *  the sleeps around its start time. Null when it isn't there any more. */
async function findSleep(sleepId, startAt) {
  const until = new Date(new Date(startAt).getTime() + 1).toISOString();
  const rows = await api(babyPath(`/sleep?${new URLSearchParams({ since: startAt, until, limit: "10" })}`));
  return rows.find((r) => r.id === sleepId) ?? null;
}

/** "Still asleep: reopen": clear the end time of the most recent sleep (#18). */
async function onReopenSleep() {
  const entry = state.openSleep, btn = $("sleep-reopen");
  busy(btn, true);
  $("sleep-error").textContent = "";
  logChanged();
  try { await api(babyPath(`/sleep/${entry.id}/reopen`), { method: "POST" }); }
  catch (e) {
    if (isSleepGone(e)) { closeGoneSleep("comments.sleepGone"); return; } // deleted meanwhile (#412)
    // 409: the screen is out of date (the stop time has passed, or a newer sleep was logged
    // meanwhile). Every such refusal means the same to the parent, so one translated message
    // rather than the server's English (#175, #112), and the button goes. The sheet stays
    // open for Edit. Anything else (offline) keeps its own message and the button.
    const refused = e?.status === 409;
    $("sleep-error").textContent = refused ? t("sleep.reopenRefused") : e.message;
    if (refused) btn.hidden = true;
    return;
  }
  finally { busy(btn, false); }
  $("sleep-dialog").close();
  toast(t("sleep.reopened"));
  openLog({ keepRange: true });
}

// ---------------- manual add / edit ----------------
let editing = null;
// The times ("start end", as sent) of a sleep over 16 h the sheet has just asked about (#236):
// the next Save with these same times saves it. Forgotten when the sheet opens again.
let manualLongOk = null;
/** The Add / Edit sheet. ``entry``: the sleep to edit, or null to add one. ``prompt``: a
 *  "missing_night" / "forgot_sleep" question (#30) whose "Add it" opened the sheet: its title,
 *  the server's suggested times, and saving through the question's endpoint. */
function openManual(entry = null, prompt = null) {
  editing = entry;
  state.addingFor = prompt; // the question answered with "Add it" (#30), or null
  const f = $("manual-form");
  $("manual-title").textContent = t(entry ? "manual.editTitle"
    : prompt ? (prompt.kind === "missing_night" ? "prompt.night.addTitle" : "prompt.forgot.addTitle") : "manual.addTitle");
  $("manual-delete").hidden = !entry;
  $("manual-several").hidden = Boolean(entry || prompt); // "Add several" is for adding only (#38)
  $("manual-error").textContent = "";
  $("manual-error").classList.toggle("is-warning", false);
  manualLongOk = null;
  const end = entry ? new Date(entry.end_at) : prompt?.suggested_end ? new Date(prompt.suggested_end) : new Date();
  const start = entry ? new Date(entry.start_at) : prompt?.suggested_start ? new Date(prompt.suggested_start) : new Date(end - 60 * 6e4);
  // On the baby's clock, like the log (#12).
  f.start_at.value = toBabyInput(start);
  f.end_at.value = toBabyInput(end);
  // No `max` on the fields (#77): set once here, it went stale while the sheet stayed open and
  // the browser then refused a valid recent wake-up. onSaveManual checks at the moment of saving.
  f.notes.value = entry?.notes || "";
  fillTagChips($("manual-tags"), entry); // where/how (#21): the sleep's own tags, none for a new one
  $("manual-dialog").showModal();
}
async function onSaveManual(ev) {
  ev.preventDefault();
  const f = ev.target;
  const err = $("manual-error");
  err.textContent = "";
  err.classList.toggle("is-warning", false); // red again, unless it is only the question below
  // The form has `novalidate` (#77), so these checks run against the clock when "Save" is
  // tapped, not when the sheet opened, and show translated messages instead of the browser's
  // tooltips. The server keeps its own checks (the future by its clock, overlaps); their
  // refusals come with a code, shown in the app's words too (sleepRefusalText, #112).
  // The fields are on the baby's clock (#12): turn them into real instants before comparing.
  const startMs = fromBabyInput(f.start_at.value), endMs = fromBabyInput(f.end_at.value);
  // Empty, half-typed or not a real time (a 5-digit year, #113): "Pick a time."
  if (Number.isNaN(startMs) || Number.isNaN(endMs)) { showSheetError("manual-error", t("when.err.pickTime")); return; }
  // The picker has whole minutes, so the current minute (hh:mm:00) is already in the past.
  // The same words as the server's end_in_future refusal, so the sheet says it one way (#112).
  if (endMs > Date.now()) { showSheetError("manual-error", t("bulk.err.endFuture")); return; }
  // Editing: a field still showing its prefill sends the stored time unchanged. The picker
  // drops seconds, and can't tell the two passes of a repeated DST hour apart, so re-reading
  // it would move an untouched time (a note-only edit could then overlap the sleep before).
  const kept = (field, stored) => (editing && f[field].value === toBabyInput(stored) ? stored : null);
  // An emptied field clears the note (null, #271). Editing with the field still showing its
  // prefill leaves `notes` out, so the server keeps what is stored: the other parent may
  // have added a note while this sheet was open, and a time-only edit must not erase it.
  // A textarea turns "\r\n" into "\n", so the stored note is compared the same way.
  const notesUntouched = Boolean(editing) && f.notes.value === (editing.notes || "").replace(/\r\n?/g, "\n");
  const body = {
    start_at: kept("start_at", editing?.start_at) ?? new Date(startMs).toISOString(),
    end_at: kept("end_at", editing?.end_at) ?? new Date(endMs).toISOString(),
    ...(notesUntouched ? {} : { notes: f.notes.value.trim() || null }),
    // Both tags, always: on an edit, an unpressed chip row clears that tag (#21).
    ...tagsBody(readTagChips($("manual-tags"))),
  };
  // The times as they will be sent (an untouched field keeps its seconds), so a sleep shorter
  // than a minute whose fields both show the same minute can still be edited (#112).
  if (Date.parse(body.end_at) <= Date.parse(body.start_at)) { showSheetError("manual-error", t(wakeBeforeStartKey(f.start_at.value, f.end_at.value))); return; }
  // Over 16 h is most likely a wrong day or year in the picker (#236): ask first, as Add several
  // does, and save on the next Save with the same times. An edit that keeps the sleep's own
  // times (a note, the tags) doesn't ask: that length is already in the log.
  const timesKey = `${body.start_at} ${body.end_at}`;
  const sameTimes = editing && body.start_at === editing.start_at && body.end_at === editing.end_at;
  const question = sameTimes ? null : longSleepQuestion(Date.parse(body.start_at), Date.parse(body.end_at));
  if (question && manualLongOk !== timesKey) {
    manualLongOk = timesKey;
    // A question, not an error: amber, like Add several's (#164).
    showSheetError("manual-error", `${question} ${t("manual.err.checkLong")}`, { warning: true });
    return;
  }
  logChanged();
  try {
    if (editing) await api(babyPath(`/sleep/${editing.id}`), { method: "PATCH", body });
    else if (state.addingFor) await api(promptPath(state.addingFor), { method: "POST", body: { gap_key: state.addingFor.gap_key, answer: "add", sleep: body } });
    else await api(babyPath("/sleep"), { method: "POST", body });
  } catch (e) {
    // The other parent answered first: nothing was added (the server checked), just close.
    if (state.addingFor && e.message === ALREADY_ANSWERED) { $("manual-dialog").close(); toast(t("prompt.answered")); refreshStatus(); return; }
    // The sleep being edited was deleted meanwhile (#412).
    if (editing && isSleepGone(e)) { closeGoneSleep("comments.sleepGone"); return; }
    showSheetError("manual-error", sleepRefusalText(e)); return;
  }
  // "Same as last time" follows the newest finished sleep (this week's log is newest first, and a
  // running sleep may come before it): a fix to an older sleep doesn't change it.
  if (!editing || (state.log?.current && state.log.rows.find((r) => r.end_at)?.id === editing.id)) rememberSleepTags(state.baby.id, readTagChips($("manual-tags")));
  $("manual-dialog").close();
  toast(t(editing ? "manual.updated" : "manual.added"));
  $("view-log").hidden ? refreshStatus() : openLog({ keepRange: true });
}
function onDeleteManual() {
  if (editing) openDeleteConfirm(editing);
}

// ---------------- add several sleeps at once (#38) ----------------
// Rows of date, fell asleep, woke up and note, saved together with POST /sleep/bulk: all or
// nothing. The server checks every row (future, wake-up before start, overlaps with the log
// and with the other rows) and answers with each problem by row, which is shown under that
// row; nothing is saved until every row is fine. A row identical to a sleep already in the
// log is skipped and marked "Duplicate, skipped". The times are on the baby's clock, like
// the Add sheet (#12): fromBabyInput() turns each into an instant, DST nights included.

/** The most rows one save may carry: BULK_MAX_ROWS in tuning.py (tests keep them equal). */
const BULK_MAX_ROWS = 200;
/** A sleep longer than this (minutes) is questioned before sending, on Add several and on the
 *  Add / Edit sheet (#236): "14:30 → 14:15" typed for 15:15 would otherwise become a 23 h 45 min
 *  sleep (the next-morning rule), and a wrong day or year in the sheet's picker a 34 h or a
 *  year-long one. It is a warning, not a block: saving again saves it as it is. 16 h is longer
 *  than any real night. BULK_LONG_SLEEP_MIN in tuning.py, which flags an uploaded file's lines
 *  (tests keep them equal). */
const BULK_LONG_MIN = 16 * 60;
/** "Is this right? 34h 00m asleep." for a sleep from startMs to endMs longer than
 *  BULK_LONG_MIN, else null. The one check Add several and the Add / Edit sheet share (#236). */
function longSleepQuestion(startMs, endMs) {
  const minutes = (endMs - startMs) / 6e4;
  return minutes > BULK_LONG_MIN ? t("bulk.warn.long", { dur: fmtDur(minutes) }) : null;
}
// The screen's rows and, once saved, the server's answer. Kept while the parent steps away
// (Back keeps what was typed), and started afresh for another baby or after a save.
let bulk = null;
// The screen that opened Add several, where ✕ and Cancel go back to (#314): "main" (Today,
// through the add sheet's "Add several…") or "log" (the log's menu). Kept when the screen opens
// itself again ("Add more", Back from the upload preview).
let bulkFrom = "main";
// A row's remove button (#314): the sheets' thin ✕ line drawing, in the text colour.
const CLOSE_ICON = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
// Problem codes from the server (SleepBulkProblem.type) -> the text shown under the row. The
// Add / Edit sheet uses the same words for the same codes (sleepRefusalText, #112).
const BULK_PROBLEM_KEYS = {
  naive_time: "bulk.err.naive",
  end_before_start: "bulk.err.endBeforeStart",
  start_in_future: "bulk.err.startFuture",
  end_in_future: "bulk.err.endFuture",
  overlaps_existing: "bulk.err.overlapsLog",
  overlaps_row: "bulk.err.overlapsRow",
  // Only from an uploaded file (#38, slice 2).
  missing_value: "import.err.missing",
  bad_time: "import.err.badTime",
  clock_gap: "import.err.clockGap",
  bad_tag: "import.err.badTag",
  note_too_long: "import.err.noteTooLong",
  still_asleep: "import.err.stillAsleep",
  // From the API too (manual add, edit, "Add several"): a time before 2000 (#156).
  too_early: "when.err.tooEarly",
};
/** What the Add / Edit sheet says when the server refused the sleep (#112): the app's own
 *  translated words for a refusal code it knows (a 409's `code`, or the type of each problem
 *  of a 422), else the error's message as before (no connection, another refusal). So a parent
 *  never sees the server's English ("end_at cannot be in the future"), whatever the language. */
function sleepRefusalText(e) {
  const codes = e.code ? [e.code] : (e.detail || []).map((p) => p.type);
  const keys = codes.map((c) => BULK_PROBLEM_KEYS[c]);
  if (!keys.length || !keys.every(Boolean)) return e.message;
  return [...new Set(keys)].map((k) => t(k)).join(" "); // a start and an end refused alike: once
}

/** What the big button's toast and the "Earlier…" sheet (also "Was this right?", #527) say
 *  when the server refused a start, a stop or an edit (#253): the Add / Edit sheet's words for a refusal code (sleepRefusalText),
 *  the app's words for "already sleeping" / "not sleeping" (TAP_REFUSAL_KEYS), else the
 *  error's message as before (another refusal, no connection, a 5xx). Only the text shown
 *  changes: e.message stays the server's, which the retry, "did my tap land?" and the offline
 *  queue still match. */
function startStopRefusalText(e) {
  const key = e instanceof ApiError && e.status === 409 && !e.code ? TAP_REFUSAL_KEYS.get(e.message) : null;
  return key ? t(key) : sleepRefusalText(e);
}

/** Whether a request about one sleep (Edit save, Delete, Fix start / wake-up time, Reopen,
 *  an answer to "Was this right?") was refused because that sleep is gone (#412): the other parent deleted it while a sheet
 *  about it was open. Told by the status alone, not the server's English ("Sleep entry not
 *  found"). The same 404 comes when this person lost access to the baby meanwhile ("Baby not
 *  found"): as for comments (#253), the same words and the same reload serve both. */
function isSleepGone(e) {
  return e instanceof ApiError && e.status === 404;
}
/** After isSleepGone (#412): close every sheet about that sleep (the delete question, the
 *  Edit sheet, "Earlier…" / "Was this right?", the sleep's sheet), say so in the app's words (``key``), and reload
 *  the screen behind as after a save, so the deleted sleep leaves it. Every retry would be
 *  refused the same way, so keeping a sheet open would only trap the parent. */
function closeGoneSleep(key) {
  deleting = null;
  for (const id of ["delete-dialog", "manual-dialog", "when-dialog", "sleep-dialog"]) {
    if ($(id).open) $(id).close();
  }
  toast(t(key)); // after the sheets close, so it shows on the screen behind (toastHome)
  $("view-log").hidden ? refreshStatus() : openLog({ keepRange: true });
}

/** An empty row on `date` ("YYYY-MM-DD", the baby's calendar). */
// A row's `problems` are { text } (shown as is) or, for an overlap with another row,
// { key, other } with `other` the other row itself, so its number is worked out when drawn
// and stays right after a row is removed.
function bulkEmptyRow(date) {
  return { date, start: "", end: "", notes: "", problems: [], warning: null, longOk: null, status: null };
}
/** "2026-03-26" -> "2026-03-27": the next calendar day (no clock involved). */
function bulkNextDate(date) {
  return new Date(Date.parse(`${date}T12:00:00Z`) + 864e5).toISOString().slice(0, 10);
}
/** A row the parent hasn't started: no times and no note (the date is always prefilled). */
function bulkRowIsBlank(row) {
  return !row.start && !row.end && !row.notes.trim();
}
/** The instants (ms) a row means on the baby's clock, or NaN for a field that isn't a real
 *  time. A wake-up earlier on the clock than the fell-asleep time is the next morning
 *  (20:00 → 06:00 is a night), so one date per row is enough. The same time for both is
 *  left on the same day: the server then says the wake-up must be after the start. */
function bulkRowTimes(row) {
  const { startValue, endValue } = bulkRowValues(row);
  return { startMs: fromBabyInput(startValue), endMs: fromBabyInput(endValue) };
}
/** A row's two times as picker values ("2026-03-27T02:30"), the wake-up on the next date when
 *  it is earlier on the clock than the fell-asleep time (see bulkRowTimes). */
function bulkRowValues(row) {
  const endDate = row.end && row.start && row.end < row.start ? bulkNextDate(row.date) : row.date;
  return { startValue: `${row.date}T${row.start}`, endValue: `${endDate}T${row.end}` };
}
/** The request body for the rows that aren't blank, which row of the screen each one is
 *  (`sent[i]` = screen row of request row i), and the rows that can't be sent (a missing or
 *  half-typed date or time): screen row -> problem text. */
function bulkPayload(rows) {
  const body = { rows: [] }, sent = [], local = new Map();
  rows.forEach((row, i) => {
    if (bulkRowIsBlank(row)) return;
    const { startMs, endMs } = bulkRowTimes(row);
    if (Number.isNaN(startMs) || Number.isNaN(endMs)) { local.set(i, t("bulk.err.pickTimes")); return; }
    body.rows.push({ start_at: new Date(startMs).toISOString(), end_at: new Date(endMs).toISOString(),
      notes: row.notes.trim() || null });
    sent.push(i);
  });
  return { body, sent, local };
}
/** One problem from the server as a row problem (see bulkEmptyRow). An overlap with another
 *  row points at that row of the screen. An unknown problem (e.g. the server's own check of a
 *  too-long note) shows the server's text. */
function bulkProblemText(problem, sent, rows) {
  if (problem.type === "end_before_start") {
    // A typed time in the spring gap is the real reason, when there is one (#164).
    const { startValue, endValue } = bulkRowValues(rows[sent[problem.loc[2]]]);
    return { text: t(wakeBeforeStartKey(startValue, endValue)) };
  }
  const key = BULK_PROBLEM_KEYS[problem.type];
  if (!key) return { text: String(problem.msg || "").replace(/^Value error, /, "") };
  const other = problem.ctx?.other_row;
  return other === undefined ? { text: t(key) } : { key, other: rows[sent[other]] };
}
/** The texts shown under a row. An overlap names the other row by its number now; one whose
 *  other row was removed is dropped (there is nothing left on the screen to overlap). */
function bulkProblemLines(row) {
  const lines = row.problems.flatMap((p) => {
    if (!p.other) return [p.text];
    const n = bulk.rows.indexOf(p.other);
    return n < 0 ? [] : [t(p.key, { n: n + 1 })];
  });
  return [...new Set(lines)]; // each text once: a start and an end before 2000 say it once (#156)
}
/** What a row's times are, to tell whether the parent changed them after a warning. */
function bulkTimesKey(row) {
  return `${row.date} ${row.start} ${row.end}`;
}
/** Mark the sent rows longer than BULK_LONG_MIN that the parent hasn't confirmed yet (a row
 *  is confirmed by tapping Save all again without changing its times). Returns how many. */
function bulkFlagLongRows(body, sent) {
  let flagged = 0;
  body.rows.forEach((r, n) => {
    const row = bulk.rows[sent[n]];
    const question = longSleepQuestion(Date.parse(r.start_at), Date.parse(r.end_at));
    if (!question || row.longOk === bulkTimesKey(row)) return;
    row.warning = question;
    row.longOk = bulkTimesKey(row); // the next Save all with the same times saves it
    flagged++;
  });
  return flagged;
}
/** Bring the first row with a problem or a warning into view: with many rows it can be far
 *  from the message and the buttons at the bottom. */
function bulkScrollToFirstMarked() {
  $("bulk-rows").querySelector?.(".has-problem, .has-warning")?.scrollIntoView?.({ block: "center", behavior: "smooth" });
}
/** Note the screen showing (Today or the log) as the one ✕ and Cancel go back to (#314).
 *  From Add several itself or the upload preview it stays as it was. */
function noteBulkFrom() {
  if (!$("view-main").hidden) bulkFrom = "main";
  else if (!$("view-log").hidden) bulkFrom = "log";
}
/** Open the screen, keeping unsaved rows of the same baby. */
function openBulk() {
  noteBulkFrom();
  if (!bulk || bulk.babyId !== state.baby.id || bulk.result) {
    bulk = { babyId: state.baby.id, rows: [bulkEmptyRow(toBabyInput(Date.now()).slice(0, 10))], result: null };
  }
  show("bulk");
  $("bulk-hint").textContent = t("bulk.hint", { baby: isolate(state.baby.name) });
  $("bulk-error").textContent = "";
  renderBulk();
}
/** ✕ or Cancel: back to the screen that opened Add several (the log on the week it showed).
 *  Typed rows are kept, as before (openBulk). */
function closeBulk() {
  if (bulkFrom === "log") openLog({ keepRange: true });
  else openMain();
}
/** Draw the rows from `bulk` (the fields, each row's problems or, after saving, its result). */
function renderBulk() {
  const done = Boolean(bulk.result);
  const today = toBabyInput(Date.now()).slice(0, 10);
  const field = (i, f, type, value, extra = "") =>
    `<input type="${type}" data-i="${i}" data-f="${f}" value="${escapeHtml(value)}" ${extra}>`;
  $("bulk-rows").innerHTML = bulk.rows.map((r, i) => { const lines = bulkProblemLines(r); return `
    <fieldset class="bulk-row${lines.length ? " has-problem" : r.warning ? " has-warning" : ""}" ${done ? "disabled" : ""}>
      <div class="bulk-row-head">
        <span class="bulk-num">${escapeHtml(t("bulk.row", { n: i + 1 }))}</span>
        ${r.status ? `<span class="bulk-status ${r.status}">${escapeHtml(t(r.status === "added" ? "bulk.status.added" : "bulk.status.duplicate"))}</span>` : ""}
        ${done || bulk.rows.length < 2 ? "" : `<button type="button" class="link bulk-remove" data-remove="${i}" aria-label="${escapeHtml(t("bulk.removeRow", { n: i + 1 }))}">${CLOSE_ICON}</button>`}
      </div>
      <label><span>${escapeHtml(t("bulk.date"))}</span>${field(i, "date", "date", r.date, `max="${today}"`)}</label>
      <div class="bulk-times">
        <label><span>${escapeHtml(t("field.fellAsleep"))}</span>${field(i, "start", "time", r.start)}</label>
        <label><span>${escapeHtml(t("field.wokeUp"))}</span>${field(i, "end", "time", r.end)}</label>
      </div>
      <label><span>${escapeHtml(t("field.notes"))}</span>${field(i, "notes", "text", r.notes, `maxlength="2000" dir="auto" placeholder="${escapeHtml(t("common.optionalPlaceholder"))}"`)}</label>
      ${lines.map((p) => `<p class="error bulk-problem">${escapeHtml(p)}</p>`).join("")}
      ${r.warning && !lines.length ? `<p class="bulk-warning">${escapeHtml(r.warning)}</p>` : ""}
    </fieldset>`; }).join("");
  $("bulk-add").hidden = done;
  $("bulk-cancel").hidden = done; // after a save: Add more and View log (two fit at 320 px)
  $("bulk-add").disabled = bulk.rows.length >= BULK_MAX_ROWS;
  $("bulk-save").hidden = done;
  $("bulk-more").hidden = !done;
  $("bulk-done").hidden = !done;
  const summary = $("bulk-summary");
  summary.hidden = !done;
  summary.textContent = done ? bulkSummary(bulk.result) : "";
}
/** "Added 3 sleeps." and, when there were any, "1 duplicate skipped." Nothing added (every
 *  row a duplicate): "Nothing new to add: 1 duplicate skipped.", not "Added 0 sleeps." (#164). */
function bulkSummary({ added, skipped }) {
  if (!added && skipped) return tn("bulk.nothingNew", skipped, { n: skipped });
  const parts = [tn("bulk.added", added, { n: added })];
  if (skipped) parts.push(tn("bulk.skipped", skipped, { n: skipped }));
  return parts.join(" ");
}
/** Typing in a field: keep the value in `bulk` (no redraw, so the keyboard stays put). */
function onBulkInput(ev) {
  const { i, f } = ev.target.dataset;
  if (bulk && f && bulk.rows[i]) bulk.rows[i][f] = ev.target.value;
}
/** "+ Add row": a new row on the date of the last one (a gap is usually filled in order). */
function onBulkAddRow() {
  if (bulk.rows.length >= BULK_MAX_ROWS) return;
  bulk.rows.push(bulkEmptyRow(bulk.rows.at(-1)?.date || toBabyInput(Date.now()).slice(0, 10)));
  renderBulk();
  $("bulk-rows").lastElementChild?.querySelector("[data-f=start]")?.focus();
}
function onBulkRowsClick(ev) {
  const btn = ev.target.closest("[data-remove]");
  if (!btn || !bulk || bulk.result) return;
  bulk.rows.splice(Number(btn.dataset.remove), 1);
  renderBulk();
}
/** "Save all": rows that can't be sent are marked here; the rest go to the server, which saves
 *  all of them or, if any has a problem, none, and says which. */
async function onSaveBulk() {
  const err = $("bulk-error"), btn = $("bulk-save");
  if (btn.disabled) return; // a second tap while the first save is still running
  err.textContent = "";
  err.classList.toggle("is-warning", false); // red again, unless it is only the question below
  for (const r of bulk.rows) { r.problems = []; r.warning = null; }
  const { body, sent, local } = bulkPayload(bulk.rows);
  for (const [i, text] of local) bulk.rows[i].problems.push({ text });
  if (local.size) { err.textContent = t("bulk.err.fixRows"); renderBulk(); bulkScrollToFirstMarked(); return; }
  if (!body.rows.length) { err.textContent = t("bulk.err.empty"); renderBulk(); return; }
  if (bulkFlagLongRows(body, sent)) {
    // "Is this right?" is a question, not an error: amber, like the row (#164).
    err.textContent = t("bulk.err.checkLong"); err.classList.toggle("is-warning", true);
    renderBulk(); bulkScrollToFirstMarked(); return;
  }
  const forBaby = bulk;
  busy(btn, true);
  let answer;
  logChanged();
  try { answer = await api(babyPath("/sleep/bulk"), { method: "POST", body }); }
  catch (e) {
    if (bulk !== forBaby) return;
    const perRow = e.status === 422 && e.detail?.filter((p) => p.loc?.[1] === "rows" && Number.isInteger(p.loc[2]));
    if (perRow?.length) {
      for (const p of perRow) bulk.rows[sent[p.loc[2]]]?.problems.push(bulkProblemText(p, sent, bulk.rows));
      err.textContent = t("bulk.err.fixRows");
    } else err.textContent = e.message;
    renderBulk();
    bulkScrollToFirstMarked();
    return;
  } finally { busy(btn, false); }
  if (bulk !== forBaby) return;
  // Blank rows weren't sent; drop them so the list shows what was saved.
  bulk.rows = sent.map((i, n) => ({ ...bulk.rows[i], status: answer.rows.find((x) => x.index === n)?.status ?? null }));
  bulk.result = answer;
  renderBulk(); // the summary under the rows says what was saved (no toast over the buttons)
}

// ---------------- upload a file of sleeps (#38, slice 2) ----------------
// From the "Add several" screen: pick a CSV or Excel file (the template, or an exported file
// edited), see the server's preview (POST /sleep/import?dry_run=true: each line "will add",
// "duplicate, skipped" or its problems; nothing saved), then Import. The server reads the
// times on the baby's clock and saves all or nothing, with the same checks as "Add several";
// a very long sleep is flagged as on the form (a warning, not a block).

// The file picked and the server's answer: { babyId, file, answer, saved }. A new pick, or
// leaving for another baby, starts afresh; an answer for an older pick is dropped.
let upload = null;
// Whole-file problems from the server (SleepImportFileProblem.type) -> the text shown.
const IMPORT_FILE_KEYS = {
  too_big: "import.err.tooBig",
  unreadable: "import.err.unreadable",
  bad_quote: "import.err.badQuote",
  missing_columns: "import.err.missingColumns",
  no_rows: "import.err.noRows",
  too_many_rows: "import.err.tooManyRows",
  too_many_new: "import.err.tooManyNew",
};
// The file's own column names (English, as in the export and the template), named in a
// line's problem so the parent finds the cell.
const IMPORT_COLUMNS = {
  start_at: "Fell asleep", end_at: "Woke up", notes: "Notes",
  fell_asleep_where: "Fell asleep where", fell_asleep_how: "Fell asleep how",
};

/** The picked file as the request body (multipart, field "file"). */
function uploadBody(file) {
  const form = new FormData();
  form.append("file", file);
  return form;
}
/** "Upload a file": the hidden file input changed. */
function onImportFile(ev) {
  const file = ev.target.files?.[0];
  ev.target.value = ""; // so picking the same file again (after fixing it) is a change too
  // The log's "Upload a file" (#313) skips Add several: its Back from the preview opens Add
  // several, whose ✕ should then go back to the log (#314 review).
  noteBulkFrom();
  if (file) previewUpload(file);
}
/** Send the file for a preview and show the import screen with the answer. */
async function previewUpload(file) {
  const mine = { babyId: state.baby.id, file, answer: null, saved: false };
  upload = mine;
  show("import");
  $("import-hint").textContent = t("import.hint", { file: isolate(file.name), baby: isolate(state.baby.name) });
  $("import-rows").innerHTML = "";
  $("import-error").textContent = "";
  $("import-summary").textContent = t("import.reading");
  renderUploadButtons();
  let answer;
  try { answer = await api(babyPath("/sleep/import?dry_run=true"), { method: "POST", body: uploadBody(file) }); }
  catch (e) {
    if (upload !== mine) return;
    $("import-summary").textContent = "";
    $("import-error").textContent = uploadErrorText(e);
    return;
  }
  if (upload !== mine) return;
  mine.answer = answer;
  renderUpload();
}
/** A failed upload as one sentence: a whole-file problem in the app's language, else the
 *  error's own text (no connection, server error). */
function uploadErrorText(e) {
  const p = e.status === 422 && e.detail?.length === 1 && e.detail[0].loc?.length === 1 ? e.detail[0] : null;
  const key = p && IMPORT_FILE_KEYS[p.type];
  // Numbers in the reader's own way: "2,000" (the limits now reach the thousands).
  const num = (x) => (typeof x === "number" ? fmtNum(x) : x);
  // A line number (bad_quote, #247) as the preview shows it: "Line 1234".
  return key ? t(key, { max: num(p.ctx?.max), rows: num(p.ctx?.rows), line: p.ctx?.line }) : e.message;
}
/** One problem of a line as text: the column, then what's wrong. An overlap names the other
 *  line by the number the file gives it. */
function uploadProblemText(p, rows) {
  const column = IMPORT_COLUMNS[p.loc?.[3]];
  const key = BULK_PROBLEM_KEYS[p.type];
  let text;
  if (p.type === "overlaps_row") text = t("import.err.overlapsLine", { n: rows[p.ctx?.other_row]?.line ?? "?" });
  else text = key ? t(key) : String(p.msg || "");
  // Times and tags name their column; an overlap or the future is about the whole sleep.
  const whole = ["overlaps_row", "overlaps_existing", "end_before_start"].includes(p.type);
  return column && !whole ? `${column}: ${text}` : text;
}
/** A line of the file as a card: its line number and status, the sleep (or the cells as
 *  written, when they couldn't be read), the note and tags, problems and the long warning. */
function uploadRowHtml(r, rows) {
  const status = { new: "import.status.new", added: "bulk.status.added", duplicate: "bulk.status.duplicate", problem: "import.status.problem" }[r.status];
  const minutes = r.start_at && r.end_at ? (Date.parse(r.end_at) - Date.parse(r.start_at)) / 6e4 : null;
  const when = minutes !== null
    ? `${fmtDay(r.start_at)} · ${fmtTime(r.start_at)} – ${fmtTime(r.end_at)} · ${fmtDur(minutes)}`
    : `${r.start_text || "—"} – ${r.end_text || "—"}`; // "–", not an arrow: right in Hebrew too
  // The cells as written are only digits, "-", ":", "+" and spaces: nothing in them says which
  // way they read, so a browser may lay them out right to left on a Hebrew page, start and end
  // swapped (#234). They read left to right, start first, in both languages. A readable line is
  // in the app's words, so it keeps the page's direction.
  const dir = minutes === null ? ' dir="ltr"' : "";
  const extra = [isolate(r.notes), sleepTagsText(r)].filter(Boolean).join(" · ");
  const problems = r.problems.map((p) => uploadProblemText(p, rows));
  const cls = problems.length ? " has-problem" : r.long ? " has-warning" : "";
  return `<div class="bulk-row import-row${cls}">
      <div class="bulk-row-head">
        <span class="bulk-num">${escapeHtml(t("import.line", { n: r.line }))}</span>
        <span class="bulk-status ${escapeHtml(r.status)}">${escapeHtml(t(status))}</span>
      </div>
      <p class="import-when"><bdi${dir}>${escapeHtml(when)}</bdi></p>
      ${extra ? `<p class="hint import-extra">${escapeHtml(extra)}</p>` : ""}
      ${problems.map((x) => `<p class="error bulk-problem">${escapeHtml(x)}</p>`).join("")}
      ${r.long && !problems.length ? `<p class="bulk-warning">${escapeHtml(t("bulk.warn.long", { dur: fmtDur(minutes) }))}</p>` : ""}
    </div>`;
}
/** "12 to add · 2 duplicates, skipped · 1 line with a problem" (the preview). */
function uploadSummary({ added, skipped, problems }) {
  if (!added && !skipped && !problems) return "";
  if (!added && !problems) return tn("import.nothingNew", skipped, { n: skipped });
  const parts = [tn("import.willAdd", added, { n: added })];
  if (skipped) parts.push(tn("import.duplicates", skipped, { n: skipped }));
  if (problems) parts.push(tn("import.problemLines", problems, { n: problems }));
  return parts.join(" · ");
}
/** Draw the preview, or after saving, what was saved. */
function renderUpload() {
  const { answer, saved } = upload;
  $("import-rows").innerHTML = answer.rows.map((r) => uploadRowHtml(r, answer.rows)).join("");
  $("import-summary").textContent = saved ? bulkSummary(answer) : uploadSummary(answer);
  $("import-error").textContent = !saved && answer.problems ? t("import.err.fixFile") : "";
  renderUploadButtons();
  if (!saved && answer.problems) $("import-rows").querySelector?.(".has-problem")?.scrollIntoView?.({ block: "center", behavior: "smooth" });
}
/** Import N sleeps only when the preview has no problem and something to add; after saving,
 *  View log. */
function renderUploadButtons() {
  const answer = upload?.answer, saved = Boolean(upload?.saved);
  const save = $("import-save");
  save.hidden = saved || !answer || answer.problems > 0 || answer.added === 0;
  save.textContent = answer ? tn("import.save", answer.added, { n: answer.added }) : "";
  $("import-done").hidden = !saved;
  $("import-other").hidden = saved;
}
/** "Import N sleeps": send the same file again, this time to save. If the log changed since
 *  the preview (the other parent added a sleep), nothing is saved: show the new preview. */
async function onImportSave() {
  const btn = $("import-save"), mine = upload;
  if (btn.disabled || !mine?.answer || mine.saved) return; // a second tap while saving
  $("import-error").textContent = "";
  busy(btn, true);
  let answer, failure;
  logChanged();
  try { answer = await api(babyPath("/sleep/import"), { method: "POST", body: uploadBody(mine.file) }); }
  catch (e) { failure = e; }
  finally { busy(btn, false); }
  if (upload !== mine) return;
  if (failure) {
    if (failure.status === 422 && failure.detail?.some((p) => p.loc?.[1] === "rows")) {
      await previewUpload(mine.file);
      if (upload?.file === mine.file) $("import-error").textContent = t("import.err.changed");
    } else $("import-error").textContent = uploadErrorText(failure);
    return;
  }
  mine.answer = answer;
  mine.saved = true;
  renderUpload();
}

// ---------------- delete a sleep: ask first (#18) ----------------
// Deleting a sleep also deletes its note and every comment on it, the consultant's too (the
// database cascades), and it can't be undone. So "Delete this sleep?" asks first, and says
// so when there is a note or comments (Yotam, 5 Dec).
let deleting = null;
async function openDeleteConfirm(entry) {
  deleting = entry;
  const warn = $("delete-warning"), ok = $("delete-confirm");
  $("delete-error").textContent = "";
  warn.hidden = true; warn.textContent = "";
  // Not before the warning is known: a tap must never skip it.
  ok.disabled = true;
  $("delete-dialog").showModal();
  // Fresh: a note or a comment may have been added since the log loaded (the other parent,
  // the consultant). The log row of this sleep, read again, has both: the newest sleep that
  // starts before 1 ms after its start is this one. If it can't be read, the log's values.
  let { notes, comment_count: comments = 0 } = entry;
  try {
    const until = new Date(Date.parse(entry.start_at) + 1).toISOString();
    const [row] = await api(babyPath(`/sleep?${new URLSearchParams({ until, limit: "1" })}`));
    if (row?.id === entry.id) ({ notes, comment_count: comments } = row);
  } catch { /* keep the log's values */ }
  if (deleting !== entry) return;
  const text = deleteWarning(Boolean(notes), comments);
  if (text) { warn.textContent = text; warn.hidden = false; }
  ok.disabled = false;
}
/** The warning for a sleep with a note and/or comments, or null when it has neither. */
function deleteWarning(hasNote, comments) {
  if (hasNote && comments) return tn("deleteSleep.noteAndComments", comments, { n: comments });
  if (comments) return tn("deleteSleep.comments", comments, { n: comments });
  return hasNote ? t("deleteSleep.note") : null;
}
async function onConfirmDelete() {
  const entry = deleting, btn = $("delete-confirm");
  if (!entry) return;
  busy(btn, true);
  logChanged();
  try { await api(babyPath(`/sleep/${entry.id}`), { method: "DELETE" }); }
  catch (e) {
    busy(btn, false);
    // Already deleted elsewhere: gone, as wanted, so "no longer in the log", not "Deleted" (#412).
    if (isSleepGone(e)) { closeGoneSleep("unread.sleepGone"); return; }
    $("delete-error").textContent = e.message; return;
  }
  deleting = null;
  $("delete-dialog").close(); $("manual-dialog").close();
  toast(t("manual.deleted")); openLog({ keepRange: true });
}
function closeDeleteConfirm() { deleting = null; $("delete-dialog").close(); }

// ---------------- family sheet ----------------
// "Quiet night" (#318, drawing Family): the people as hairline rows in two groups, Parents
// and Consultant, then the pending invitations, and Invite someone (opens the invite sheet).
// Who sees which button is as before; only the layout changed.
async function openFamily() {
  $("family-title").textContent = t("family.titleOf", { baby: isolate(state.baby.name) });
  $("family-intro").textContent = t("family.intro", { baby: isolate(state.baby.name) });
  $("family-error").textContent = "";
  if (!$("family-dialog").open) $("family-dialog").showModal();
  await renderFamily();
}
/** Whole days from today to the end date `iso`, on the phone's calendar: the end date's day
 *  minus today's (an end at 23:59 tomorrow is 1, today is 0). Display only: whether access
 *  has ended is the server's has_access, never this. `now` is for tests. Used by the family
 *  rows, and meant for the consultant home (#319). */
function daysLeft(iso, now = new Date()) {
  const end = new Date(iso);
  const day = (d) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  return Math.round((day(end) - day(now)) / 864e5);
}
/** "30 days left", "1 day left", or "last day today" (0 or less), in the app's language. */
function daysLeftText(iso, now = new Date()) {
  const n = daysLeft(iso, now);
  return n <= 0 ? t("family.lastDay") : tn("family.daysLeft", n, { n });
}
/** One person's row: name, "(you)", email, and for a consultant "until {date} · {n} days
 *  left", or "access ended" (from the server's has_access) in the warning colour. */
function personRow(x, buttons) {
  let sub = `<span class="sub">${emailHtml(x.email)}</span>`;
  if (x.role === "consultant") {
    sub += !x.has_access
      ? `<span class="sub ended">${t("family.accessEnded")}</span>`
      : `<span class="sub">${x.access_until ? `${t("family.until", { date: fmtDate(x.access_until) })} · ${daysLeftText(x.access_until)}` : t("family.noEndDate")}</span>`;
  }
  return `<li class="person"><span class="who"><span class="name">${isolate(escapeHtml(x.display_name))}${x.is_me ? t("family.youSuffix") : ""}</span>${sub}</span>`
    + (buttons.length ? `<span class="acts">${buttons.join("")}</span>` : "") + "</li>";
}
/** A group's heading: "PARENTS · can log and edit". */
function peopleLabel(group, can) {
  return `<h4 class="people-label"><span class="people-group">${t(group)}</span> · ${t(can)}</h4>`;
}
async function renderFamily() {
  const myMembership = state.me.babies.find((b) => b.id === state.baby.id);
  // A consultant whose access ended can only see/extend their own access.
  if (myMembership && !myMembership.has_access) {
    $("member-list").innerHTML = `<ul class="member-list"><li class="person"><span class="who"><span class="name">${t("family.yourAccessEnded", { date: myMembership.access_until ? fmtDate(myMembership.access_until) : "" })}</span><span class="sub">${t("family.extendHint")}</span></span><span class="acts"><button class="act" data-act="extend-self">${t("family.extend")}</button></span></li></ul>`;
    $("pending-wrap").hidden = true; $("invite-open").hidden = true; $("family-intro").hidden = true;
    $("member-list").querySelector("[data-act=extend-self]").addEventListener("click", () => openUntil({ id: null, self: true, access_until: myMembership.access_until }));
    return;
  }
  $("family-intro").hidden = false;
  // Hidden until this family's members arrive: a failed load never shows the button as it
  // was for the family (or baby) shown before (review on #348).
  $("invite-open").hidden = true;
  let m;
  try { m = state.members = await api(babyPath("/members")); }
  catch (e) { $("family-error").textContent = e.message; return; }
  const me = m.members.find((x) => x.is_me);
  const parents = m.members.filter((x) => x.role === "parent");
  const consultants = m.members.filter((x) => x.role === "consultant");
  const row = (x) => {
    const acts = [];
    if (x.role === "consultant" && (isParent() || x.is_me)) acts.push(`<button class="act" data-act="until" data-id="${x.id}">${t(x.has_access ? "family.changeDate" : "family.extend")}</button>`);
    if (x.role === "consultant" && isParent() && !x.is_me) acts.push(`<button class="act danger" data-act="remove" data-id="${x.id}">${t("family.remove")}</button>`);
    if (x.is_me && (x.role === "consultant" || parents.length > 1)) acts.push(`<button class="act danger" data-act="leave" data-id="${x.id}">${t("family.leave")}</button>`);
    return personRow(x, acts);
  };
  $("member-list").innerHTML = peopleLabel("family.parents", "family.parentsCan")
    + `<ul class="member-list">${parents.map(row).join("")}</ul>`
    + (consultants.length ? peopleLabel("family.consultants", "family.consultantsCan") + `<ul class="member-list">${consultants.map(row).join("")}</ul>` : "");

  $("pending-wrap").hidden = !m.invitations.length;
  $("pending-list").innerHTML = m.invitations.map((i) => `<li class="person"><span class="who"><span class="name">${emailHtml(i.email)} <span class="badge ${i.role}">${t(`role.badge.${i.role}`)}</span></span><span class="sub">${i.invited_by ? t("family.invitedBy", { who: isolate(escapeHtml(i.invited_by)) }) : t("family.invited")} · ${t("family.expires", { date: fmtDate(i.expires_at) })}</span></span>${isParent() ? `<span class="acts"><button class="act danger" data-act="revoke" data-id="${i.id}">${t("common.cancel")}</button></span>` : ""}</li>`).join("");

  $("invite-open").hidden = !(m.can_invite_parent || m.can_invite_consultant);
  if ($("invite-dialog").open) applyInviteRoles(m); // after a send: the seats left now

  $("member-list").querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => onMemberAction(b.dataset.act, b.dataset.id, me)));
  $("pending-list").querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => onRevoke(b.dataset.id)));
}

// ---------------- About {baby} (#455) ----------------
/** Counts the openings of the sheet, so a save that answers late (slow connection) knows
 *  whether the sheet it came from is still the one shown (QA on #466). */
let detailsOpening = 0;
/** The sheet on screen: ``{ baby, ask, saved }``. ``ask``: it is the "Tell us about {baby}"
 *  pop-up; ``saved``: its Save went through. Null when closed by a sign-out. */
let detailsSheet = null;
/** Babies this phone knows have saved details (saved_at set). Saved never goes back to "not
 *  saved", so the pop-up's check doesn't ask the server about them again in this run. */
const detailsKnownSaved = new Set();
/** More's "Baby details": the five answers in their sheet, loaded fresh each time. Parents
 *  can change them and Save; an active consultant sees the same fields read-only (disabled),
 *  with Close instead of Cancel, no Save and no "don't write names" hint (that's for the
 *  parents who write). A failed load opens nothing and says why. */
async function openDetails() {
  const babyId = state.baby.id, btn = $("more-details");
  let d;
  busy(btn, true);
  try { d = await api(babyPath("/details")); }
  catch (e) { toast(e.message); return; }
  finally { busy(btn, false); }
  if (state.baby?.id !== babyId) return; // another baby was chosen meanwhile
  if ($("view-more").hidden) return; // another screen was opened while it loaded
  if (d.saved_at) detailsKnownSaved.add(babyId);
  showDetailsSheet(state.baby, d, { ask: false, parent: isParent() });
}
/** Opens the details sheet for ``baby`` (an entry of /api/me) with its answers ``d`` (GET
 *  …/details). ``ask``: as the "Tell us about {baby}" pop-up, with a line saying the
 *  questions are optional and where to change them later, and "Not now" instead of Cancel.
 *  ``parent`` false: read-only, as an active consultant sees it. ``note``: the key of a line
 *  shown at the top instead (answeredMeanwhile's). */
function showDetailsSheet(baby, d, { ask, parent, note = null }) {
  detailsOpening += 1;
  detailsSheet = { baby, ask, saved: false };
  const f = $("details-form"), intro = $("details-intro");
  $("details-title").textContent = t(ask ? "details.ask.title" : "details.title", { baby: isolate(baby.name) });
  // data-i18n too, so a change of language keeps the line that is shown.
  intro.dataset.i18n = note ?? "details.ask.intro";
  intro.textContent = t(intro.dataset.i18n);
  intro.hidden = !ask && !note;
  $("details-fields").innerHTML = detailsFieldsHtml();
  fillDetailsForm(f, d);
  for (const el of f.querySelectorAll("select, textarea")) el.disabled = !parent;
  $("details-fields").querySelector(".hint").hidden = !parent; // the note's "don't write names"
  f.querySelector("button[type=submit]").hidden = !parent;
  $("details-cancel").textContent = t(ask ? "prompt.notNow" : parent ? "common.cancel" : "common.close");
  $("details-error").textContent = "";
  // Already open: the pop-up turning into More's sheet (answeredMeanwhile).
  if (!$("details-dialog").open) $("details-dialog").showModal();
}
async function onSaveDetails(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]"), opening = detailsOpening;
  const sheet = detailsSheet;
  // Still the sheet this save came from? Not when it was closed (Cancel, back) or opened
  // again while the save was on its way: then it's neither closed nor written into.
  const sameSheet = () => opening === detailsOpening && $("details-dialog").open;
  // Read before any await: the form is shared, and while a request stalls "Not now" can
  // open the next baby's pop-up in it (QA on #486, S4).
  const body = detailsFromForm(f);
  busy(btn, true); $("details-error").textContent = "";
  try {
    // A pop-up left open while the other parent answered: their answers are kept (QA on #486).
    if (sheet.ask && await answeredMeanwhile(sheet)) return;
    // The sheet's own baby: the pop-up may ask about a baby other than the one on screen.
    await api(`/api/babies/${sheet.baby.id}/details`, { method: "PUT", body });
    detailsKnownSaved.add(sheet.baby.id);
    sheet.saved = true;
    babySexSaved(sheet.baby.id, body.sex);
    if (sameSheet()) $("details-dialog").close();
    toast(t("details.saved"));
  } catch (e) {
    // The sheet stays open with what was typed; offline, say that a connection is needed.
    // Closed meanwhile: the error comes as a toast, so a lost save isn't silent.
    if (sameSheet()) showSheetError("details-error", e.status === 0 ? t("details.err.offline") : e.message);
    else toast(e.status === 0 ? t("details.err.notSaved") : `${t("details.err.notSaved")} ${e.message}`);
  } finally { busy(btn, false); }
}

/** A parent saved ``babyId``'s sex (#549): it goes on the baby's /api/me entry, and when it is
 *  the baby on screen, Hebrew texts about the baby switch to its girl or boy wording at once,
 *  Today's button and status included (renderStatus), without waiting for the next /api/me. */
function babySexSaved(babyId, sex) {
  for (const b of state.me?.babies ?? []) if (b.id === babyId) b.sex = sex;
  if (state.baby?.id === babyId && setBabySex(sex) && state.status) renderStatus();
}

// ---------------- "Tell us about {baby}" (#455 slice 2) ----------------
// Parents of a baby with no details saved (added before #455, by a consultant, or by an older
// app) are asked the same five questions in the same sheet, when Today opens or the app comes
// back to the front, after the questions about the log (checkPrompt) and under their rule
// (mainScreenBusy). Save, even with every question blank, marks them saved on the server: no
// parent is asked again. "Not now" (or the phone's back button) is kept on this phone for the
// baby's sleep day (until 07:00, so not again at a night waking), also after Log out and a new
// sign-in (Yotam on #486). With two babies, the one on screen first, then the next, each by name.
/** The key that keeps a "Not now" on this phone: its value is the baby's sleep day. */
const detailsLaterKey = (babyId) => `detailsLater:${babyId}`;

/** The babies to ask about now, in order: ``current`` (the baby on screen) first, then the
 *  person's other babies where they are a parent with access (``babies``: /api/me's). Left
 *  out: babies known to be saved, and babies put off with "Not now" in their sleep day at
 *  ``nowMs`` (``laterOf(babyId)``: the sleep day kept, or null). */
function babiesToAskAbout(current, babies, laterOf, nowMs) {
  const others = babies.filter((b) => b.id !== current.id && b.role === "parent" && b.has_access);
  return [current, ...others].filter((b) => !detailsKnownSaved.has(b.id)
    && laterOf(b.id) !== sleepDayOf(nowMs, b.timezone));
}

/** Opens "Tell us about {baby}" for the first baby in babiesToAskAbout's order whose details
 *  the server says were never saved. Parents only (the baby on screen), online only (nothing
 *  to save to otherwise), and never over a busy screen; quiet on any failure: it waits for the
 *  next check. */
async function checkDetailsPrompt() {
  if (!isParent() || mainScreenBusy() || !navigator.onLine) return;
  const stale = startRequest("detailsPrompt"), me = state.me, changesBefore = state.logChanges;
  for (const baby of babiesToAskAbout(state.baby, me?.babies ?? [], (id) => store.get(detailsLaterKey(id)), Date.now())) {
    let d;
    try { d = await api(`/api/babies/${baby.id}/details`); } catch { return; }
    // Dropped when, meanwhile, another baby was chosen, another person signed in on this
    // phone (the answer is about the first person's baby; security on #486), or a tap or an
    // edit was saved (the pop-up would cover its result, as the log questions, QA on #486).
    if (stale() || state.me !== me || state.logChanges !== changesBefore) return;
    if (d.saved_at) { detailsKnownSaved.add(baby.id); continue; }
    if (mainScreenBusy()) return;
    showDetailsSheet(baby, d, { ask: true, parent: true });
    return;
  }
}

/** The pop-up ``sheet`` (still blank to this person) may have been answered meanwhile on
 *  another phone, by the other parent (QA on #486). Asks the server again: when saved, the
 *  sheet becomes More's "Baby details" with the saved answers and a line saying so, so a Save
 *  never blanks someone else's answers, and closing it puts nothing off. Returns true when
 *  saved. A failed check returns false: the Save goes on (it fails too, offline) or the next
 *  return to the app checks again. At Save and when the app comes back to the front. */
async function answeredMeanwhile(sheet) {
  let d;
  try { d = await api(`/api/babies/${sheet.baby.id}/details`); } catch { return false; }
  if (!d.saved_at) return false;
  detailsKnownSaved.add(sheet.baby.id);
  // Still this sheet? A sign-out closes it and clears detailsSheet: then nothing is shown.
  if (detailsSheet === sheet && $("details-dialog").open) {
    // Said in the sheet's top line, not the red error line: nothing went wrong.
    showDetailsSheet(sheet.baby, d, { ask: false, parent: true, note: "details.ask.alreadySaved" });
    $("details-intro").scrollIntoView?.({ block: "center", behavior: "smooth" });
  }
  return true;
}

/** The details sheet closed. The pop-up closed without Save ("Not now", the back button) is
 *  put off for the baby's sleep day on this phone; either way the next baby is asked about. */
function onDetailsClosed() {
  const sheet = detailsSheet;
  detailsSheet = null;
  if (!sheet?.ask || !state.me) return;
  if (!sheet.saved) store.set(detailsLaterKey(sheet.baby.id), sleepDayOf(Date.now(), sheet.baby.timezone));
  checkDetailsPrompt();
}

/** Delete every "Not now" that is over, whoever's it was: Log out keeps them (they last until
 *  07:00), so a new sign-in tidies up. Two days back is past 07:00 in every timezone. */
function forgetOldDetailsLater() {
  try {
    const oldest = sleepDayOf(Date.now() - 48 * 3600e3, "UTC");
    const keys = Object.keys(localStorage).filter((k) => k.startsWith("detailsLater:"));
    for (const k of keys) if (store.get(k) <= oldest) store.del(k);
  } catch { /* private mode: nothing kept */ }
}

// ---------------- invite sheet ----------------
/** Opens "Invite someone" (#318) over the Family sheet, or alone from the invite card, with
 *  `preselectRole` chosen when this person may invite it. `m`: the family's GET …/members
 *  (who may be invited); renderFamily keeps the latest in state.members. */
function openInvite(preselectRole, m = state.members) {
  $("invite-form").reset();
  $("invite-result").hidden = true; $("invite-send-error").textContent = "";
  $("invite-cancel").textContent = t("common.cancel");
  // A consultant invites parents only: "Parent", not "Partner".
  $("invite-form").querySelector('input[value="parent"]').nextElementSibling.querySelector("strong").textContent = t(isParent() ? "role.partner" : "role.parent");
  applyInviteRoles(m, preselectRole);
  $("invite-dialog").showModal();
}
/** Shows the role cards this person may invite now (`m`: GET …/members), choosing
 *  `preselectRole`, else the one already chosen, else the first allowed. With no seat left
 *  (after a send took the last one) only the result and Close stay, as the old Family sheet
 *  hid its form. */
function applyInviteRoles(m, preselectRole) {
  const canParent = m.can_invite_parent, canCons = m.can_invite_consultant;
  const f = $("invite-form");
  f.querySelector('input[value="parent"]').closest("label").hidden = !canParent;
  f.querySelector('input[value="consultant"]').closest("label").hidden = !canCons;
  const any = canParent || canCons;
  for (const el of [$("invite-role"), f.email.closest("label"), f.querySelector("button[type=submit]")]) el.hidden = !any;
  if (!any) { $("invite-until-label").hidden = true; return; }
  const allowed = (r) => (r === "parent" ? canParent : canCons);
  const role = [preselectRole, f.role.value].find((r) => r && allowed(r)) || (canParent ? "parent" : "consultant");
  f.querySelector(`input[value="${role}"]`).checked = true;
  syncInviteRole();
}
/** The invite card's Invite on Today: the invite sheet alone, its role chosen. */
async function openInviteFromCard() {
  try { state.members = await api(babyPath("/members")); }
  catch (e) { toast(e.message); return; }
  openInvite($("invite-card").dataset.role);
}
function syncInviteRole() {
  const f = $("invite-form");
  const consultant = f.role.value === "consultant";
  $("invite-until-label").hidden = !consultant;
  f.access_until.required = consultant;
  if (consultant && !f.access_until.value) f.access_until.value = inWeeks(8);
  f.access_until.min = toDateInput(new Date(Date.now() + 864e5));
}
/** The translation key for what's wrong with the invite form as typed, or null when it can be
 *  sent (#326). The form is novalidate, like the Add / Edit sheet: the browser's own bubbles
 *  speak the browser's language, not the app's. The input's validity is still the browser's
 *  (type=email, required, the date's min), so the rules stay the ones the page declares. */
function inviteFormProblem(f) {
  if (f.email.validity.valueMissing) return "family.err.enterEmail";
  if (!f.email.validity.valid) return "family.err.checkEmail";
  if (f.role.value === "consultant" && !f.access_until.validity.valid) return "family.err.pickUntil";
  return null;
}
/** A refused invitation's fixed `code` (#360) and the app's words for it. */
const INVITE_REFUSAL_KEYS = {
  invite_own_email: "family.err.ownEmail",
  invite_already_member: "family.err.alreadyMember",
  invite_parents_full: "family.err.parentsFull",
  invite_consultant_full: "family.err.consultantFull",
};
/** A refused invitation in the app's words, for the invite form and "Add a family".
 *  A refusal with a code the app knows (#360: your own email, already a member, a full family,
 *  the hourly limit with its minutes) gets its own words. Where the server refused a field
 *  (#326), its 422 text is the checker's English ("value is not a valid email address: The
 *  part after the @-sign is a special-use or reserved name…"), so the field it points at picks
 *  the words. Anything else (no code, or a code this app doesn't know yet) keeps the server's
 *  text, so the error is never blank. */
function inviteRefusalText(e) {
  if (e.code === "invite_rate_limited" && e.retryAfterMinutes) {
    return tn("family.err.rateLimited", e.retryAfterMinutes, { n: e.retryAfterMinutes });
  }
  if (INVITE_REFUSAL_KEYS[e.code]) return t(INVITE_REFUSAL_KEYS[e.code]);
  const fields = e.status === 422 && Array.isArray(e.detail) ? e.detail.map((p) => p.loc?.at(-1)) : [];
  if (fields.includes("email")) return t("family.err.checkEmail");
  if (fields.includes("access_until")) return t("family.err.pickUntil");
  return e.message;
}
async function onInvite(ev) {
  ev.preventDefault();
  const f = ev.target, btn = f.querySelector("button[type=submit]");
  const problem = inviteFormProblem(f);
  if (problem) { $("invite-send-error").textContent = t(problem); return; }
  const body = { email: f.email.value.trim(), role: f.role.value };
  if (body.role === "consultant") body.access_until = endOfDayIso(f.access_until.value);
  busy(btn, true); $("invite-send-error").textContent = "";
  try {
    const inv = await api(babyPath("/invitations"), { method: "POST", body });
    f.email.value = "";
    const res = $("invite-result");
    res.hidden = false;
    res.innerHTML = inviteResultHtml(inv, 0);
    wireCopyButtons(res, [inv]);
    $("invite-cancel").textContent = t("common.close"); // it was sent: nothing to cancel
    store.set(`inviteCardDismissed:${state.baby.id}`, "1");
    await renderFamily(); // the Family sheet (behind, or for later) and the seats left
  } catch (e) { $("invite-send-error").textContent = inviteRefusalText(e); }
  finally { busy(btn, false); }
}
/** What happened to one invitation's email, with a button that copies its link. email_sent is
 * what really happened (#172): when the email didn't go, for any reason, the inviter is asked
 * to send the link themselves. `i`: the invitation's place in the list wireCopyButtons gets. */
function inviteResultHtml(inv, i) {
  return `<div class="invite-line">${t(inv.email_sent ? "family.sentTo" : "family.emailNotSent", { email: isolate(escapeHtml(inv.email)) })}`
    + `<div class="copy"><button class="act" type="button" data-copy="${i}">${t("family.copyLink")}</button></div></div>`;
}
/** Makes each copy button from inviteResultHtml copy its invitation's link. */
function wireCopyButtons(box, invs) {
  box.querySelectorAll("button[data-copy]").forEach((b) => b.addEventListener("click", () => copyInviteLink(invs[Number(b.dataset.copy)].link)));
}
async function copyInviteLink(link) {
  try { await navigator.clipboard.writeText(link); toast(t("family.linkCopied")); }
  catch { prompt(t("family.copyPrompt"), link); }
}
async function onRevoke(id) {
  try { await api(babyPath(`/invitations/${id}`), { method: "DELETE" }); await renderFamily(); }
  catch (e) { $("family-error").textContent = e.message; }
}
async function onMemberAction(act, id, me) {
  const x = state.members?.members.find((y) => y.id === id);
  if (act === "until") return openUntil(x);
  const btn = $("member-list").querySelector(`button[data-act="${act}"][data-id="${id}"]`);
  if (btn.dataset.confirm !== "1") { btn.dataset.confirm = "1"; btn.textContent = t("common.tapToConfirm"); return; }
  try {
    await api(babyPath(`/members/${id}`), { method: "DELETE" });
    if (act === "leave") {
      $("family-dialog").close();
      toast(t("family.left", { baby: isolate(state.baby.name) }));
      forgetBabyOnPhone(state.baby.id);
      store.del(detailsLaterKey(state.baby.id));
      store.del("babyId");
      return route();
    }
    toast(t("family.consultantRemoved"));
    await renderFamily();
  } catch (e) { $("family-error").textContent = e.message; }
}

// ---------------- consultant end date ----------------
let untilTarget = null;
function openUntil(member) {
  untilTarget = member;
  const f = $("until-form");
  $("until-error").textContent = "";
  const self = member.self || member.is_me;
  $("until-text").textContent = self
    ? t("until.selfText")
    : t("until.otherText", { name: isolate(member.display_name), baby: isolate(state.baby.name) });
  f.access_until.min = toDateInput(new Date(Date.now() + 864e5));
  const current = member.access_until && new Date(member.access_until) > new Date() ? new Date(member.access_until) : new Date(Date.now() + 28 * 864e5);
  f.access_until.value = toDateInput(current);
  $("until-end-now").hidden = !(isParent() && member.has_access && !self);
  $("until-dialog").showModal();
}
async function saveUntil(body) {
  // A consultant extending their own (possibly ended) access uses their membership id from /me.
  const memberId = untilTarget.id || state.me.babies.find((b) => b.id === state.baby.id)?.member_id;
  await api(babyPath(`/members/${memberId}`), { method: "PATCH", body });
}
async function onSaveUntil(ev) {
  ev.preventDefault();
  try {
    await saveUntil({ access_until: endOfDayIso(ev.target.access_until.value) });
    $("until-dialog").close();
    toast(t("until.updated"));
    state.me = await api("/api/me");
    state.baby = state.me.babies.find((b) => b.id === state.baby.id) || state.baby;
    setBabySex(state.baby.sex);
    if (isConsultantAccount() && !$("view-clients").hidden) { $("family-dialog").close(); openClients(); }
    else await renderFamily();
  } catch (e) { $("until-error").textContent = e.message; }
}
async function onEndNow() {
  const btn = $("until-end-now");
  if (btn.dataset.confirm !== "1") { btn.dataset.confirm = "1"; btn.textContent = t("common.tapToConfirm"); return; }
  btn.dataset.confirm = ""; btn.textContent = t("until.endNow");
  try {
    await saveUntil({ end_now: true });
    $("until-dialog").close(); toast(t("until.ended")); await renderFamily();
  } catch (e) { $("until-error").textContent = e.message; }
}

// ---------------- More (#310) ----------------
// The fifth tab: Family and consultant, Notes, Weekly summary, the downloads, the babies (to
// switch) with Add a baby, and Account. A consultant (with access, or they wouldn't be here)
// gets "My families" in place of the babies and Add a baby; the downloads are read access,
// so they keep them.
function openMore() {
  show("more");
  const consultant = isConsultantAccount();
  $("more-babies").hidden = consultant;
  $("more-families").hidden = !consultant;
  fillBabyList();
  drawNotesCount();
  refreshUnread(); // the Notes number
}

// ---------------- account ----------------
function openAccount() {
  $("password-form").reset(); $("account-error").textContent = "";
  $("account-email").textContent = state.me ? `${isolate(state.me.email)} · ${t(state.me.account_type === "consultant" ? "role.consultant" : "role.parent")}` : "";
  $("name-form").display_name.value = state.me?.display_name || "";
  $("lang-select").value = lang();
  const hour = (h) => `${String(h).padStart(2, "0")}:00`;
  const night = $("night-mode-select");
  night.options[0].textContent = t("nightMode.auto", { start: hour(NIGHT_START_H), end: hour(NIGHT_END_H) });
  night.value = normalMode(store.get("nightMode"));
  $("account-dialog").showModal();
}
async function onSaveName(ev) {
  ev.preventDefault();
  try { state.me = await api("/api/me", { method: "PATCH", body: { display_name: ev.target.display_name.value.trim() } }); toast(t("account.nameSaved")); }
  catch (e) { $("account-error").textContent = e.message; }
}
async function onChangePassword(ev) {
  ev.preventDefault();
  const f = ev.target;
  if (f.password.value !== f.password2.value) { $("account-error").textContent = t("auth.err.passwordsDontMatch"); return; }
  const { error } = await state.sb.auth.updateUser({ password: f.password.value });
  if (error) { $("account-error").textContent = authErrorText(error); return; }
  f.reset(); $("account-dialog").close(); toast(t("account.passwordChanged"));
}

// ---------------- downloads: the export (Excel, CSV) and the upload template ----------------
/** The file name in a Content-Disposition `header`, or `fallbackName` (#61). A Hebrew (or any
 *  non-ASCII) name comes in `filename*=UTF-8''<percent-encoded>` (RFC 6266 / 5987), next to an
 *  ASCII `filename="…"` for old clients: the first wins, decoded; a broken one is skipped.
 *  Slashes are replaced, so a name never points into a folder. */
function downloadName(header, fallbackName) {
  const h = header || "";
  const star = /filename\*\s*=\s*UTF-8''([^;\s]+)/i.exec(h)?.[1];
  let name = "";
  if (star) { try { name = decodeURIComponent(star); } catch { name = ""; } }
  if (!name) name = /filename\s*=\s*"([^"]+)"/i.exec(h)?.[1] || "";
  return name.replace(/[\/\\]/g, "_") || fallbackName;
}
/** Download a file from the baby's API (`path` under /api/babies/<id>) and save it on the
 *  phone under the server's file name (or `fallbackName`), then say `doneText`. */
async function downloadFile(btn, path, fallbackName, doneText) {
  busy(btn, true);
  try {
    // apiFetch() words "no connection" and server errors like every other screen (issue #48).
    const res = await apiFetch(babyPath(path));
    const blob = await res.blob();
    const name = downloadName(res.headers.get("Content-Disposition"), fallbackName);
    const url = URL.createObjectURL(blob);
    const a = Object.assign(document.createElement("a"), { href: url, download: name });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    toast(doneText);
  } catch (e) { toast(e.status === 404 ? t("log.notAvailable") : e.message); }
  finally { busy(btn, false); }
}
/** Download the log as Excel, from More's row or the log's menu (#313): ``ev`` is the tap,
 *  so the button tapped shows it is busy. */
function onExport(ev) {
  return downloadFile(ev?.currentTarget ?? $("export-btn"), "/sleep/export.xlsx", "sleep-log.xlsx", t("log.excelDownloaded"));
}
function onExportCsv(ev) {
  return downloadFile(ev?.currentTarget ?? $("export-csv-btn"), "/sleep/export.csv", "sleep-log.csv", t("log.csvDownloaded"));
}
function onTemplate(ext) {
  return downloadFile($(`template-${ext}`), `/sleep/import-template.${ext}`, `sleep-log-template.${ext}`, t("import.templateDownloaded"));
}

// ---------------- language ----------------
applyStatic();
$("lang-toggle").addEventListener("click", () => setLang(lang() === "he" ? "en" : "he"));
$("lang-select").addEventListener("change", (ev) => setLang(ev.target.value));
$("night-mode-select").addEventListener("change", (ev) => { store.set("nightMode", normalMode(ev.target.value)); applyTheme(); });

// ---------------- "install the app" hint ----------------
let installPrompt = null;
const isInstalled = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
function showInstallHint() {
  const bar = $("install-bar");
  const hide = () => { bar.hidden = true; document.body.classList.remove("has-install-bar"); };
  if (isInstalled() || store.get("installHintDismissed")) return hide();
  const ua = navigator.userAgent;
  let text = null;
  if (installPrompt) text = t("install.prompt");
  else if (/Android/i.test(ua) && /SamsungBrowser/i.test(ua)) text = t("install.samsung");
  else if (/Android/i.test(ua)) text = t("install.android");
  else if (/iPhone|iPad|iPod/i.test(ua)) text = t("install.ios");
  if (!text) return hide(); // desktop browsers without an install option
  $("install-text").innerHTML = text;
  $("install-btn").hidden = !installPrompt;
  bar.hidden = false;
  document.body.classList.add("has-install-bar");
}
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault(); // show our own hint instead of Chrome's mini-bar
  installPrompt = e;
  showInstallHint();
});
window.addEventListener("appinstalled", () => { installPrompt = null; store.set("installHintDismissed", "installed"); showInstallHint(); toast(t("install.done")); });
$("install-btn").addEventListener("click", async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  const { outcome } = await installPrompt.userChoice;
  installPrompt = null;
  if (outcome === "accepted") store.set("installHintDismissed", "installed");
  showInstallHint();
});
$("install-close").addEventListener("click", () => { store.set("installHintDismissed", "1"); showInstallHint(); });
showInstallHint();

/** Which Log out the "Log out?" question is for, so "Log out anyway" does the same one:
 *  Account's (``keepInvite`` false), or the invitation refusal screen's "Log out and switch
 *  account" (true, #522). */
const logOutChoice = { keepInvite: false };
/** The Log out button (Account). With taps of this person still waiting on the phone (for any
 *  of their babies), asks first: Log out would delete them (#261). Otherwise logs out at once.
 *  ``keepInvite``: keep the opened invitation (onSwitchAccount); Account's button never does. */
function onLogOutButton({ keepInvite = false } = {}) {
  $("account-dialog").close();
  logOutChoice.keepInvite = keepInvite === true;
  const n = queuedTaps().length;
  if (!n) return logOut({ keepInvite: logOutChoice.keepInvite });
  $("logout-waiting").textContent = tn("logout.waiting", n, { n });
  $("logout-dialog").showModal();
}
/** "Log out anyway" in that question. Signed out meanwhile (an expired session): that was a
 *  forced sign-out, which keeps the taps, so nothing more to do. */
function onLogOutAnyway() {
  $("logout-dialog").close();
  if (state.me) logOut({ keepInvite: logOutChoice.keepInvite });
}
/** "Log out and switch account" on the invitation refusal screen (#522): the screen says to
 *  log in with the invited email, so this is a deliberate Log out (same question with taps
 *  waiting, the same items deleted) that keeps the opened invitation. The log-in screen then
 *  offers it with the invited email filled in, and signing in with that email shows Join.
 *  Safe on a shared phone: only the invited email can join (#478), so the next person can at
 *  most see this refusal again, with what the link itself shows. */
function onSwitchAccount() {
  return onLogOutButton({ keepInvite: true });
}
/** Delete ``userId``'s waiting taps and their not-saved list from this phone (Log out, #261):
 *  the phone keeps nothing of a person who logged out on purpose. Everyone else's stay. */
function forgetPhoneTaps(userId) {
  tapQueue.forgetUser(userId);
  droppedTaps.forgetUser(userId);
  sync.forgets += 1; // a sync running now adds none of its refused taps back (syncTaps)
}
/** Delete what the phone keeps of ``me`` (the signed-in person, /api/me) on a deliberate Log
 *  out, so the next person on a shared phone finds nothing of theirs (#261, #363): their
 *  waiting taps and not-saved list, the invitation they opened and didn't accept (else the next
 *  person to sign in would be offered it), the last baby chosen, and for each of their babies
 *  the last sleep tags and the hidden invite card. These keys don't name a person, so a baby's
 *  keys go only for the babies ``me`` belongs to: another family's stay. The phone's settings
 *  (language, night mode, trends days, dashboard centre, install hint) are nobody's and stay.
 *  ``keepInvite``: keep the opened invitation (the refusal screen's switch account, #522). */
function forgetPerson(me, { keepInvite = false } = {}) {
  forgetPhoneTaps(me.id);
  // Kept only by "Log out and switch account" (#522), so the invited person can sign in and join.
  if (!keepInvite) store.del("pendingInvite");
  store.del("babyId");
  for (const baby of me.babies ?? []) forgetBabyOnPhone(baby.id);
  // This tab's "Email not updated" note holds the person's new email address (noticeEmailClash).
  try { sessionStorage.removeItem("emailClashSeen"); } catch { /* private mode: nothing kept */ }
}
/** Delete what the phone keeps for one baby: its last sleep tags ("Same as last time") and the
 *  hidden invite card. Not a "Not now" to "Tell us about {baby}": it lasts until 07:00, also
 *  after a new sign-in (#455); only leaving the baby deletes it. On Log out for each
 *  of the person's babies, and on leaving a baby: once left, the baby isn't in /api/me any
 *  more, so a later Log out wouldn't find these (#363). */
function forgetBabyOnPhone(babyId) {
  store.del(`sleepTags:${babyId}`);
  store.del(`inviteCardDismissed:${babyId}`);
}
/** The Log out button, once confirmed: deletes this person's items from the phone (waiting
 *  taps #261, the rest #363), then ends the session on Supabase and on this phone. Only a
 *  deliberate Log out comes here: a forced sign-out (SIGNED_OUT in onAuthChange) keeps them,
 *  so the taps sync after signing in again. ``keepInvite``: keep the opened invitation (#522). */
async function logOut({ keepInvite = false } = {}) {
  // Tells the SIGNED_OUT handler this sign-out was asked for, so no "Please log in again".
  state.loggingOut = true;
  // Before signing out: the SIGNED_OUT handler forgets who was signed in, and the log-in
  // screen it shows looks for an opened invitation.
  if (state.me?.id) forgetPerson(state.me, { keepInvite });
  try {
    const { error } = await state.sb.auth.signOut();
    // Offline with an expired access token, signOut() first tries to refresh it, fails, and
    // returns that error without removing anything (signOut({ scope: "local" }) too: it loads
    // the session the same way). Log out must still work (a shared phone), so remove the session
    // saved on this phone with supabase-js's own clean-up, which also sends SIGNED_OUT. It isn't
    // public API: tests/js/session_refresh.test.cjs runs the vendored supabase-js, so an upgrade
    // that drops it fails there. The refresh token then expires unused on Supabase (#28).
    if (error) await state.sb.auth._removeSession();
  } finally { state.loggingOut = false; }
}

// ---------------- back to the app (issue #28) ----------------
/** The app came back to the front (opened from the home screen, switched back to). The access
 * token has often expired by then (it lasts an hour; timers don't run in the background), so
 * refresh the session first, then reload what's on screen. A refresh that fails for a temporary
 * reason keeps the session: the screen's own request then shows its usual error. */
async function onResume() {
  if (document.visibilityState !== "visible") return;
  // Also before the sign-in settings have loaded (no state.sb yet): retryOffline() doesn't need them.
  if (!$("view-offline").hidden) return retryOffline();
  if (!state.sb) return;
  forgetFailedRefresh(); // a refresh that failed while away may well work now (#114)
  try { if (!(await token())) return; } // signed out: the SIGNED_OUT handler shows log-in
  catch { /* temporary: keep going, the request below reports it */ }
  if (!state.baby) return;
  if (detailsSheet?.ask) answeredMeanwhile(detailsSheet); // answered on another phone? (#486)
  if (!$("view-main").hidden) { await refreshStatus(); refreshUnread(); checkPrompt(); }
  else if (!$("view-log").hidden && !$("sleep-dialog").open) openLog({ keepRange: true });
}

/** The phone is back online: a refresh that failed meanwhile may work now, so the next one is
 * really sent (#114); on the "can't reach the server" screen, try again at once. */
function onOnline() {
  forgetFailedRefresh();
  if (!$("view-offline").hidden) return retryOffline();
}

// ---------------- wiring ----------------
$("tab-login").addEventListener("click", () => setAuthTab("login"));
$("tab-signup").addEventListener("click", () => setAuthTab("signup"));
$("forgot-btn").addEventListener("click", () => { $("forgot-form").email.value = $("login-form").email.value; setAuthTab("forgot"); });
$("forgot-back").addEventListener("click", () => setAuthTab("login"));
$("login-form").addEventListener("submit", onLogin);
$("signup-form").addEventListener("submit", onSignup);
$("forgot-form").addEventListener("submit", onForgot);
$("reset-form").addEventListener("submit", onReset);
$("check-email-back").addEventListener("click", () => { showAuth(); setAuthTab("login"); });
$("invite-accept").addEventListener("click", onAcceptInvite);
$("offline-retry").addEventListener("click", retryOffline);
$("loading-retry").addEventListener("click", () => location.reload());
window.addEventListener("online", onOnline);
window.addEventListener("online", syncTaps); // waiting taps go as soon as the phone is back (#26)
$("dropped-dismiss").addEventListener("click", dismissDroppedTaps); // the not-saved notice (#231)
$("invite-decline").addEventListener("click", onDeclineInvite);
$("invite-switch").addEventListener("click", onSwitchAccount);
$("add-baby-form").addEventListener("submit", onAddBaby);
$("more-details").addEventListener("click", openDetails);
$("details-form").addEventListener("submit", onSaveDetails);
$("details-dialog").addEventListener("close", onDetailsClosed);
$("details-cancel").addEventListener("click", () => $("details-dialog").close());
$("add-family-btn").addEventListener("click", openAddFamily);
$("add-family-back").addEventListener("click", openClients);
$("add-family-form").addEventListener("submit", onAddFamily);
$("big-btn").addEventListener("click", onBigButton);
$("earlier-btn").addEventListener("click", () => openWhen());
// "Fix start time" while asleep (#311): the start-time sheet of the running sleep (#17).
$("fix-start-btn").addEventListener("click", () => openWhen(state.status?.current));
$("when-form").addEventListener("submit", onWhenSubmit);
$("when-cancel").addEventListener("click", () => $("when-dialog").close());
$("when-close").addEventListener("click", () => $("when-dialog").close());
$("overdue-now").addEventListener("click", () => answerOverdue("now"));
$("overdue-limit").addEventListener("click", () => answerOverdue("limit"));
$("overdue-cancel").addEventListener("click", () => answerOverdue(null));
$("overdue-dialog").addEventListener("close", () => answerOverdue(null));
$("prompt-add").addEventListener("click", onPromptAdd);
$("prompt-no").addEventListener("click", onPromptNo);
$("prompt-later").addEventListener("click", () => $("prompt-dialog").close());
$("email-clash-ok").addEventListener("click", () => $("email-clash-dialog").close());
$("manual-btn").addEventListener("click", () => openManual());
$("log-btn").addEventListener("click", () => openLog());
$("log-prev-week").addEventListener("click", () => stepWeek(-1));
$("log-next-week").addEventListener("click", () => stepWeek(1));
$("log-week").addEventListener("click", onLogDayClick);
$("chat-btn").addEventListener("click", openChat);
$("chat-form").addEventListener("submit", onChatSend);
$("chat-list").addEventListener("click", onChatListClick);
$("chat-form").message.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("chat-form").requestSubmit(); } });
$("tab-today").addEventListener("click", openMain); // the tabs (#309)
$("tab-more").addEventListener("click", openMore); // the More screen (#310)
$("baby-list").addEventListener("click", onBabyListClick);
$("pick-baby-list").addEventListener("click", onPickBabyClick);
$("more-add-baby").addEventListener("click", openAddBaby);
$("add-baby-back").addEventListener("click", openMore);
$("more-account").addEventListener("click", openAccount);
$("more-families").addEventListener("click", route);
$("more-notes").addEventListener("click", openNotes);
$("today-notes").addEventListener("click", openNotes);
document.querySelectorAll(".families-open").forEach((b) => b.addEventListener("click", route));
$("invite-card-btn").addEventListener("click", openInviteFromCard);
$("invite-card-close").addEventListener("click", () => { store.set(`inviteCardDismissed:${state.baby.id}`, "1"); $("invite-card").hidden = true; });
$("manual-form").addEventListener("submit", onSaveManual);
$("tags-same").addEventListener("click", onSameTags);
$("tags-close").addEventListener("click", () => offerSleepTags(null));
$("manual-cancel").addEventListener("click", () => $("manual-dialog").close());
$("manual-delete").addEventListener("click", onDeleteManual);
$("manual-several").addEventListener("click", () => { $("manual-dialog").close(); openBulk(); });
$("bulk-back").addEventListener("click", closeBulk);
$("bulk-cancel").addEventListener("click", closeBulk);
$("bulk-rows").addEventListener("input", onBulkInput);
$("bulk-rows").addEventListener("click", onBulkRowsClick);
$("bulk-add").addEventListener("click", onBulkAddRow);
$("bulk-save").addEventListener("click", onSaveBulk);
$("bulk-more").addEventListener("click", openBulk);
$("bulk-done").addEventListener("click", () => openLog());
$("import-pick").addEventListener("click", () => $("import-file").click());
$("import-file").addEventListener("change", onImportFile);
$("template-csv").addEventListener("click", () => onTemplate("csv"));
$("template-xlsx").addEventListener("click", () => onTemplate("xlsx"));
$("import-back").addEventListener("click", openBulk);
$("import-other").addEventListener("click", () => $("import-file").click());
$("import-save").addEventListener("click", onImportSave);
$("import-done").addEventListener("click", () => openLog());
$("sleep-close").addEventListener("click", () => { $("sleep-dialog").close(); openLog({ keepRange: true }); });
$("sleep-edit").addEventListener("click", () => { $("sleep-dialog").close(); openManual(state.openSleep); });
$("sleep-edit-start").addEventListener("click", () => { $("sleep-dialog").close(); openWhen(state.openSleep); });
$("sleep-reopen").addEventListener("click", onReopenSleep);
$("delete-confirm").addEventListener("click", onConfirmDelete);
$("delete-cancel").addEventListener("click", closeDeleteConfirm);
$("sleep-comment-form").addEventListener("submit", (ev) => { ev.preventDefault(); postComment(ev.target, $("sleep-comments"), { sleep_session_id: state.openSleep.id }, $("sleep-error")); });
$("notes-btn").addEventListener("click", openNotes);
$("notes-close").addEventListener("click", () => $("notes-dialog").close());
for (const id of UNREAD_BADGES) $(id).addEventListener("click", onUnreadClick); // #20
$("notes-form").addEventListener("submit", (ev) => { ev.preventDefault(); postComment(ev.target, $("notes-thread"), { general: true }, $("notes-error")); });
$("family-btn").addEventListener("click", () => openFamily());
$("trends-btn").addEventListener("click", openTrends);
$("trends-retry").addEventListener("click", loadTrends);
$("trends-days").addEventListener("click", (ev) => {
  const days = Number(ev.target.closest("button")?.dataset.days);
  if (!TRENDS_PERIODS.includes(days) || days === trends.days) return;
  trends.days = days;
  store.set("trendsDays", String(days));
  loadTrends();
});
// The one median / mean switch on Trends (#315): the charts and the "Last night" card above them.
$("trends-center").addEventListener("click", (ev) => {
  const center = ev.target.closest("button")?.dataset.center;
  if (!center) return;
  store.set("dashCenter", center);
  if (trends.data) drawTrends();
  redrawCard();
});
$("weekly-btn").addEventListener("click", openWeekly);
$("weekly-back").addEventListener("click", onWeeklyBack); // to the Log or More (#313)
$("weekly-retry").addEventListener("click", loadWeekly);
$("weekly-print").addEventListener("click", () => window.print());
$("weekly-share").addEventListener("click", () => {
  // A closed share sheet rejects the promise; that is not an error worth showing.
  if (weekly.share) navigator.share(weekly.share).catch(() => {});
});
$("export-btn").addEventListener("click", onExport);
$("export-csv-btn").addEventListener("click", onExportCsv);
// The log's top (#313): "+", the "more" menu, Weekly summary (Notes is notes-btn).
$("log-add").addEventListener("click", () => openManual());
$("log-more").addEventListener("click", () => setLogMenu($("log-menu").hidden));
$("log-menu").addEventListener("click", onLogMenuClick);
$("log-excel").addEventListener("click", onExport);
$("log-csv").addEventListener("click", onExportCsv);
$("log-weekly").addEventListener("click", () => openWeekly("log"));
document.addEventListener("click", onLogMenuOutside);
document.addEventListener("keydown", onLogMenuOutside);
$("family-close").addEventListener("click", () => { $("family-dialog").close(); if (!$("view-main").hidden) refreshInviteCard(); });
$("invite-form").addEventListener("submit", onInvite);
$("invite-role").addEventListener("change", syncInviteRole);
$("invite-open").addEventListener("click", () => openInvite());
$("invite-close").addEventListener("click", () => $("invite-dialog").close());
$("invite-cancel").addEventListener("click", () => $("invite-dialog").close());
// Opened from the invite card, a sent invitation dismissed it (onInvite): update Today.
$("invite-dialog").addEventListener("close", () => { if (!$("view-main").hidden && !$("family-dialog").open) refreshInviteCard(); });
$("until-form").addEventListener("submit", onSaveUntil);
$("until-cancel").addEventListener("click", () => $("until-dialog").close());
$("until-end-now").addEventListener("click", onEndNow);
document.querySelectorAll(".account-open").forEach((b) => b.addEventListener("click", openAccount));
// A toast showing in a sheet that closes moves out with it, rather than closing with it (#151).
document.querySelectorAll("dialog").forEach((d) => d.addEventListener("close", onSheetClose));
$("account-close").addEventListener("click", () => $("account-dialog").close());
$("name-form").addEventListener("submit", onSaveName);
$("password-form").addEventListener("submit", onChangePassword);
// Through a wrapper: the click event isn't an options object for onLogOutButton.
$("logout-btn").addEventListener("click", () => onLogOutButton());
// The question before Log out deletes waiting taps (#261): Cancel, ✕ and Esc change nothing.
$("logout-anyway").addEventListener("click", onLogOutAnyway);
$("logout-cancel").addEventListener("click", () => $("logout-dialog").close());
$("logout-close").addEventListener("click", () => $("logout-dialog").close());
// Enter sends a comment; Shift+Enter makes a new line.
for (const form of [$("sleep-comment-form"), $("notes-form")]) {
  form.body.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
}
document.addEventListener("visibilitychange", onResume);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") syncTaps(); }); // #26
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") hideUndo(); });

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
boot();
