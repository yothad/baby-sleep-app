// Weekly summary page (#23): turns GET /stats/weekly into the rows of the page and into the
// plain text that "Send by email" and "Share" hand to the phone. Plain functions with no
// imports and no page access, so the node tests can run them (tests/js/summary.test.cjs);
// app.js passes in the translation and formatting helpers.
//
// Every number comes from the API, which takes them from sleepstats.summarize() (the same
// values as GET /stats?days=7 and GET /stats/compare): nothing here averages, sums or
// subtracts. It only picks which value goes in which cell, and hides an average that rests
// on too few complete days (the shared dashboard rule: "n of 7 days complete" instead).

/** The page's rows, in order: [key, label key, how to format, summary field(s)]. */
const ROWS = [
  ["bedtime", "card.bedtime", "clock", "bedtime_median"],
  ["wake_time", "card.wokeUp", "clock", "wake_median"],
  ["night_sleep", "card.nightSleep", "duration", "night_sleep_mean_min"],
  ["wakings", "card.wakings", "number", "wakings_mean"],
  ["naps", "weekly.naps", "naps", "naps_mean"],
  ["longest", "card.longest", "duration", "longest_stretch_median_min"],
];

/** The longest mailto: link we make, in characters of the encoded link, on a phone and
 *  elsewhere (Needs your OK on #227, option b).
 *
 *  The link is encoded, so a Hebrew letter takes 6 characters ("%D7%A9"): the Hebrew table
 *  alone is about 3,000.
 *  - Phones: the mail apps this button opens (iOS Mail, Gmail and others through Android
 *    intents) take links far longer than 8,000; 8,000 also stays under the 8 KB request
 *    line many web servers accept, should the link go to a webmail site.
 *  - Elsewhere (desktop): on Windows, a mailto: link over about 2,048 characters is widely
 *    reported to do nothing at all when clicked (Outlook, the Mail app; Microsoft gives
 *    2,083 as the URL limit and less for protocol handlers), and Outlook may cut the body
 *    near 1,800. So 1,800, and when not even the table fits, the email opens with a one-line
 *    body pointing to Print / save as PDF, so the button always opens something.
 *  Up to the cap nothing is cut; past it, comments go first (the oldest), then the "vs last
 *  week" lines (shortenedBody). */
export const MAILTO_MAX_PHONE = 8000;
export const MAILTO_MAX_DESKTOP = 1800;

/** A comment longer than this is cut with "…" in the email (the page shows it whole), so
 *  one long note can't push the later ones out. */
export const EMAIL_COMMENT_MAX = 300;

/** "–": no value, or too few complete days for an average. */
export const NONE = "–";

/** Whether a week has enough complete days for its averages to be shown. */
export function enough(week, minComplete) {
  return !!week && week.complete_days >= minComplete;
}

/** One cell: the week's value formatted, or NONE. */
function cell(week, kind, field, minComplete, f) {
  if (!enough(week, minComplete)) return NONE;
  const v = week[field];
  if (v == null) return NONE;
  if (kind === "clock") return f.fmtHm(v);
  if (kind === "duration") return f.fmtDur(v);
  if (kind === "number") return f.fmtNum(v);
  // Naps: "2.1 · 2h 10m", naps a day and daytime sleep a day, as on the main-screen card.
  return f.translate("card.napsValue", { n: f.fmtNum(v), dur: f.fmtDur(week.nap_total_mean_min ?? 0) });
}

/**
 * The summary table.
 *
 * @param data GET /stats/weekly.
 * @param opts { minComplete, translate, fmtHm, fmtDur, fmtNum }
 * @returns null before the first completed night; otherwise
 *          { rows: [{ key, label, current, previous }], complete: { current, previous },
 *            sparse }. `sparse`: a week has too few complete days, so its averages show NONE.
 */
export function summaryRows(data, opts) {
  const { this_week: cur, previous_week: prev } = data;
  if (!cur) return null;
  const { minComplete, translate: t } = opts;
  const rows = ROWS.map(([key, label, kind, field]) => ({
    key,
    label: t(label),
    current: cell(cur, kind, field, minComplete, opts),
    previous: cell(prev, kind, field, minComplete, opts),
  }));
  const count = (w) => (w ? t("weekly.completeValue", { n: w.complete_days, days: w.days }) : NONE);
  return {
    rows,
    complete: { current: count(cur), previous: count(prev) },
    sparse: !enough(cur, minComplete) || !enough(prev, minComplete),
  };
}

/** Members who get "Send by email": everyone who can still see the baby (parents and a
 *  consultant whose access hasn't ended), except the person sending. */
export function recipients(members) {
  return (members ?? []).filter((m) => m.has_access && !m.is_me).map((m) => m.email);
}

/**
 * The summary as plain-text parts, for the email body and the share sheet.
 *
 * @param table  summaryRows(data, ...), not null.
 * @param parts  { title, range, changes: [line], comments: [line], notes: [line], translate }
 *               `changes` are the "vs last week" lines as the page shows them (#34);
 *               `comments` are already formatted "Fri 4 Dec · Dana (parent): text".
 * @returns { table: [line], sections: [{ heading, lines, trim?, dropOldest? }] }: the table part (title,
 *          range, every row, days complete and the sparse note) is never shortened; the
 *          sections are, in the order they can be given up: comments first, then changes.
 */
export function summaryParts(table, parts) {
  const { title, range, changes, comments, notes, translate: t } = parts;
  const lines = [title, range, ""];
  for (const r of table.rows) {
    lines.push(t("weekly.textLine", { label: r.label, current: r.current, previous: r.previous }));
  }
  lines.push(t("weekly.textLine", {
    label: t("weekly.complete"), current: table.complete.current, previous: table.complete.previous,
  }));
  lines.push(...notes);
  const sections = [];
  if (changes.length) sections.push({ heading: t("week.vs.previous_week"), lines: changes.map((c) => `- ${c}`) });
  sections.push(comments.length
    ? { heading: t("weekly.comments"), lines: comments, trim: true, dropOldest: true }
    : { heading: t("weekly.comments"), lines: [t("weekly.noComments")] });
  return { table: lines, sections };
}

/** The parts as one text: the table, then each section after a blank line.
 *
 *  Every text that leaves the app (the email body, the share text) is made here, so this is
 *  where the no-break spaces of the screen's durations (fmtDur in app.js, #78) go back to
 *  plain spaces: the text people send stays as it was, whatever their mail app does with a
 *  no-break space. */
export function joinParts({ table, sections }) {
  return [...table, ...sections.flatMap((s) => ["", s.heading, ...s.lines])].join("\n")
    .replaceAll("\u00a0", " ");
}

/** The full summary as plain text (the share sheet). */
export function summaryText(table, parts) {
  return joinParts(summaryParts(table, parts));
}

/** `text` cut to `max` characters with "…", at most. Counted in code points (Array.from),
 *  so an emoji is never split in half: half a surrogate pair makes encodeURIComponent throw. */
export function cut(text, max) {
  const chars = Array.from(text);
  return chars.length <= max ? text : `${chars.slice(0, max - 1).join("").trimEnd()}…`;
}

/**
 * The email body: the whole summary if `fits(body)`, else shortened. Long comments are cut
 * first (EMAIL_COMMENT_MAX); then lines are given up from the last section (the comments,
 * the oldest first, so the email keeps the newest ones as the page does), then from the end
 * of the one before (the "vs last week" lines); a section with no line left loses its
 * heading too. The table is never cut, even if it doesn't fit alone:
 * then the body is the table and `shortened`, and the person can use Share or the page.
 * `shortened` is added whenever something was left out.
 */
export function shortenedBody(parts, fits, shortened) {
  const full = joinParts(parts);
  if (fits(full)) return full;
  const sections = parts.sections.map((s) => ({
    ...s, lines: s.trim ? s.lines.map((l) => cut(l, EMAIL_COMMENT_MAX)) : [...s.lines],
  }));
  const body = () => `${joinParts({ table: parts.table, sections })}\n\n${shortened}`;
  while (sections.length && !fits(body())) {
    const last = sections[sections.length - 1];
    if (last.dropOldest) last.lines.shift();
    else last.lines.pop();
    if (!last.lines.length) sections.pop();
  }
  return body();
}

/** Email addresses for the "to" part of a mailto: link (the "@" left as it is, which every
 *  mail app reads; anything else unusual percent-encoded). */
function encodeTo(to) {
  return to.map((a) => encodeURIComponent(a).replace(/%40/g, "@")).join(",");
}

/**
 * A mailto: link that opens the person's own mail app with the summary filled in: nothing
 * is sent by our server (no mail service, #172). Lines end with CRLF (RFC 6068). `parts` are
 * summaryParts(...); past `max` characters they are shortened by shortenedBody, and the
 * table is kept whole. With `tooLong` (desktop), when even the table doesn't fit, the body
 * is that one line instead, so the link stays short enough to open.
 */
export function mailtoHref({ to, subject, parts, shortened, tooLong = null }, max = MAILTO_MAX_PHONE) {
  const head = `mailto:${encodeTo(to)}?subject=${encodeURIComponent(subject)}&body=`;
  const enc = (text) => encodeURIComponent(text.replace(/\n/g, "\r\n"));
  const fits = (text) => (head + enc(text)).length <= max;
  if (tooLong && !fits(`${joinParts({ table: parts.table, sections: [] })}\n\n${shortened}`)) {
    return head + enc(tooLong);
  }
  return head + enc(shortenedBody(parts, fits, shortened));
}

/** Whether this looks like a phone or tablet, for the mailto: cap: the browser says so
 *  (navigator.userAgentData.mobile, Chromium), or the main pointer is a finger (coarse,
 *  which also covers iOS Safari and Firefox on Android). `nav` and `media` are passed in
 *  (navigator and matchMedia) so the node tests can run it. */
export function isPhone(nav, media) {
  return nav?.userAgentData?.mobile === true || Boolean(media?.("(pointer: coarse)")?.matches);
}
