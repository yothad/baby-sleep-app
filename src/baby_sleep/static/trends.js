// Trends screen (#33): turns GET /stats?days=7|14|30 and GET /stats/typical into Plotly
// figures. Plain functions with no imports and no page access, so the node tests can run
// them (tests/js/trends.test.cjs); app.js passes in the translation and formatting helpers.
//
// Every number comes from the API (sleepstats, docs/SLEEP_METRICS.md): the daily rows, the
// window's complete-day count, and the mean and the median from `centers`. Nothing here
// averages or sums: it only places the numbers on charts. The one conversion is a clock
// time to "minutes after a cut" for the y axis, on the same circles the server averages on
// (§7: bedtimes from noon, morning times from midnight), so 23:50 and 00:10 sit next to
// each other instead of a day apart.

/** Where the bedtime circle starts (hours): bedtimes are counted from noon (§7). */
export const BEDTIME_CUT_H = 12;
/** Where the morning circle starts (hours): wake times are counted from midnight (§7). */
export const MORNING_CUT_H = 0;

// Colours. Night and naps were checked as a pair against the card background (#1f1c2e)
// for colour-blind separation and contrast; night is the app's --sleep blue. These are the
// day values; the trends screen passes the page's current ones (styles.css) as opts.colors.
export const COLORS = {
  night: "#5b6cff",
  naps: "#c9923f",
  center: "#ece9f5", // --text: the mean / median line
  band: "rgba(154, 148, 179, 0.18)", // --muted, faint: the typical range
  grid: "#34304a", // --line
  axis: "#9a94b3", // --muted
  surface: "#1f1c2e", // --surface: the ring around a dot
  surface2: "#2a2640", // --surface-2: the box of a touched value
};

/** Every sleep day from `start` to `end` ("YYYY-MM-DD", both included), oldest first. */
export function windowDates(start, end) {
  const out = [];
  const d = new Date(`${start}T12:00:00Z`);
  const last = new Date(`${end}T12:00:00Z`);
  while (d <= last) {
    out.push(d.toISOString().slice(0, 10));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  return out;
}

/** "19:42:00" -> minutes after `cutH` o'clock on a 24-hour circle (0..1439), or null. */
export function clockMin(hms, cutH) {
  if (hms == null) return null;
  const [h, m] = hms.split(":").map(Number);
  return (((h - cutH) * 60 + m) % 1440 + 1440) % 1440;
}

/** Minutes after `cutH` -> "HH:MM:00", the API's clock-time format (for fmtHm). */
export function minClock(min, cutH) {
  const total = ((Math.round(min) + cutH * 60) % 1440 + 1440) % 1440;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(Math.floor(total / 60))}:${pad(total % 60)}:00`;
}

/** Which days get a label under the x axis: every day for a week, every 2nd day for two
 *  weeks, and one a week for 30 days (five "8 Dec" labels fit at 360 px; six touched),
 *  always ending with the newest day (the one parents look for). */
export function tickDates(dates) {
  const step = dates.length <= 7 ? 1 : dates.length <= 14 ? 2 : 7;
  return dates.filter((_, i) => (dates.length - 1 - i) % step === 0);
}

/** Round, even ticks for a y axis of minutes: about four of them, at a step from `steps`. */
function niceTicks(lo, hi, steps) {
  const step = steps.find((s) => (hi - lo) / s <= 5) ?? steps[steps.length - 1];
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

/** [lo, hi] covering every value given (nulls skipped) plus `pad` on each side. */
function span(values, pad, fallback) {
  const v = values.filter((x) => x != null);
  if (!v.length) return fallback;
  return [Math.min(...v) - pad, Math.max(...v) + pad];
}

/**
 * Build the trends screen's charts.
 *
 * @param stats   GET /stats?days=N (summary, centers, daily).
 * @param typical The `range` of GET /stats/typical, or null (not shown / no birth date).
 * @param opts    { center: "mean" | "median", minComplete, translate, fmtDur, fmtHm, fmtNum, fmtTick }
 *                fmtTick("YYYY-MM-DD", days) labels a day under the x axis of a
 *                `days`-day window; days = 0 asks for the full label (in the tap-up box).
 * @returns null when there is no completed night yet; otherwise
 *          { complete, days, enough, faded, charts: [{ key, title, center, band, data, layout }] }.
 *          `enough`: at least `minComplete` complete days, so a mean / median is shown;
 *          below that the screen says "n of N days complete" instead (shared dashboard rule).
 *          `faded`: some logged day is incomplete, so it is drawn faded.
 */
export function buildTrends(stats, typical, opts) {
  // The day colours, or the page's own (opts.colors, from the CSS variables: red at night).
  const colors = { ...COLORS, ...(opts.colors || {}) };
  const { summary, centers, daily } = stats;
  if (!summary) return null;
  const { center, minComplete, translate: t, fmtDur, fmtHm, fmtNum, fmtTick } = opts;
  const dates = windowDates(summary.start, summary.end);
  const byDate = new Map(daily.map((r) => [r.date, r]));
  const rows = dates.map((d) => byDate.get(d) ?? null);
  const enough = summary.complete_days >= minComplete;
  // An incomplete day (a night or a morning missing) is drawn faded: it isn't in the
  // averages (SLEEP_METRICS §5), and its bars may be short only because of a gap in the log.
  const opacity = rows.map((r) => (r?.complete ? 1 : 0.4));
  const ticks = tickDates(dates);
  const centerOf = (key) => (enough ? centers?.[key]?.[center] ?? null : null);
  const centerLabel = (value) =>
    t(center === "mean" ? "card.typicalMean" : "card.typicalMedian", { days: summary.days, value });
  const pick = (key) => rows.map((r) => r?.[key] ?? null);

  const xaxis = {
    type: "category",
    categoryarray: dates,
    tickvals: ticks,
    ticktext: ticks.map((d) => fmtTick(d, summary.days)),
    fixedrange: true, // no zoom or pan: a swipe scrolls the page
    tickfont: { size: 10 },
    // Always level: Plotly tilts labels it thinks are crowded, which at 360 px happened on
    // the 30-day charts even though six short dates fit.
    tickangle: 0,
    showgrid: false,
    linecolor: colors.grid,
  };
  const baseLayout = (yaxis, extra = {}) => ({
    height: 180,
    // The right margin leaves room for the newest day's label ("8 Dec"), centred under
    // the last bar, so it doesn't touch the card's edge (QA note C).
    margin: { l: 46, r: 18, t: 6, b: 26 },
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: colors.axis, size: 11, family: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif" },
    showlegend: false,
    dragmode: false,
    hovermode: "closest",
    hoverlabel: { bgcolor: colors.surface2, bordercolor: colors.grid, font: { color: colors.center } },
    bargap: 0.35,
    xaxis,
    yaxis: { fixedrange: true, gridcolor: colors.grid, zeroline: false, tickfont: { size: 10 }, ...yaxis },
    shapes: [],
    ...extra,
  });
  /** A dashed line across the chart at `y` (the mean or the median). */
  const centerLine = (y) => ({
    type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: y, y1: y,
    line: { color: colors.center, width: 1.5, dash: "dash" },
  });
  /** A faint band from `y0` to `y1` behind the data (the typical range for the age). */
  const bandRect = (y0, y1) => ({
    type: "rect", xref: "paper", x0: 0, x1: 1, yref: "y", y0, y1,
    fillcolor: colors.band, line: { width: 0 }, layer: "below",
  });
  const ageText = typical
    ? t("trends.age", { from: typical.min_months, to: typical.max_months - 1 })
    : "";
  const charts = [];

  // ---- 1. Sleep per day: night + naps, stacked ----
  {
    const night = pick("night_sleep_min");
    // Naps only on days with a row: no row means nothing logged, not "no naps".
    const naps = rows.map((r) => (r ? r.nap_min_total : null));
    const total = centerOf("total_sleep_min");
    const band = typical ? [typical.total_sleep_min.min, typical.total_sleep_min.max] : null;
    const [, hi] = span([...night.map((n, i) => (n ?? 0) + (naps[i] ?? 0)), total, ...(band ?? [])], 0, [0, 720]);
    const top = Math.max(hi, 60) * 1.08;
    const tickvals = niceTicks(0, top, [60, 120, 180, 240]);
    const layout = baseLayout(
      { range: [0, top], tickvals, ticktext: tickvals.map((v) => t("trends.hours", { h: v / 60 })) },
      { barmode: "stack", showlegend: true, legend: { orientation: "h", traceorder: "normal", x: 0, y: 1.02, yanchor: "bottom", font: { size: 11 } }, margin: { l: 46, r: 18, t: 26, b: 26 } },
    );
    if (band) layout.shapes.push(bandRect(band[0], band[1]));
    if (total != null) layout.shapes.push(centerLine(total));
    const bar = (name, y, color) => ({
      type: "bar", name, x: dates, y,
      marker: { color, opacity },
      customdata: y.map((v, i) => [fmtTick(dates[i], 0), v == null ? "–" : fmtDur(v)]),
      hovertemplate: `%{customdata[0]}<br>${name}: %{customdata[1]}<extra></extra>`,
    });
    charts.push({
      key: "sleep",
      title: t("trends.sleepTitle"),
      center: total == null ? "" : centerLabel(t("trends.totalValue", { dur: fmtDur(total) })),
      band: band ? t("trends.band", { age: ageText, from: fmtDur(band[0]), to: fmtDur(band[1]), evidence: t(`trends.evidence.${typical.total_sleep_evidence}`) }) : "",
      data: [bar(t("trends.night"), night, colors.night), bar(t("trends.naps"), naps, colors.naps)],
      layout,
    });
  }

  // ---- 2 and 3. Bedtime and wake-up time: one dot per night ----
  const clockChart = (key, field, centerKey, cutH, color, band) => {
    const y = pick(field).map((v) => clockMin(v, cutH));
    const c = centerOf(centerKey);
    const cy = clockMin(c, cutH);
    const by = band ? band.map((v) => clockMin(v, cutH)) : null;
    const [lo, hi] = span([...y, cy, ...(by ?? [])], 20, null) ?? [cutH === BEDTIME_CUT_H ? 360 : 300, cutH === BEDTIME_CUT_H ? 540 : 480];
    const tickvals = niceTicks(lo, hi, [30, 60, 120, 180]);
    const layout = baseLayout({ range: [lo, hi], tickvals, ticktext: tickvals.map((v) => fmtHm(minClock(v, cutH))) });
    if (by) layout.shapes.push(bandRect(by[0], by[1]));
    if (cy != null) layout.shapes.push(centerLine(cy));
    const times = pick(field);
    return {
      key,
      title: t(`trends.${key}Title`),
      center: c == null ? "" : centerLabel(fmtHm(c)),
      band: band ? t("trends.band", { age: ageText, from: fmtHm(band[0]), to: fmtHm(band[1]), evidence: t(`trends.evidence.${typical.schedule_evidence}`) }) : "",
      data: [{
        type: "scatter", mode: "markers", x: dates, y,
        marker: { color, size: 9, opacity, line: { color: colors.surface, width: 2 } },
        customdata: times.map((v, i) => [fmtTick(dates[i], 0), v == null ? "–" : fmtHm(v)]),
        hovertemplate: "%{customdata[0]}: %{customdata[1]}<extra></extra>",
      }],
      layout,
    };
  };
  charts.push(clockChart("bedtime", "bedtime", "bedtime", BEDTIME_CUT_H, colors.night,
    typical ? [typical.bedtime_from, typical.bedtime_to] : null));
  // No typical range for wake-up time: the age bands don't have one.
  charts.push(clockChart("wake", "wake_time", "wake_time", MORNING_CUT_H, colors.naps, null));

  // ---- 4. Wakings per night ----
  {
    const y = pick("night_wakings");
    const c = centerOf("night_wakings");
    const [, hi] = span([...y, c], 0, [0, 3]);
    const top = Math.max(hi, 3) + 0.5;
    const tickvals = niceTicks(0, top, [1, 2, 5]);
    const layout = baseLayout({ range: [0, top], tickvals, ticktext: tickvals.map(String) });
    if (c != null) layout.shapes.push(centerLine(c));
    charts.push({
      key: "wakings",
      title: t("trends.wakingsTitle"),
      center: c == null ? "" : centerLabel(fmtNum(c)),
      band: "",
      data: [
        {
          type: "bar", x: dates, y, marker: { color: colors.night, opacity },
          customdata: y.map((v, i) => [fmtTick(dates[i], 0), v == null ? "–" : fmtNum(v)]),
          hovertemplate: "%{customdata[0]}: %{customdata[1]}<extra></extra>",
        },
        // A night with no wakings has a bar of height 0, which looks like a day with no
        // night logged. Write a "0" on those nights so the two look different (QA note C).
        {
          type: "scatter", mode: "text", x: dates, y: y.map((v) => (v === 0 ? 0 : null)),
          text: y.map((v) => (v === 0 ? fmtNum(0) : "")), textposition: "top center",
          textfont: { color: colors.axis, size: 11 }, hoverinfo: "skip", cliponaxis: false,
        },
      ],
      layout,
    });
  }

  // True when some logged day is drawn faded (incomplete), so the screen can say what the
  // fading means instead of leaving it to colour alone. Days with nothing logged draw nothing.
  const faded = rows.some((r) => r && !r.complete);
  return { complete: summary.complete_days, days: summary.days, enough, faded, charts };
}
