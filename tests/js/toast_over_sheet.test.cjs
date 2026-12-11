// Where the toast goes when a sheet is open (#151), run in node with the real toastHome(),
// toast(), onSheetClose(), saveWhen() and onWhenQuick() from app.js and a small fake page.
//
// A sheet is a <dialog> opened with showModal(): the browser puts it in the top layer, above
// every z-index, so a toast outside it is hidden behind it ("Link copied" over the Family sheet
// was never seen). The toast now moves into the open sheet, and out again if the sheet closes
// while it is showing. It checks:
//   - no sheet open: the toast is in the page body, as before;
//   - the Family sheet open: "Link copied" is inside the Family sheet, shown;
//   - two sheets open: the toast goes in the one on top, the one with the focus, even when that
//     one comes earlier in the page;
//   - no focus inside a sheet (Safari doesn't focus a tapped button): the last open sheet, with
//     one sheet and with two;
//   - after the sheet closes, the next toast goes back to the body;
//   - a sheet that closes with its toast showing hands the toast to the sheet below, or the
//     body, still shown: the "Earlier…" sheet's "Sleep started", "Start time updated" and
//     "End time updated" (it shows the toast, then closes), and an Undo whose sheet is closed;
//   - the Undo button still works from inside a sheet.
// The browser check (the toast drawn on top at its centre, 360 px, EN + HE) is in the PR.
// Run by tests/test_toast_over_sheet_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` in app.js: from its first line to the first `}` at
 *  the start of a line (as in undo_toast.test.cjs). */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

/** The start-up line that gives every sheet the close listener. */
const WIRING = APP_JS.split("\n").filter((line) => line.includes('addEventListener("close", onSheetClose)'));
assert.equal(WIRING.length, 1, "every dialog gets onSheetClose once, at start-up");

const CODE = [
  /^const UNDO_MS = .*;$/m.exec(APP_JS)[0],
  /^const when = .*;$/m.exec(APP_JS)[0],
  ...["toastHome", "toast", "onSheetClose", "saveWhen", "onWhenQuick"].map(topLevel),
  ...WIRING,
  "globalThis.app = { toast, saveWhen, onWhenQuick, when };",
].join("\n");

/** A page element with a parent, so moving it (append) takes it out of its old place, as in a
 *  browser. ``open`` is a dialog's open state; closest() looks for an open dialog. */
function element(tag = "div", id = "") {
  const listeners = {};
  let text = "";
  const el = {
    tag, id, hidden: false, open: false, children: [], parentNode: null, className: "", type: "",
    get textContent() { return text + el.children.map((c) => c.textContent).join(""); },
    set textContent(v) { text = String(v); for (const c of el.children) c.parentNode = null; el.children = []; },
    append(...nodes) {
      for (const n of nodes) {
        if (n.parentNode) n.parentNode.children = n.parentNode.children.filter((c) => c !== n);
        n.parentNode = el; el.children.push(n);
      }
    },
    contains(n) { for (let e = n; e; e = e.parentNode) if (e === el) return true; return false; },
    closest(sel) {
      assert.equal(sel, "dialog[open]");
      for (let e = el; e; e = e.parentNode) if (e.tag === "dialog" && e.open) return e;
      return null;
    },
    showModal() { el.open = true; },
    /** As in a browser: the sheet is hidden at once, its "close" event comes a moment later. */
    close() {
      if (!el.open) return;
      el.open = false;
      setImmediate(() => { for (const l of listeners.close || []) l.fn({ target: el }); });
    },
    addEventListener(ev, fn, opts = {}) { (listeners[ev] ||= []).push({ fn, once: Boolean(opts.once) }); },
    click() {
      const ls = listeners.click || [];
      listeners.click = ls.filter((l) => !l.once);
      for (const l of ls) l.fn();
    },
  };
  return el;
}

/** The page: the sheets in index.html's order (the detail sheet comes after the delete
 *  confirmation, so a test can open them out of page order), then the toast at the end of the
 *  body. */
function sandbox() {
  const body = element("body");
  const els = {};
  for (const id of ["manual-dialog", "delete-dialog", "when-dialog", "sleep-dialog", "family-dialog", "until-dialog", "account-dialog"]) {
    els[id] = element("dialog", id);
    body.append(els[id]);
  }
  els.toast = element("div", "toast");
  els.toast.hidden = true;
  body.append(els.toast);
  const timers = [];
  const document = {
    body,
    activeElement: body,
    createElement: (tag) => element(tag),
    querySelectorAll(sel) {
      const dialogs = body.children.filter((c) => c.tag === "dialog");
      if (sel === "dialog") return dialogs;
      assert.equal(sel, "dialog[open]");
      return dialogs.filter((c) => c.open);
    },
  };
  els["when-error"] = element("div", "when-error");
  els["view-log"] = element("div", "view-log");
  els["view-log"].hidden = true;
  const requests = [];
  const ctx = {
    $: (id) => els[id], document, Date, t: (k) => k, requests,
    babyPath: (p) => `/api/babies/baby-a${p}`,
    api: async (url, opts = {}) => { requests.push(`${opts.method || "GET"} ${url}`); return {}; },
    // The real one shows its toast inside the call, before saveWhen() closes the sheet.
    logStartOrStop: async (isStop) => ctx.app.toast(isStop ? "main.wokeLogged" : "main.sleepStarted"),
    refreshStatus: () => {}, openLog: async () => {},
    // A fixed end offers the where/how chips (#159): another baby here, so no card.
    state: { baby: { id: "baby-b" } }, offerSleepTags: () => {},
    setTimeout: (fn, ms) => { const h = { fn, ms, cleared: false }; timers.push(h); return h; },
    clearTimeout: (h) => { if (h) h.cleared = true; },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  /** Open a sheet the way showModal() does: it is shown and the focus moves into it. */
  const openSheet = (id) => {
    els[id].showModal();
    const field = element("button");
    els[id].append(field);
    document.activeElement = field;
  };
  /** Close a sheet; the focus goes back behind it (to the body here). */
  const closeSheet = (id) => { els[id].close(); document.activeElement = body; };
  const toastText = () => (els.toast.hidden ? null : els.toast.children[0]?.textContent ?? null);
  return { app: ctx.app, els, document, body, openSheet, closeSheet, toastText, timers, requests };
}

test("no sheet open: the toast is in the page body", () => {
  const s = sandbox();
  s.app.toast("Sleep started");
  assert.equal(s.els.toast.parentNode, s.body);
  assert.equal(s.toastText(), "Sleep started");
});

test("Family sheet open: \"Link copied\" shows inside the sheet, not behind it (#151)", () => {
  const s = sandbox();
  s.openSheet("family-dialog");
  s.app.toast("Link copied");
  assert.equal(s.els.toast.parentNode, s.els["family-dialog"]);
  assert.equal(s.toastText(), "Link copied");
  assert.equal(s.body.children.filter((c) => c === s.els.toast).length, 0, "only one toast, moved");
});

test("two sheets open: the toast goes in the one on top (the one with the focus)", () => {
  const s = sandbox();
  s.openSheet("sleep-dialog");
  s.openSheet("delete-dialog"); // on top, though it comes earlier in the page (not a real pair)
  s.app.toast("Could not delete");
  assert.equal(s.els.toast.parentNode, s.els["delete-dialog"]);
});

test("no focus inside a sheet (Safari after a tap): the last open sheet", () => {
  const s = sandbox();
  s.openSheet("account-dialog");
  s.document.activeElement = s.body;
  s.app.toast("Name saved");
  assert.equal(s.els.toast.parentNode, s.els["account-dialog"]);
  s.document.activeElement = null;
  s.app.toast("Name saved");
  assert.equal(s.els.toast.parentNode, s.els["account-dialog"]);
});

test("two sheets open and no focus in either: the last open one in the page", () => {
  const s = sandbox();
  s.openSheet("family-dialog");
  s.openSheet("until-dialog"); // the access date over the Family sheet, a real pair
  s.document.activeElement = s.body;
  s.app.toast("Access updated");
  assert.equal(s.els.toast.parentNode, s.els["until-dialog"]);
});

test("after the sheet closes, the next toast goes back to the body", () => {
  const s = sandbox();
  s.openSheet("manual-dialog");
  s.app.toast("Could not save");
  assert.equal(s.els.toast.parentNode, s.els["manual-dialog"]);
  s.els["manual-dialog"].close();
  s.document.activeElement = s.body;
  s.app.toast("Sleep added");
  assert.equal(s.els.toast.parentNode, s.body);
  assert.equal(s.toastText(), "Sleep added");
});

const tick = () => new Promise((r) => setImmediate(r));

test("a sheet that closes under its toast hands it to the body, still shown", async () => {
  const s = sandbox();
  s.openSheet("when-dialog");
  s.app.toast("main.sleepStarted");
  s.closeSheet("when-dialog");
  await tick();
  assert.equal(s.els.toast.parentNode, s.body);
  assert.equal(s.toastText(), "main.sleepStarted");
});

test("\"Earlier…\" → now: \"Sleep started\" is seen after the sheet closes itself (review on #151)", async () => {
  const s = sandbox();
  s.app.when.mode = "start";
  s.openSheet("when-dialog");
  await s.app.onWhenQuick(0);
  assert.equal(s.els["when-dialog"].open, false, "the sheet closed");
  await tick();
  assert.equal(s.els.toast.parentNode, s.body);
  assert.equal(s.toastText(), "main.sleepStarted");
});

for (const [mode, field, text] of [["editStart", "start_at", "when.startUpdated"], ["fixEnd", "end_at", "when.endUpdated"]]) {
  test(`"Earlier…" in ${mode} mode: "${text}" is seen after the sheet closes`, async () => {
    const s = sandbox();
    Object.assign(s.app.when, { mode, sleep: { id: "s1" } });
    s.openSheet("when-dialog");
    await s.app.saveWhen("2026-12-06T10:00:00.000Z");
    assert.deepEqual(s.requests, ["PATCH /api/babies/baby-a/sleep/s1"], field);
    await tick();
    assert.equal(s.els.toast.parentNode, s.body);
    assert.equal(s.toastText(), text);
  });
}

test("a closing sheet hands its toast to the sheet below it", async () => {
  const s = sandbox();
  s.openSheet("family-dialog");
  s.openSheet("until-dialog");
  s.app.toast("Access updated");
  s.els["until-dialog"].close();
  s.document.activeElement = s.els["family-dialog"].children[0]; // the focus goes back to the Family sheet
  await tick();
  assert.equal(s.els.toast.parentNode, s.els["family-dialog"]);
  assert.equal(s.toastText(), "Access updated");
});

test("an Undo whose sheet is closed stays on screen and still works", async () => {
  const s = sandbox();
  s.openSheet("sleep-dialog");
  let undone = 0;
  s.app.toast("main.wokeLogged", { label: "Undo", run: () => undone++ });
  s.closeSheet("sleep-dialog");
  await tick();
  assert.equal(s.els.toast.parentNode, s.body);
  s.els.toast.children.find((c) => c.className === "toast-action").click();
  assert.equal(undone, 1);
});

test("a hidden toast is left where it is when its sheet closes", async () => {
  const s = sandbox();
  s.openSheet("account-dialog");
  s.app.toast("Name saved");
  s.els.toast.hidden = true; // its time ran out
  s.closeSheet("account-dialog");
  await tick();
  assert.equal(s.els.toast.parentNode, s.els["account-dialog"]);
});

test("the Undo button still works from inside a sheet", () => {
  const s = sandbox();
  s.openSheet("sleep-dialog");
  let undone = 0;
  s.app.toast("Woke up — logged", { label: "Undo", run: () => undone++ });
  assert.equal(s.els.toast.parentNode, s.els["sleep-dialog"]);
  const btn = s.els.toast.children.find((c) => c.className === "toast-action");
  btn.click();
  assert.equal(undone, 1);
  assert.equal(s.els.toast.hidden, true);
});
