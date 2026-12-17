// Night mode: at night the app is shown in dim red and amber (styles.css,
// :root[data-theme="night"]), so a look at the phone in a dark room is gentle on the eyes.
// Plain functions with no imports and no page access, so the node tests can run them
// (tests/js/night_mode.test.cjs); app.js reads the clock and the saved choice and sets the page.
//
// "Night" is by the phone's own clock: a web page can't read the night hours set in the
// phone's settings, so the hours are fixed here.

/** The night starts at this hour (20:00)... */
export const NIGHT_START_H = 20;
/** ...and ends at this one (06:00, which is day again). */
export const NIGHT_END_H = 6;

/** The choices in Account: by the clock, always the night look, never. */
export const MODES = ["auto", "on", "off"];

/** The saved choice as one of MODES; nothing saved, or anything else, is "auto". */
export function normalMode(mode) {
  return MODES.includes(mode) ? mode : "auto";
}

/** Is `hour` (0-23, the phone's clock) in the night? From `start` up to, not including,
 *  `end`; the night may cross midnight (20 to 6) or not (1 to 5). */
export function isNight(hour, start = NIGHT_START_H, end = NIGHT_END_H) {
  return start <= end ? hour >= start && hour < end : hour >= start || hour < end;
}

/** The look to show: "night" or "day", for the saved choice and the hour on the clock. */
export function themeFor(mode, hour) {
  const m = normalMode(mode);
  if (m === "auto") return isNight(hour) ? "night" : "day";
  return m === "on" ? "night" : "day";
}
