// Where the toast goes when a sheet is open (#151), run in node with the real toast() and
// toastHome() from app.js and a small fake page.
//
// A sheet is a <dialog> opened with showModal(): the browser puts it in the top layer, above
// every z-index, so a toast outside it is hidden behind it ("Link copied" over the Family sheet
// was never seen). The toast now moves into the open sheet. It checks:
//   - no sheet open: the toast is in the page body, as before;
//   - the Family sheet open: "Link copied" is inside the Family sheet, shown;
//   - two sheets open (the delete confirmation over the detail sheet, which comes later in the
//     page): the toast goes in the one on top, the one with the focus;
//   - no focus inside a sheet (Safari doesn't focus a tapped button): the last open sheet;
//   - after the sheet closes, the next toast goes back to the body;
//   - the Undo button still works from inside a sheet.
// The browser check (elementFromPoint at the toast's centre, 360 px, EN + HE) is in the PR.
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

const CODE = [
  /^const UNDO_MS = .*;$/m.exec(APP_JS)[0],
  topLevel("toastHome"),
  topLevel("toast"),
  "globalThis.app = { toast };",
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
    closest(sel) {
      assert.equal(sel, "dialog[open]");
      for (let e = el; e; e = e.parentNode) if (e.tag === "dialog" && e.open) return e;
      return null;
    },
    showModal() { el.open = true; }, close() { el.open = false; },
    addEventListener(ev, fn, opts = {}) { (listeners[ev] ||= []).push({ fn, once: Boolean(opts.once) }); },
    click() {
      const ls = listeners.click || [];
      listeners.click = ls.filter((l) => !l.once);
      for (const l of ls) l.fn();
    },
  };
  return el;
}

/** The page: the sheets in index.html's order (the delete confirmation before the detail sheet,
 *  the Family sheet later), then the toast at the end of the body. */
function sandbox() {
  const body = element("body");
  const els = {};
  for (const id of ["manual-dialog", "delete-dialog", "sleep-dialog", "family-dialog", "account-dialog"]) {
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
      assert.equal(sel, "dialog[open]");
      return body.children.filter((c) => c.tag === "dialog" && c.open);
    },
  };
  const ctx = {
    $: (id) => els[id], document, Date,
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
  const toastText = () => (els.toast.hidden ? null : els.toast.children[0]?.textContent ?? null);
  return { app: ctx.app, els, document, body, openSheet, toastText, timers };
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
  s.openSheet("delete-dialog"); // on top, though it comes earlier in the page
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
