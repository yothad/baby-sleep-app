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

/** The longest mailto: link we aim for, in characters of the encoded link.
 *
 *  The link is encoded, so a Hebrew letter takes 6 characters ("%D7%A9"): the Hebrew table
 *  alone is about 3,000. The old ~2,000 limit came from old desktop browsers; the phone mail
 *  apps this button opens (Android intents, iOS Mail, Gmail) take links far longer. 8,000
 *  stays under the 8 KB request line many web servers accept, for a desktop browser that
 *  hands mailto: to a webmail site. Up to it, nothing is cut; past it, comments go first,
 *  then the "vs last week" lines, and the table is never cut (shortenedBody). */
export const MAILTO_MAX = 8000;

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
 * @returns { table: [line], sections: [{ heading, lines, trim? }] }: the table part (title,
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
    ? { heading: t("weekly.comments"), lines: comments, trim: true }
    : { heading: t("weekly.comments"), lines: [t("weekly.noComments")] });
  return { table: lines, sections };
}

/** The parts as one text: the table, then each section after a blank line. */
export function joinParts({ table, sections }) {
  return [...table, ...sections.flatMap((s) => ["", s.heading, ...s.lines])].join("\n");
}

/** The full summary as plain text (the share sheet). */
export function summaryText(table, parts) {
  return joinParts(summaryParts(table, parts));
}

/** `text` cut to `max` characters with "…", at most. */
function cut(text, max) {
  return text.length <= max ? text : `${text.slice(0, max - 1).trimEnd()}…`;
}

/**
 * The email body: the whole summary if `fits(body)`, else shortened. Long comments are cut
 * first (EMAIL_COMMENT_MAX); then lines are given up from the end of the last section
 * (the comments), then from the one before (the "vs last week" lines); a section with no
 * line left loses its heading too. The table is never cut, even if it doesn't fit alone:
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
    last.lines.pop();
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
 * A mailto: link that opens the phone's own mail app with the summary filled in: nothing is
 * sent by our server (no mail service, #172). Lines end with CRLF (RFC 6068). `parts` are
 * summaryParts(...); past `max` characters they are shortened by shortenedBody. The link is
 * at most `max` long unless the recipients, the subject and the table alone are longer:
 * the table is kept whole even then.
 */
export function mailtoHref({ to, subject, parts, shortened }, max = MAILTO_MAX) {
  const head = `mailto:${encodeTo(to)}?subject=${encodeURIComponent(subject)}&body=`;
  const enc = (text) => encodeURIComponent(text.replace(/\n/g, "\r\n"));
  return head + enc(shortenedBody(parts, (text) => (head + enc(text)).length <= max, shortened));
}
