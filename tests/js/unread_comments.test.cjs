// Unread comments (#20), run in node with the real functions from app.js and a fake page and
// server. It checks:
//   - unreadHtml(): nothing when nothing is new; "1 new comment" / "3 new comments" (tn);
//     each thread with its authors (the consultant marked as such), "on the sleep at …" or
//     "in Notes", the thread's count when more than one; names are escaped; at most
//     UNREAD_SHOWN threads, the rest counted in "and n more"; each typed name is wrapped by
//     isolate() (#44, #254), so a Latin name keeps its order inside the Hebrew line;
//   - refreshUnread(): fills both badges (main screen and log header) and shows them, hides
//     them when nothing is new, keeps them as they were when the request fails, and drops a
//     late answer for the baby shown before a switch;
//   - loadThread(): opening a thread with comments marks it read (POST /comments/seen, {} for
//     the general notes) and then refreshes the badges; an empty thread or a failed load
//     marks nothing; it asks for THREAD_SHOWN + 1 of the newest comments, shows THREAD_SHOWN
//     and says "older comments aren't shown" only when the thread was cut (#232); an answer
//     that comes back after its sheet was closed, or after another sleep or baby was opened
//     in it, is dropped: nothing drawn, nothing marked read (#441);
//   - the Notes number (#310) on Today's top line and on More: the general notes' unread
//     comments only (generalUnread), hidden at 0, cleared by a baby switch (hideUnread), with
//     the number in words in the button's label;
//   - the badge's links: a sleep opens over the log (found in the week on screen, or asked for
//     by its start time, and then the log opens at that sleep's week with its day chosen,
//     #312), the general notes open the Notes sheet, "Mark all as read" posts
//     /comments/seen-all.
// The browser flow (two members, 360 px, EN + HE) is tests/e2e/test_unread_comments.py.
// Run by tests/test_unread_comments_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
// The log's weeks (#312): todaybars.js's functions, without `export`, in the same sandbox.
const BARS_JS = fs.readFileSync(path.join(STATIC, "todaybars.js"), "utf8").replace(/^export /gm, "");

const { EN, topLevel, constLine, t, tn } = require("./helpers.cjs");

const CODE = [
  BARS_JS,
  constLine("UNREAD_SHOWN"),
  constLine("UNREAD_BADGES"),
  constLine("NOTES_COUNTS"),
  constLine("COMMENT_ICON"), // the unread head's line icon (#320)
  constLine("THREAD_SHOWN"), // a long thread's newest comments (#232)
  constLine("threadKey"), // which thread a sheet shows, and whether it still does (#441)
  constLine("threadOpen"),
  ...["escapeHtml", "unreadHtml", "refreshUnread", "hideUnread", "generalUnread", "drawNotesCount", "markThreadSeen", "loadThread",
    "onUnreadClick", "openUnreadThread", "findSleep"].map(topLevel),
  "globalThis.app = { unreadHtml, refreshUnread, hideUnread, generalUnread, loadThread, onUnreadClick, openUnreadThread };",
].join("\n");

/** i18n.js isolate(): FSI ... PDI around typed text (#44). */
const FSI = "\u2068";
const PDI = "\u2069";
function isolate(text) { return text == null || text === "" ? "" : `${FSI}${text}${PDI}`; }

const plain = (x) => JSON.parse(JSON.stringify(x));

/** A small fake page: elements by id with innerHTML / hidden, and a fake server. */
function sandbox({ unread = { count: 0, threads: [] }, thread = [], logRows = null, found = [] } = {}) {
  const els = {};
  // The Notes buttons (#310) hold their number in a .notes-count child, and take an aria-label.
  // Every element sits in an open sheet (a thread box looks up its <dialog>, #441).
  const el = (id) => (els[id] ||= {
    id, innerHTML: "", hidden: true, scrollTop: 0, scrollHeight: 0, attrs: {}, dataset: {}, dialog: { open: true },
    closest(sel) { return sel === "dialog" ? this.dialog : null; }, querySelectorAll: () => [],
    querySelector(sel) { return sel === ".notes-count" ? (this.count ||= { textContent: "", hidden: true }) : null; },
    setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; },
  });
  const calls = [];
  const state = { baby: { id: "baby-1" }, log: logRows ? { babyId: "baby-1", rows: logRows } : null, unread: null };
  let requestSeq = 0;
  const ctx = {
    state,
    $: el,
    t,
    tn,
    isolate, // the real marks, as in i18n.js, so the test sees where they go
    fmtTime: (iso) => `T(${iso.slice(11, 16)})`,
    fmtDay: (iso) => `D(${iso.slice(0, 10)})`,
    fmtStamp: (iso) => iso,
    babyPath: (p) => `/api/babies/${state.baby.id}${p}`,
    toast: (m) => calls.push(["toast", m]),
    api: async (p, opts = {}) => {
      calls.push([opts.method || "GET", p, opts.body ?? null]);
      if (ctx.failNext) { ctx.failNext = false; throw new Error("offline"); }
      if (p.endsWith("/comments/unread")) return typeof unread === "function" ? unread() : unread;
      if (p.includes("/comments?")) return typeof thread === "function" ? thread() : thread;
      if (p.includes("/sleep?")) return found;
      return null;
    },
    // The real startRequest() in app.js: a newer request or a baby switch makes an answer stale.
    startRequest: () => { const mine = ++requestSeq; const baby = state.baby.id; return () => mine !== requestSeq || baby !== state.baby.id; },
    // The log opens on the week asked for, with the sleeps the server found in it.
    openLog: async (opts = {}) => {
      calls.push(["openLog", opts]); el("view-log").hidden = false;
      state.log = { babyId: state.baby.id, rows: found.map((r) => ({ ...r, loaded: true })) };
    },
    tz: () => "UTC",
    Date,
    openSleep: (row) => calls.push(["openSleep", row.id]),
    openNotes: () => calls.push(["openNotes"]),
    failNext: false,
    URLSearchParams,
    console,
  };
  el("view-log").hidden = !logRows; // the log is on screen when it has rows loaded
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, ctx, els, el, calls, state };
}

const SLEEP = "11111111-1111-1111-1111-111111111111";
const consultantThread = {
  sleep_session_id: SLEEP, sleep_start_at: "2026-12-04T14:05:00Z", count: 1,
  authors: [{ name: "Dana", role: "consultant" }], latest_at: "2026-12-04T18:00:00Z",
};
const notesThread = {
  sleep_session_id: null, sleep_start_at: null, count: 2,
  authors: [{ name: "Avi", role: "parent" }, { name: "<b>Former</b>", role: null }], latest_at: "2026-12-04T19:00:00Z",
};

test("nothing new: no badge", () => {
  const { app } = sandbox();
  assert.equal(app.unreadHtml({ count: 0, threads: [] }), "");
  assert.equal(app.unreadHtml(null), "");
});

test("one comment: singular, the author marked as the consultant, on which sleep", () => {
  const { app } = sandbox();
  const html = app.unreadHtml({ count: 1, threads: [consultantThread] });
  assert.match(html, /1 new comment</);
  assert.ok(html.includes(`${FSI}Dana${PDI} (consultant)`), html);
  assert.ok(html.includes(t("unread.onSleep", { time: "T(14:05)", day: "D(2026-12-04)" })), html);
  assert.match(html, new RegExp(`data-sleep="${SLEEP}"`));
  assert.ok(html.includes(t("unread.markAll")));
});

test("several threads: plural, the notes thread with its count, names escaped", () => {
  const { app } = sandbox();
  const html = app.unreadHtml({ count: 3, threads: [notesThread, consultantThread] });
  assert.match(html, /3 new comments/);
  assert.ok(html.includes(t("unread.inNotes")));
  assert.ok(html.includes(`${FSI}Avi${PDI}, ${FSI}&lt;b&gt;Former&lt;/b&gt;${PDI}`), html);
  assert.ok(!html.includes("<b>Former"), "a name is text, never HTML");
  assert.match(html, /class="unread-n">2</);
  assert.match(html, /data-sleep=""/); // the notes thread
});

test("each author's name keeps its own direction inside the line (isolate, #44)", () => {
  const { app } = sandbox();
  const thread = { ...consultantThread, authors: [{ name: "Noa (2nd)", role: "parent" }, { name: "דנה", role: "consultant" }] };
  const html = app.unreadHtml({ count: 1, threads: [thread] });
  assert.ok(html.includes(`${FSI}Noa (2nd)${PDI}, ${FSI}דנה${PDI} (consultant)`), html);
});

test("more threads than shown: the rest counted", () => {
  const { app, ctx } = sandbox();
  const shown = vm.runInContext("UNREAD_SHOWN", ctx);
  const threads = Array.from({ length: shown + 2 }, (_, i) => ({ ...consultantThread, sleep_session_id: `s${i}` }));
  const html = app.unreadHtml({ count: threads.length, threads });
  assert.equal((html.match(/class="unread-item"/g) || []).length, shown);
  assert.ok(html.includes(t("unread.more", { n: 2 })), html);
});

test("refreshUnread fills and shows both badges, hides them when nothing is new", async () => {
  const data = { count: 1, threads: [consultantThread] };
  let answer = data;
  const { app, el } = sandbox({ unread: () => answer });
  await app.refreshUnread();
  for (const id of ["unread-main", "unread-log"]) {
    assert.equal(el(id).hidden, false);
    assert.match(el(id).innerHTML, /1 new comment/);
  }
  answer = { count: 0, threads: [] };
  await app.refreshUnread();
  for (const id of ["unread-main", "unread-log"]) assert.equal(el(id).hidden, true);
});

test("a failed refresh keeps the badge; a late answer for another baby is dropped", async () => {
  const { app, el, ctx, state } = sandbox({ unread: { count: 1, threads: [consultantThread] } });
  await app.refreshUnread();
  ctx.failNext = true;
  await app.refreshUnread();
  assert.equal(el("unread-main").hidden, false);
  // Switch baby while the answer is on its way: the old baby's badge never shows.
  app.hideUnread();
  const late = app.refreshUnread();
  state.baby = { id: "baby-2" };
  await late;
  assert.equal(el("unread-main").hidden, true);
  assert.equal(el("unread-log").hidden, true);
});

test("the Notes number counts the general notes only, hidden at 0 and on a baby switch (#310)", async () => {
  const { app, el } = sandbox({ unread: { count: 3, threads: [notesThread, consultantThread] } });
  assert.equal(app.generalUnread(null), 0);
  assert.equal(app.generalUnread({ count: 1, threads: [consultantThread] }), 0, "a sleep's comment isn't a note");
  assert.equal(app.generalUnread({ count: 3, threads: [notesThread, consultantThread] }), 2);
  await app.refreshUnread();
  for (const id of ["today-notes", "more-notes", "notes-btn"]) {
    assert.equal(el(id).count.hidden, false, id);
    assert.equal(el(id).count.textContent, "2", id);
    assert.equal(el(id).attrs["aria-label"], t("more.notesNew", { n: 2 }), id);
  }
  app.hideUnread(); // another baby was chosen
  for (const id of ["today-notes", "more-notes", "notes-btn"]) {
    assert.equal(el(id).count.hidden, true, id);
    assert.equal(el(id).count.textContent, "", id);
    assert.equal(el(id).attrs["aria-label"], undefined, id);
  }
});

test("only comments on sleeps: the box shows them, the Notes number stays hidden (#310)", async () => {
  const { app, el } = sandbox({ unread: { count: 1, threads: [consultantThread] } });
  await app.refreshUnread();
  assert.equal(el("unread-main").hidden, false);
  assert.equal(el("today-notes").count.hidden, true);
});

test("opening a thread with comments marks it read, then refreshes the badges", async () => {
  const { app, el, calls } = sandbox({ thread: [
    { id: "c0", is_mine: true, author_name: "Avi", author_role: "parent", created_at: "2026-12-04T17:00:00.123456Z", body: "Nap at 13:00" },
    { id: "c1", is_mine: false, author_name: "Dana", author_role: "consultant", created_at: "2026-12-04T18:00:00Z", body: "Fed?" },
  ] });
  await app.loadThread(el("sleep-comments"), { sleep_session_id: SLEEP });
  await new Promise((r) => setImmediate(r));
  // Read up to the newest comment shown, not the server's "now" (a comment arriving meanwhile stays new).
  assert.deepEqual(plain(calls.filter((c) => c[0] === "POST")), [["POST", "/api/babies/baby-1/comments/seen", { sleep_session_id: SLEEP, up_to: "2026-12-04T18:00:00Z" }]]);
  assert.ok(calls.some((c) => c[1] === "/api/babies/baby-1/comments/unread"), "badges refreshed");

  calls.length = 0;
  await app.loadThread(el("notes-thread"), { general: true });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(calls.filter((c) => c[0] === "POST")), [["POST", "/api/babies/baby-1/comments/seen", { up_to: "2026-12-04T18:00:00Z" }]]);
});

test("an empty thread, or one that failed to load, marks nothing", async () => {
  const { app, el, calls, ctx } = sandbox({ thread: [] });
  await app.loadThread(el("sleep-comments"), { sleep_session_id: SLEEP });
  ctx.failNext = true;
  await app.loadThread(el("sleep-comments"), { sleep_session_id: SLEEP });
  await new Promise((r) => setImmediate(r));
  assert.equal(calls.filter((c) => c[0] === "POST").length, 0);
});

test("a late answer for a sheet closed or opened on another thread is dropped (#441)", async () => {
  const comment = [{ id: "c1", is_mine: false, author_name: "Dana", author_role: "consultant", created_at: "2026-12-04T18:00:00Z", body: "Fed?" }];
  const cases = {
    "sheet closed": (el) => { el("sleep-comments").dialog.open = false; },
    "another baby": (el, state) => { state.baby = { id: "baby-2" }; },
    "another sleep": (el) => { el("sleep-comments").dataset.thread = "baby-1:other-sleep"; },
  };
  for (const [name, meanwhile] of Object.entries(cases)) {
    const { app, el, calls, state } = sandbox({ thread: () => { meanwhile(el, state); return comment; } });
    const box = el("sleep-comments");
    box.innerHTML = "what the sheet shows now";
    await app.loadThread(box, { sleep_session_id: SLEEP });
    await new Promise((r) => setImmediate(r));
    assert.ok(!box.innerHTML.includes("Fed?"), `${name}: not drawn`);
    assert.equal(calls.filter((c) => c[0] === "POST").length, 0, `${name}: nothing marked read`);
  }
});

/** ``n`` comments "n0" … "n{n-1}", oldest first, one minute apart (the server's order). */
const notes = (n) => Array.from({ length: n }, (_, i) => ({
  id: `c${i}`, is_mine: false, author_name: "Dana", author_role: "consultant",
  created_at: new Date(Date.UTC(2026, 11, 4, 8, i)).toISOString(), body: `n${i}`,
}));

test("a long thread: its newest comments, with a line saying older ones aren't shown (#232)", async () => {
  const shown = Number(constLine("THREAD_SHOWN").match(/\d+/)[0]);
  assert.equal(shown, 200);
  // The server gives the newest THREAD_SHOWN + 1: one more than is shown means it was cut.
  const { app, el, calls } = sandbox({ thread: notes(shown + 1) });
  await app.loadThread(el("notes-thread"), { general: true });
  await new Promise((r) => setImmediate(r));
  const get = calls.find((c) => c[0] === "GET" && c[1].includes("/comments?"));
  assert.equal(get[1], `/api/babies/baby-1/comments?general=true&limit=${shown + 1}`);
  const html = el("notes-thread").innerHTML;
  assert.ok(html.startsWith(`<p class="thread-cut">${t("comments.olderNotShown")}</p>`), html.slice(0, 120));
  assert.ok(!html.includes(">n0<"), "the oldest of the answer is left out");
  assert.ok(html.includes(">n1<") && html.trimEnd().endsWith(">n200</p></div>"), "the rest, newest at the bottom");
  assert.equal((html.match(/class="bubble /g) || []).length, shown);
  const seen = calls.find((c) => c[0] === "POST");
  assert.equal(seen[2].up_to, notes(shown + 1)[shown].created_at, "read up to the newest");
});

test("a thread that fits: every comment and no 'older' line (#232)", async () => {
  for (const n of [1, 200]) {
    const { app, el } = sandbox({ thread: notes(n) });
    await app.loadThread(el("sleep-comments"), { sleep_session_id: SLEEP });
    const html = el("sleep-comments").innerHTML;
    assert.ok(!html.includes("thread-cut"), `${n}: no line`);
    assert.equal((html.match(/class="bubble /g) || []).length, n);
  }
});

/** "YYYY-MM-DD", ``n`` days before today's sleep day in UTC (07:00 cut). */
const daysAgo = (n) => new Date(Date.now() - 7 * 36e5 - n * 864e5).toISOString().slice(0, 10);

test("a sleep in the week on screen opens over it, with no request", async () => {
  const row = { id: SLEEP, start_at: consultantThread.sleep_start_at, sleep_day: daysAgo(1) };
  const { app, calls } = sandbox({ logRows: [row] });
  await app.openUnreadThread(SLEEP, consultantThread.sleep_start_at);
  assert.deepEqual(plain(calls), [["openSleep", SLEEP]]);
});

test("a sleep not on screen is asked for by its start time, then the log opens at its week and day (#312)", async () => {
  // Two weeks back and a day: the week that ends 14 days before today holds it.
  const day = daysAgo(15);
  const { app, calls } = sandbox({ found: [{ id: "other", sleep_day: day }, { id: SLEEP, sleep_day: day }] });
  await app.openUnreadThread(SLEEP, consultantThread.sleep_start_at);
  const get = calls.find((c) => c[0] === "GET" && c[1].includes("/sleep?"));
  const q = new URLSearchParams(get[1].split("?")[1]);
  assert.equal(q.get("since"), consultantThread.sleep_start_at);
  assert.ok(new Date(q.get("until")) > new Date(consultantThread.sleep_start_at));
  assert.deepEqual(plain(calls.find((c) => c[0] === "openLog")), ["openLog", { week: daysAgo(14), day }]);
  assert.deepEqual(plain(calls.at(-1)), ["openSleep", SLEEP]);
});

test("a sleep of another week than the one on screen opens the log at its own week", async () => {
  const day = daysAgo(8);
  const { app, calls } = sandbox({ logRows: [{ id: "this-week", sleep_day: daysAgo(0) }], found: [{ id: SLEEP, sleep_day: day }] });
  await app.openUnreadThread(SLEEP, consultantThread.sleep_start_at);
  assert.deepEqual(plain(calls.find((c) => c[0] === "openLog")), ["openLog", { week: daysAgo(7), day }]);
  assert.deepEqual(plain(calls.at(-1)), ["openSleep", SLEEP]);
});

test("a sleep that is gone: a message, and the badge is refreshed", async () => {
  const { app, calls } = sandbox({ logRows: [], found: [] });
  await app.openUnreadThread(SLEEP, consultantThread.sleep_start_at);
  assert.ok(calls.some((c) => c[0] === "toast" && c[1] === t("unread.sleepGone")));
  assert.ok(!calls.some((c) => c[0] === "openSleep"));
});

test("the notes link opens the Notes sheet; Mark all as read posts seen-all", async () => {
  const { app, calls } = sandbox();
  await app.openUnreadThread(null, null);
  assert.deepEqual(plain(calls), [["openNotes"]]);
  calls.length = 0;
  const target = { closest: (sel) => (sel === ".unread-all" ? {} : null) };
  await app.onUnreadClick({ target });
  assert.deepEqual(plain(calls[0]), ["POST", "/api/babies/baby-1/comments/seen-all", null]);
  assert.ok(calls.some((c) => c[1] === "/api/babies/baby-1/comments/unread"));
});

test("a tap on a thread in the badge opens it", async () => {
  const { app, calls } = sandbox({ logRows: [{ id: SLEEP, sleep_day: daysAgo(0) }] });
  const item = { dataset: { sleep: SLEEP, start: consultantThread.sleep_start_at } };
  const target = { closest: (sel) => (sel === ".unread-item" ? item : null) };
  await app.onUnreadClick({ target });
  assert.deepEqual(plain(calls.at(-1)), ["openSleep", SLEEP]);
});

test("every unread string is in English and Hebrew", () => {
  const HE = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8"));
  const keys = Object.keys(EN).filter((k) => k.startsWith("unread."));
  assert.ok(keys.length >= 6, keys.join());
  for (const k of keys) assert.ok(HE[k], `he.json is missing ${k}`);
});

test("one new note is read out in the singular (review on #331)", async () => {
  // Hebrew "1 חדשות" is wrong: one new note needs its own string, as every counted sentence has.
  const one = { ...notesThread, count: 1 };
  const { app, el } = sandbox({ unread: { count: 1, threads: [one] } });
  await app.refreshUnread();
  assert.ok("more.notesNew.one" in EN, "en.json has the singular");
  for (const id of ["today-notes", "more-notes", "notes-btn"]) {
    assert.equal(el(id).attrs["aria-label"], t("more.notesNew.one", { n: 1 }), id);
  }
});
