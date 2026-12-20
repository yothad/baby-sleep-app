// The weekly summary page (#23), run in node: src/baby_sleep/static/summary.js.
//
// summaryRows only places the API's numbers in the table, and the text / mailto helpers
// only wrap them for the phone's mail app or share sheet:
//   - each cell is the summary field of its week (medians for clock times and the longest
//     stretch, means for the rest), as GET /stats?days=7 gives them;
//   - a week with too few complete days shows "–", never a misleading average, and its
//     "n of 7" count instead;
//   - "Send by email" goes to current members only (not an ended consultant, not oneself);
//   - the mailto: link stays under its cap (8,000 on a phone, 1,800 elsewhere): comments go
//     first (the oldest), then the "vs last week" lines, and the table (every row, days
//     complete, the sparse note) is never cut, also in Hebrew, where every letter takes 6
//     characters of the encoded link; on a desktop where not even the table fits, the body
//     is one line pointing to Print / save as PDF;
//   - a long comment is cut by code points, so an emoji is never split.
// Run by tests/test_weekly_summary_js.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const SUMMARY_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "summary.js")).href;

const OPTS = {
  minComplete: 3,
  translate: (key, vars = {}) => `${key}${Object.keys(vars).length ? JSON.stringify(vars) : ""}`,
  fmtDur: (m) => `${m}min`,
  fmtHm: (hms) => hms.slice(0, 5),
  fmtNum: (x) => String(x),
};

/** A WindowSummary as GET /stats/weekly gives it (the fields the page reads). */
function week(start, end, over = {}) {
  return {
    days: 7, start, end, days_with_data: 7, complete_days: 6,
    bedtime_median: "19:30:00", wake_median: "06:40:00", night_sleep_mean_min: 640,
    wakings_mean: 1.4, naps_mean: 2.5, nap_total_mean_min: 150, longest_stretch_median_min: 300,
    total_sleep_mean_min: 790,
    ...over,
  };
}

function data(over = {}) {
  return {
    this_week: week("2026-11-23", "2026-11-29"),
    previous_week: week("2026-11-16", "2026-11-22", {
      bedtime_median: "19:10:00", wake_median: "06:20:00", night_sleep_mean_min: 610,
      wakings_mean: 2, naps_mean: 3, nap_total_mean_min: 170, longest_stretch_median_min: 240,
      complete_days: 5,
    }),
    changes: null,
    comments: [],
    ...over,
  };
}

test("every cell is its week's summary value", async () => {
  const { summaryRows } = await import(SUMMARY_JS);
  const table = summaryRows(data(), OPTS);
  const byKey = Object.fromEntries(table.rows.map((r) => [r.key, [r.current, r.previous]]));
  assert.deepEqual(byKey, {
    bedtime: ["19:30", "19:10"],
    wake_time: ["06:40", "06:20"],
    night_sleep: ["640min", "610min"],
    wakings: ["1.4", "2"],
    naps: ['card.napsValue{"n":"2.5","dur":"150min"}', 'card.napsValue{"n":"3","dur":"170min"}'],
    longest: ["300min", "240min"],
  });
  assert.deepEqual(table.rows.map((r) => r.label), [
    "card.bedtime", "card.wokeUp", "card.nightSleep", "card.wakings", "weekly.naps", "card.longest",
  ]);
  assert.deepEqual(table.complete, {
    current: 'weekly.completeValue{"n":6,"days":7}',
    previous: 'weekly.completeValue{"n":5,"days":7}',
  });
  assert.equal(table.sparse, false);
});

test("a sparse week shows no averages, only its complete-day count", async () => {
  const { summaryRows, NONE } = await import(SUMMARY_JS);
  const d = data();
  d.previous_week.complete_days = 2;
  const table = summaryRows(d, OPTS);
  assert.ok(table.rows.every((r) => r.previous === NONE), JSON.stringify(table.rows));
  assert.ok(table.rows.every((r) => r.current !== NONE));
  assert.equal(table.complete.previous, 'weekly.completeValue{"n":2,"days":7}');
  assert.equal(table.sparse, true);
  // Exactly the minimum is enough.
  d.previous_week.complete_days = 3;
  assert.equal(summaryRows(d, OPTS).sparse, false);
});

test("a value missing all week is a dash, not zero", async () => {
  const { summaryRows, NONE } = await import(SUMMARY_JS);
  const d = data();
  d.this_week.wake_median = null;
  const row = summaryRows(d, OPTS).rows.find((r) => r.key === "wake_time");
  assert.equal(row.current, NONE);
});

test("nothing before the first completed night", async () => {
  const { summaryRows } = await import(SUMMARY_JS);
  assert.equal(summaryRows({ this_week: null, previous_week: null, changes: null, comments: [] }, OPTS), null);
});

test("email goes to current members, not an ended consultant or the sender", async () => {
  const { recipients } = await import(SUMMARY_JS);
  const members = [
    { email: "me@example.com", has_access: true, is_me: true },
    { email: "partner@example.com", has_access: true, is_me: false },
    { email: "consultant@example.com", has_access: true, is_me: false },
    { email: "ended@example.com", has_access: false, is_me: false },
  ];
  assert.deepEqual(recipients(members), ["partner@example.com", "consultant@example.com"]);
  assert.deepEqual(recipients(null), []);
});

const fs = require("node:fs");
const LOCALES = path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "locales");
const HE = JSON.parse(fs.readFileSync(path.join(LOCALES, "he.json"), "utf-8"));
/** t() with the real Hebrew strings, as the page uses them. */
const heT = (key, vars = {}) => HE[key].replace(/\{(\w+)\}/g, (_, k) => String(vars[k]));
const HE_OPTS = { ...OPTS, translate: heT, fmtDur: (m) => `${Math.floor(m / 60)} ש׳ ${m % 60} ד׳` };

function heParts(mod, d, { changes = [], comments = [], notes = [] } = {}) {
  const table = mod.summaryRows(d, HE_OPTS);
  return mod.summaryParts(table, {
    title: "גילי: סיכום שבועי", range: "השבוע יום ה׳, 3 בדצמ׳ – יום ד׳, 9 בדצמ׳, בהשוואה ליום ה׳, 26 בנוב׳ – יום ד׳, 2 בדצמ׳",
    translate: heT, changes, comments, notes,
  });
}
const bodyOf = (href) => decodeURIComponent(href.split("body=")[1]).split("\r\n");
const TO = ["parent.two@example.com", "consultant@example.com"];

test("the text has every row, the changes and the comments", async () => {
  const { summaryRows, summaryText } = await import(SUMMARY_JS);
  const table = summaryRows(data(), OPTS);
  const text = summaryText(table, {
    title: "Gili: weekly summary", range: "23-29 Nov", translate: OPTS.translate,
    changes: ["Bedtime 20m later"], comments: ["Sun 29 Nov · Dana (parent): good night"], notes: [],
  });
  const lines = text.split("\n");
  assert.equal(lines[0], "Gili: weekly summary");
  assert.ok(lines.includes('weekly.textLine{"label":"card.bedtime","current":"19:30","previous":"19:10"}'));
  assert.ok(lines.includes("- Bedtime 20m later"));
  assert.equal(lines.at(-1), "Sun 29 Nov · Dana (parent): good night");
  const empty = summaryText(table, { title: "T", range: "R", translate: OPTS.translate, changes: [], comments: [], notes: [] });
  assert.equal(empty.split("\n").at(-1), "weekly.noComments");
  assert.ok(!empty.includes("week.vs.previous_week"));
});

test("mailto link: recipients, subject and body, CRLF line ends", async () => {
  const { mailtoHref } = await import(SUMMARY_JS);
  const parts = { table: ["one", "two"], sections: [] };
  const href = mailtoHref({ to: ["a@example.com", "b+x@example.com"], subject: "Gili & week", parts, shortened: "S" });
  assert.equal(href, "mailto:a@example.com,b%2Bx@example.com?subject=Gili%20%26%20week&body=one%0D%0Atwo");
  const he = mailtoHref({ to: [], subject: "סיכום", parts: { table: ["שבוע"], sections: [] }, shortened: "S" });
  assert.equal(decodeURIComponent(he.split("body=")[1]), "שבוע");
});

test("plain spaces: the email and share text have no no-break space (#78)", async () => {
  // On screen, fmtDur keeps a duration whole with no-break spaces; the text people send
  // keeps ordinary spaces, as before #78.
  const mod = await import(SUMMARY_JS);
  const screenDur = (m) => `${Math.floor(m / 60)}h\u00a0${String(m % 60).padStart(2, "0")}m`;
  const table = mod.summaryRows(data(), { ...OPTS, fmtDur: screenDur });
  assert.equal(table.rows.find((r) => r.key === "night_sleep").current, "10h\u00a040m");
  const parts = mod.summaryParts(table, {
    title: "T", range: "R", changes: ["Night sleep 30m\u00a0longer"], comments: [], notes: [], translate: OPTS.translate,
  });
  const text = mod.joinParts(parts);
  assert.ok(!text.includes("\u00a0"), JSON.stringify(text));
  assert.ok(text.includes("10h 40m") && text.includes("30m longer"), text);
  const body = bodyOf(mod.mailtoHref({ to: TO, subject: "s", parts, shortened: "S" })).join("\n");
  assert.ok(!body.includes("\u00a0") && body.includes("10h 40m"), body);
});

test("Hebrew: the whole summary fits, with the changes and comments", async () => {
  const mod = await import(SUMMARY_JS);
  const changes = ["שעת השכבה מאוחרת ב־16 ד׳", "התעוררות מאוחרת ב־18 ד׳", "שינת לילה בערך אותו דבר",
    "יקיצות בערך אותו דבר", "שינת יום בערך אותו דבר", "סך השינה בערך אותו דבר"];
  const comments = ["יום ה׳, 3 בדצמ׳ · תנומה · דנה (הורה): נרדמה מהר הערב, בלי בכי.",
    "יום ד׳, 9 בדצמ׳ · לילה · יועצת (יועץ/ת): כדאי להקדים את התנומה האחרונה ברבע שעה."];
  const parts = heParts(mod, data(), { changes, comments });
  const href = mod.mailtoHref({ to: TO, subject: "גילי: סיכום שינה", parts, shortened: HE["weekly.shortened"] });
  assert.ok(href.length <= mod.MAILTO_MAX_PHONE, href.length);
  assert.deepEqual(bodyOf(href), mod.joinParts(parts).split("\n"));
  assert.ok(!bodyOf(href).includes(HE["weekly.shortened"]));
});

test("Hebrew sparse week: every row, days complete and the note survive", async () => {
  const mod = await import(SUMMARY_JS);
  const d = data();
  d.this_week.complete_days = 2;
  const sparse = heT("weekly.sparse", { min: 3 });
  const parts = heParts(mod, d, { notes: [sparse] });
  const lines = bodyOf(mod.mailtoHref({ to: TO, subject: "s", parts, shortened: "S" }));
  for (const key of ["card.bedtime", "card.wokeUp", "card.nightSleep", "card.wakings", "weekly.naps", "card.longest", "weekly.complete"]) {
    assert.ok(lines.some((l) => l.startsWith(`${HE[key]}:`)), key);
  }
  assert.ok(lines.includes(heT("weekly.textLine", { label: HE["weekly.complete"], current: "2 מתוך 7", previous: "5 מתוך 7" })));
  assert.ok(lines.includes(sparse));
});

test("too long: comments go first, then the changes; the table is never cut", async () => {
  const mod = await import(SUMMARY_JS);
  const comments = Array.from({ length: 40 }, (_, i) => `יום ה׳ · תנומה · דנה (הורה): הערה מספר ${i} ${"מילה ".repeat(15)}`);
  const changes = ["שעת השכבה מאוחרת ב־16 ד׳", "התעוררות מאוחרת ב־18 ד׳"];
  const parts = heParts(mod, data(), { changes, comments });
  const href = mod.mailtoHref({ to: TO, subject: "s", parts, shortened: "(קוצר)" });
  assert.ok(href.length <= mod.MAILTO_MAX_PHONE, href.length);
  const lines = bodyOf(href);
  for (const l of parts.table) assert.ok(lines.includes(l), l);
  for (const c of changes) assert.ok(lines.includes(`- ${c}`), c);
  assert.equal(lines.at(-1), "(קוצר)");
  const kept = comments.filter((c) => lines.includes(c));
  assert.ok(kept.length > 0 && kept.length < comments.length);
  assert.deepEqual(kept, comments.slice(-kept.length), "the newest comments are kept, in order");

  // A cap so small that only the table fits: no comment, no change, no empty heading.
  const tableOnly = mod.joinParts({ table: parts.table, sections: [] });
  const max = mod.mailtoHref({ to: TO, subject: "s", parts: { table: parts.table, sections: [] }, shortened: "(קוצר)" }).length
    + encodeURIComponent("\r\n\r\n(קוצר)").length;
  const small = bodyOf(mod.mailtoHref({ to: TO, subject: "s", parts, shortened: "(קוצר)" }, max));
  assert.deepEqual(small, [...tableOnly.split("\n"), "", "(קוצר)"]);
  assert.ok(!small.includes(HE["weekly.comments"]) && !small.includes(HE["week.vs.previous_week"]));
});

test("one long comment is cut with … and the later ones stay", async () => {
  const mod = await import(SUMMARY_JS);
  const table = mod.summaryRows(data(), OPTS);
  const long = `Sat 5 Dec · note · Dana (parent): ${"word ".repeat(400)}`;
  const short = "Tue 8 Dec · nap · Consultant (consultant): move the last nap earlier";
  const parts = mod.summaryParts(table, { title: "T", range: "R", translate: OPTS.translate, changes: [], comments: [long, short], notes: [] });
  const max = mod.mailtoHref({ to: [], subject: "s", parts, shortened: "S" }, 1e9).length - 100;
  const lines = bodyOf(mod.mailtoHref({ to: [], subject: "s", parts, shortened: "S" }, max));
  assert.ok(lines.includes(short));
  const cutLine = lines.find((l) => l.startsWith("Sat 5 Dec"));
  assert.ok(cutLine.length <= mod.EMAIL_COMMENT_MAX && cutLine.length > mod.EMAIL_COMMENT_MAX - 10, cutLine.length);
  assert.ok(cutLine.endsWith("…"));
});

test("recipients and subject alone over the cap: the table is still whole", async () => {
  const mod = await import(SUMMARY_JS);
  const parts = heParts(mod, data(), { comments: ["a comment"], changes: ["a change"] });
  const many = Array.from({ length: 400 }, (_, i) => `member${i}@example.com`);
  const lines = bodyOf(mod.mailtoHref({ to: many, subject: "s", parts, shortened: "S" }));
  assert.deepEqual(lines, [...parts.table, "", "S"]);
});

test("a comment is cut by code points: an emoji at the cut stays whole", async () => {
  const mod = await import(SUMMARY_JS);
  const text = `${"x".repeat(298)}😀😀 tail`;
  const short = mod.cut(text, 300);
  assert.equal(short, `${"x".repeat(298)}😀…`);
  assert.doesNotThrow(() => encodeURIComponent(short));
  // Through the whole email, as when the body is being shortened.
  const table = mod.summaryRows(data(), OPTS);
  const comments = [`Sat 5 Dec · note · Dana (parent): ${"x".repeat(264)}😀😀 tail`, ...Array.from({ length: 30 }, (_, i) => `c${i} ${"y".repeat(200)}`)];
  const parts = mod.summaryParts(table, { title: "T", range: "R", translate: OPTS.translate, changes: [], comments, notes: [] });
  assert.doesNotThrow(() => mod.mailtoHref({ to: [], subject: "s", parts, shortened: "S" }, 4000));
});

test("desktop: the lower cap, and one line when not even the table fits", async () => {
  const mod = await import(SUMMARY_JS);
  const tooLong = HE["weekly.tooLongForLink"];
  // Hebrew: the table alone is past 1,800, so the email opens with the one-line body.
  const heParts1 = heParts(mod, data(), { comments: ["הערה"], changes: ["שינוי"] });
  const href = mod.mailtoHref({ to: TO, subject: "גילי: סיכום שינה", parts: heParts1, shortened: "S", tooLong }, mod.MAILTO_MAX_DESKTOP);
  assert.ok(href.length <= mod.MAILTO_MAX_DESKTOP, href.length);
  assert.ok(href.startsWith(`mailto:${TO.join(",")}?subject=`));
  assert.deepEqual(bodyOf(href), [tooLong]);
  // English: the table fits, so it is kept and only comments are given up, under 1,800.
  const table = mod.summaryRows(data(), OPTS);
  const comments = Array.from({ length: 20 }, (_, i) => `c${i} ${"y".repeat(100)}`);
  const parts = mod.summaryParts(table, { title: "T", range: "R", translate: OPTS.translate, changes: ["a change"], comments, notes: [] });
  const en = mod.mailtoHref({ to: TO, subject: "s", parts, shortened: "S", tooLong: "TOO LONG" }, mod.MAILTO_MAX_DESKTOP);
  assert.ok(en.length <= mod.MAILTO_MAX_DESKTOP, en.length);
  const lines = bodyOf(en);
  for (const l of parts.table) assert.ok(lines.includes(l), l);
  assert.ok(!lines.includes("TOO LONG"));
  assert.equal(lines.at(-1), "S");
});

test("phone or not: the browser's own flag, or a finger as the main pointer", async () => {
  const { isPhone } = await import(SUMMARY_JS);
  const media = (coarse) => (q) => ({ matches: q === "(pointer: coarse)" && coarse });
  assert.equal(isPhone({ userAgentData: { mobile: true } }, media(false)), true);
  assert.equal(isPhone({ userAgentData: { mobile: false } }, media(false)), false);
  assert.equal(isPhone({}, media(true)), true); // iOS Safari: no userAgentData
  assert.equal(isPhone({}, media(false)), false);
  assert.equal(isPhone({}, undefined), false);
});
