// Fixed values of the phone app that Yotam may want to change, in one place (#152).
//
// The server's own values are in src/baby_sleep/tuning.py; the phone app can't import Python,
// so its values live here. Each is a plain constant with a comment saying what it does, its
// unit and what is safe to change. To change one, edit it in a normal PR (the tests and review
// run as usual) and raise CACHE in sw.js, as for any change under static/: installed phones
// then fetch the new file. app.js imports these values; nothing else defines them.
//
// Not here, on purpose:
//   - copies of a server rule, to be changed only together with the server's value (most
//     have a test that checks the two agree):
//       BULK_MAX_ROWS, BULK_LONG_MIN, LOG_PAGE_LIMIT (app.js), NIGHT_START_H / NIGHT_END_H
//       (nightmode.js), DAY_START_HOUR (todaybars.js, the 07:00 sleep-day cut);
//   - plain maths: HOUR_MS, DAY_MS (todaybars.js);
//   - SHELL_WAIT_MS, how long opening the app waits for the server before using the saved copy:
//     it is in sw.js, as the service worker loads as one plain script and reading another file
//     would change how it starts.

// ---------- toasts ----------

// How long a toast with an Undo button stays (#76: "about 8 seconds"); a plain toast is shorter
// (3.2 s, in toast() in app.js). Unit: milliseconds. Safe range: about 5000 to 15000. Shorter
// gives too little time to tap Undo; longer leaves it covering the screen.
export const UNDO_MS = 8000;
// How long "Add a family"'s "Family added, but: …" toast stays when it lists two or more
// refused invitations (#548): two addresses with their reasons take longer to read than 3.2 s.
// One refusal keeps the plain toast's time. Unit: milliseconds. Safe range: about 5000 to 15000.
// Shorter cuts the second reason off; longer leaves it covering the screen.
export const REFUSALS_TOAST_MS = 8000;

// ---------- the loading screen while the server wakes up (#137) ----------

// After this long on the loading screen, a line says the server is waking up (the Render free
// plan's idle server takes up to about a minute). Unit: milliseconds. Safe range: 1000 to 5000
// (a test checks): shorter flashes the line on a normal start, longer leaves only the logo.
export const LOADING_SLOW_MS = 2500;
// After this long the line says it's taking longer than usual and "Try again" shows (it reloads
// the app). Unit: milliseconds. Safe range: 45000 to 90000 (a test checks): a waking server
// takes up to about a minute, so a shorter wait offers a reload that only starts it over.
export const LOADING_STUCK_MS = 60000;

// ---------- sign-in ----------

// How long opening the app waits for the sign-in token before showing "can't reach the server"
// (#114). A token refresh normally takes well under a second; supabase-js keeps retrying behind
// the offline screen. Unit: milliseconds. Safe range: about 5000 to 20000. Shorter shows the
// offline screen on a slow network; longer leaves the loading screen up longer when it's down.
export const SIGN_IN_WAIT_MS = 10000;

// ---------- the big SLEEP / WAKE UP button ----------

// After a failed status, one automatic retry this long after (#96); then "Try again" waits for
// a tap, so a phone that's offline isn't hammered. Unit: milliseconds. Safe range: about 2000
// to 15000.
export const STATUS_RETRY_MS = 5000;

// A WAKE UP that ended a sleep under this many minutes old offers Undo (a mistaken double tap,
// #76). Unit: minutes. Must stay equal to MISTAP_MAX in services/sleep.py, which refuses
// anything longer (a test checks the two agree): change both together.
export const MISTAP_MINUTES = 1;

// A tap that fails is tried once more after this wait, with the same time (#122). Unit:
// milliseconds. Safe range: about 1000 to 10000. The browser tests of the offline queue wait
// about TAP_RETRY_MS + TAP_CHECK_WAIT_MS for a tap to be kept, so a longer wait slows them.
export const TAP_RETRY_MS = 3000;
// Give up waiting for a tap's answer after this long and count it as failed (then retry once).
// Unit: milliseconds. Safe range: about 10000 to 30000. Shorter gives up on a slow but working
// server; longer keeps the parent waiting on a dead connection.
export const TAP_TIMEOUT_MS = 15000;
// After the retry also failed, look once more whether the tap was saved after all (a slow server
// finishing the first request late, QA on #122): this long after... Unit: milliseconds.
// Safe range: about 1000 to 5000.
export const TAP_CHECK_WAIT_MS = 2000;
// ...with this time limit of its own. Unit: milliseconds. Safe range: about 5000 to 15000.
export const TAP_CHECK_TIMEOUT_MS = 8000;
// After "Couldn't confirm", reload the status once more this long after, so a request still on
// its way shows up without a tap (QA on #122). Unit: milliseconds. Safe range: about 5000 to
// 20000.
export const TAP_RECHECK_MS = 8000;
// No retry for a tap older than this: the phone was locked during the wait, which pauses
// timers, and the tap goes to the offline queue instead. Unit: milliseconds. Safe range: about
// 30000 to 120000.
export const TAP_MAX_AGE_MS = 60_000;

// ---------- the offline queue: taps kept on the phone (#26) ----------

// After a sync that left taps waiting, try again this long after, doubling each time... Unit:
// milliseconds. Safe range: about 2000 to 15000.
export const SYNC_RETRY_MS = 5000;
// ...up to this. Unit: milliseconds. Safe range: about 30000 to 300000. Longer saves battery
// on a phone offline for long; the app also syncs when it comes back online or to the front.
export const SYNC_RETRY_MAX_MS = 60_000;

// ---------- the "Last night" card (#32) ----------

// The card's window, in sleep days: its averages and "n of 7 days complete". Unit: sleep days.
// Must be one of the dashboard windows the server accepts (7, 14 or 30: StatsDays in
// schemas.py); any other number makes the card's request fail.
export const DASH_DAYS = 7;
// Below this many complete days in the window, show "n of 7 days complete" instead of an
// average that would mostly reflect one or two days (shared dashboard rule, docs/APP_LOGIC.md).
// Unit: days. Safe range: 1 to DASH_DAYS.
export const DASH_MIN_COMPLETE = 3;

// ---------- sleep tags: where / how the baby fell asleep (#21) ----------

// Give up on a chip's save after this long (as if no answer came): the saves of one card run
// one after another, so a request that hangs must not hold back every later tap. Unit:
// milliseconds. Safe range: about 5000 to 20000.
export const TAGS_SAVE_TIMEOUT_MS = 10000;

// ---------- unread comments (#20) ----------

// Threads listed in the "n new comments" badge; the rest are counted in "and n more". Unit:
// threads. Safe range: about 1 to 5; more makes the badge long on a small screen.
export const UNREAD_SHOWN = 3;

// ---------- the chat screen (what the parent sees; the chatbot's own logic is not here) ----------

// Wait before resending or checking a failed question: long enough for a short network blip or
// a restarting server to come back, short enough that the parent is still waiting. Unit:
// milliseconds. Safe range: about 500 to 5000.
export const CHAT_RETRY_DELAY_MS = 1500;
// 409: the server is still answering an earlier send of this question (#71). Check again this
// often... Unit: milliseconds. Safe range: about 2000 to 10000 (a test pins 3000; change it too).
export const CHAT_ANSWERING_POLL_MS = 3000;
// ...for this long, then let the parent tap "Try again". Unit: milliseconds. Must stay below
// STALE_AFTER in services/chat_requests.py (3 minutes; a test checks it, and pins 120000).
export const CHAT_ANSWERING_MAX_WAIT_MS = 120000;
