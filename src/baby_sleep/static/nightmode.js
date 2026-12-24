// Night mode: at night the app is shown in dim red and amber (styles.css,
// :root[data-theme="night"]), so a look at the phone in a dark room is gentle on the eyes.
// Plain functions with no imports and no page access, so the node tests can run them
// (tests/js/night_mode.test.cjs); app.js reads the clock and the saved choice and sets the page.
//
// "Night" is the baby's night: the same window the sleep numbers use (19:00 to 07:00,
// NIGHT_START / NIGHT_END in tuning.py; a test checks the two agree), on the baby's clock, so a
// parent travelling, or a consultant in another timezone, sees the baby's night.

/** The baby's night starts at this hour (19:00)... */
export const NIGHT_START_H = 19;
/** ...and ends at this one (07:00, which is day again). */
export const NIGHT_END_H = 7;

/** The choices in Account: by the clock, always the night look, never. */
export const MODES = ["auto", "on", "off"];

/** The saved choice as one of MODES; nothing saved, or anything else, is "auto". */
export function normalMode(mode) {
  return MODES.includes(mode) ? mode : "auto";
}

/** The hour (0-23) of `date` on the clock of `timeZone` (the baby's, e.g. "Asia/Jerusalem").
 *  No timezone, or one this phone doesn't know: the phone's own clock. */
export function hourIn(date, timeZone) {
  if (!timeZone) return date.getHours();
  try {
    const h = new Intl.DateTimeFormat("en-GB", { timeZone, hour: "2-digit", hourCycle: "h23" }).format(date);
    return Number(h) % 24;
  } catch {
    return date.getHours();
  }
}

/** Is `hour` (0-23, the baby's clock) in the night? From `start` up to, not including,
 *  `end`; the night may cross midnight (19 to 7) or not (1 to 5). */
export function isNight(hour, start = NIGHT_START_H, end = NIGHT_END_H) {
  return start <= end ? hour >= start && hour < end : hour >= start || hour < end;
}

/** The look to show: "night" or "day", for the saved choice and the hour on the clock. */
export function themeFor(mode, hour) {
  const m = normalMode(mode);
  if (m === "auto") return isNight(hour) ? "night" : "day";
  return m === "on" ? "night" : "day";
}
