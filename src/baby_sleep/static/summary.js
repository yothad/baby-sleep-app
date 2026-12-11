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

/** The longest mailto: link we make. Some mail apps and browsers cut links near 2,000
 *  characters, so a longer summary is shortened (the full text is on the page). */
export const MAILTO_MAX = 1900;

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
 * The summary as plain text, for the email body and the share sheet.
 *
 * @param data   GET /stats/weekly.
 * @param table  summaryRows(data, ...), not null.
 * @param parts  { title, range, changes: [line], comments: [line], notes: [line], translate }
 *               `changes` are the "vs last week" lines as the page shows them (#34);
 *               `comments` are already formatted "Fri 4 Dec · Dana (parent): text".
 */
export function summaryText(table, parts) {
  const { title, range, changes, comments, notes, translate: t } = parts;
  const lines = [title, range, ""];
  for (const r of table.rows) {
    lines.push(t("weekly.textLine", { label: r.label, current: r.current, previous: r.previous }));
  }
  lines.push(t("weekly.textLine", {
    label: t("weekly.complete"), current: table.complete.current, previous: table.complete.previous,
  }));
  if (notes.length) lines.push(...notes);
  if (changes.length) lines.push("", t("week.vs.previous_week"), ...changes.map((c) => `- ${c}`));
  lines.push("", t("weekly.comments"));
  lines.push(...(comments.length ? comments : [t("weekly.noComments")]));
  return lines.join("\n");
}

/** Email addresses for the "to" part of a mailto: link (the "@" left as it is, which every
 *  mail app reads; anything else unusual percent-encoded). */
function encodeTo(to) {
  return to.map((a) => encodeURIComponent(a).replace(/%40/g, "@")).join(",");
}

/**
 * A mailto: link that opens the phone's own mail app with the summary filled in: nothing is
 * sent by our server (no mail service, #172). Lines end with CRLF (RFC 6068). When the
 * link would pass `max` characters, whole lines are dropped from the end of the body and
 * `shortened` is added, so the link still opens.
 */
export function mailtoHref({ to, subject, body, shortened }, max = MAILTO_MAX) {
  const head = `mailto:${encodeTo(to)}?subject=${encodeURIComponent(subject)}&body=`;
  const enc = (lines) => encodeURIComponent(lines.join("\r\n"));
  let lines = body.split("\n");
  if ((head + enc(lines)).length <= max) return head + enc(lines);
  while (lines.length && (head + enc([...lines, "", shortened])).length > max) {
    lines = lines.slice(0, -1);
  }
  return head + enc([...lines, "", shortened]);
}
