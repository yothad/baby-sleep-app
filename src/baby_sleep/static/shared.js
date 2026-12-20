// Small helpers that both app.js and trends.js use (#129: each was written out in both files).
// Plain functions with no imports and no page access, so the node tests can run them
// (tests/js/shared.test.cjs). app.js imports this file when the app starts; trends.js, which
// loads only when the Trends screen opens, imports it too and gets the same copy.

/** A sleep day ("2026-12-04") as a Date at 12:00 UTC that day. Formatted with
 *  timeZone "UTC", it prints that same date on any phone, whatever the phone's own zone; and
 *  noon is far from midnight, so adding or taking whole days never lands on the wrong date. */
export function noonUtc(date) {
  return new Date(`${date}T12:00:00Z`);
}

/** The "typical" line under a number: "7-day median: …" or "7-day mean: …", by the
 *  mean / median switch. `t` is the app's translate function (i18n.js's t); `days` is the
 *  window's length and `value` the formatted number. */
export function typicalLine(t, center, days, value) {
  return t(center === "mean" ? "card.typicalMean" : "card.typicalMedian", { days, value });
}
