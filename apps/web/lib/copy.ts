/**
 * Every user-facing string that describes a result goes through here (CLAUDE.md §1, §4).
 *
 * The wording is neutral: change can be up, down, or not detectable. `guard` rejects
 * the banned terms (kept in sync with pipeline/src/gta6fx/config/summaries.yaml by a
 * test) and throws outside production, so a bad string fails tests and dev renders.
 */

import type { AppStatus, Effect, Game, OffenseGroup, Verdict } from "@/lib/generated/types";
import { formatDate, formatInterval, formatPct } from "@/lib/format";

export const GAME_NAME = "GTA 6";

/** Plain-text game names only (no logos or trade dress, CLAUDE.md §1.7). */
export function gameName(game: Game): string {
  return game === "GTAV" ? "GTA V" : GAME_NAME;
}
export const PRODUCT_NAME = "GTA 6 Effect Tracker";
export const DISCLAIMER = "Not affiliated with Rockstar Games or Take-Two Interactive.";

export const BANNED_TERMS: readonly string[] = [
  "caused",
  "causes",
  "causing",
  "cause",
  "proves",
  "proved",
  "proof",
  "because of GTA",
  "because of the game",
  "due to GTA",
  "GTA 6 is making",
  "GTA V made",
  "is making people",
];

export class BannedCopyError extends Error {}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const BANNED_RE = BANNED_TERMS.map((t) => [t, new RegExp(`\\b${escapeRe(t)}\\b`, "i")] as const);

/** Banned terms found in `text` (case-insensitive, whole words). */
export function findBanned(text: string): string[] {
  return BANNED_RE.filter(([, re]) => re.test(text)).map(([t]) => t);
}

/** Returns `text`, or throws (dev/test) / logs (production) if it uses a banned term. */
export function guard(text: string): string {
  const hits = findBanned(text);
  if (hits.length) {
    const msg = `banned term(s) in copy: ${hits.join(", ")}: ${JSON.stringify(text)}`;
    if (process.env.NODE_ENV !== "production") throw new BannedCopyError(msg);
    console.warn(msg);
  }
  return text;
}

// ------------------------------------------------------------------ verdicts

const VERDICT_LABEL: Record<Verdict, string> = {
  increase: "Increase",
  decrease: "Decrease",
  no_detectable_change: "No detectable change",
  insufficient_data: "Insufficient data",
};

/** "No detectable change" (sentence case, for badges and table cells). */
export function verdictLabel(verdict: Verdict): string {
  return guard(VERDICT_LABEL[verdict]);
}

/** Longer description for tooltips and screen readers. */
export function verdictDescription(verdict: Verdict): string {
  const text: Record<Verdict, string> = {
    increase: "Estimated increase: the 95% interval is above zero and passes the placebo and multiple-comparison checks.",
    decrease: "Estimated decrease: the 95% interval is below zero and passes the placebo and multiple-comparison checks.",
    no_detectable_change: "No detectable change: the estimate does not pass all three checks (interval, placebo, multiple comparisons).",
    insufficient_data: "Insufficient data: not enough complete data to produce an estimate.",
  };
  return guard(text[verdict]);
}

export function methodsAgreementLabel(agree: boolean | null): string {
  if (agree === null) return guard("Methods not compared");
  return guard(agree ? "Methods agree" : "Methods disagree");
}

// ------------------------------------------------------------------ estimates

/** "−1.2% (95% interval −3.8% to +1.5%)", never a bare point estimate. */
export function estimateText(effect: Pick<Effect, "effect_pct" | "ci_low" | "ci_high" | "verdict">): string {
  if (effect.effect_pct === null || effect.ci_low === null || effect.ci_high === null) {
    return guard(verdictLabel(effect.verdict));
  }
  return guard(
    `${formatPct(effect.effect_pct)} (95% interval ${formatInterval(effect.ci_low, effect.ci_high)})`,
  );
}

/** "95% interval −3.8% to +1.5% · No detectable change" (the Dark Pricing Capsule line). */
export function intervalCapsuleText(effect: Pick<Effect, "ci_low" | "ci_high" | "verdict">): string {
  if (effect.ci_low === null || effect.ci_high === null) return guard(verdictLabel(effect.verdict));
  return guard(
    `95% interval ${formatInterval(effect.ci_low, effect.ci_high)} · ${verdictLabel(effect.verdict)}`,
  );
}

export function dataThroughText(iso: string): string {
  return guard(`Data through ${formatDate(iso)}`);
}

export function updatedText(iso: string): string {
  return guard(`Updated ${formatDate(iso)}`);
}

// ------------------------------------------------------------------ app status

export function statusLabel(status: AppStatus): string {
  const text: Record<AppStatus, string> = {
    pre_launch: "Before launch",
    collecting: "Collecting data",
    estimating: "Estimating",
  };
  return guard(text[status]);
}

/** "Day 9 of 28" (collecting headline). */
export function dayCounterText(days: number, minDays: number): string {
  return guard(`Day ${days} of ${minDays}`);
}

export function collectingStatement(minDays: number): string {
  return guard(
    `Collecting post-launch data. Estimates appear after ${minDays} complete days.`,
  );
}

export function headlineStatement(nCities: number, game: Game = "GTA6"): string {
  return guard(
    `Estimated change in reported crime across ${nCities} US cities since ${gameName(game)} launched.`,
  );
}

// ------------------------------------------------------------------ pre-launch countdown

/** "4 days" / "1 day" / "Launch day" for the pre-launch display number. */
export function countdownText(daysToLaunch: number): string {
  if (daysToLaunch <= 0) return guard("Launch day");
  return guard(`${daysToLaunch} ${daysToLaunch === 1 ? "day" : "days"}`);
}

/** "until GTA 6 launches on Nov 19, 2026 (as of Nov 15, 2026)." */
export function countdownStatement(launchIso: string, asOfIso: string): string {
  return guard(`until ${GAME_NAME} launches on ${formatDate(launchIso)} (as of ${formatDate(asOfIso)}).`);
}

export function summarySourceNote(source: "ai" | "template"): string {
  return guard(source === "ai" ? "AI summary" : "Auto summary");
}

// ------------------------------------------------------------------ map

export function exposureLegendTitle(window: "pre" | "post", game: Game = "GTA6"): string {
  const name = gameName(game);
  return guard(
    window === "pre"
      ? `${name} search interest by state, 8 weeks before launch (Google Trends, 0–100)`
      : `${name} search interest by state since launch (Google Trends, 0–100)`,
  );
}

export const NO_EXPOSURE_DATA = "No data";
export const NOT_YET_ESTIMATED = "Not yet estimated";
export const STALE_DATA = "Stale data";
export const STALE_NOTE = "Stale data, excluded from the national estimate";

/** Screen-reader summary of the map figure (PRD §7.3). */
export function mapSummary(
  nCities: number,
  window: "pre" | "post",
  status: AppStatus,
  game: Game = "GTA6",
): string {
  const dots =
    status === "estimating"
      ? "Dots mark cities, sized by population and colored by verdict: blue for an estimated decrease, grey for no detectable change, yellow for an estimated increase."
      : "Dots mark cities, sized by population. Verdicts appear once estimates are available.";
  return guard(
    `Map of US states shaded by ${gameName(game)} search interest (${window === "pre" ? "pre-launch window" : "since launch"}), lighter meaning higher interest. ${dots} ${nCities} cities are shown; use "View as table" for the same data as text.`,
  );
}

// ------------------------------------------------------------------ charts and panels

export const LAG_BUFFER_LABEL = "Incomplete recent data";
export const EARLY_LOOK_LABEL = "Early look, not an estimate";
export const SERIES_UNAVAILABLE = "This series is not published yet.";

export function launchMarkerLabel(game: Game): string {
  return guard(`${gameName(game)} launch`);
}

/** Describes what the counterfactual chart draws; deliberately no numbers (no bare estimates). */
export function counterfactualSummary(input: {
  firstIso: string;
  lastIso: string;
  launchIso: string;
  game: Game;
  lagDays: number;
  hasPost: boolean;
}): string {
  const lag = input.lagDays > 0 ? ` The last ${input.lagDays} days are incomplete because reports are still being filed.` : "";
  const launch = input.hasPost
    ? ` The ${gameName(input.game)} launch on ${formatDate(input.launchIso)} is marked.`
    : ` ${gameName(input.game)} launches on ${formatDate(input.launchIso)}, after the last day shown.`;
  return guard(
    `Line chart of daily reported incidents from ${formatDate(input.firstIso)} to ${formatDate(input.lastIso)}: observed counts (solid line) against the modeled counterfactual mean (dashed line) and its 95% interval (shaded band).${launch}${lag} A data table with every day follows.`,
  );
}

export function didStatement(game: Game): string {
  return guard(
    `Estimated change in reported crime associated with one standard deviation higher state-level ${gameName(game)} search interest.`,
  );
}

/** Plain-English reading of the event-study pre-trend test (PRD §5.4). */
export function pretrendNote(p: number): string {
  const shown = p < 0.001 ? "<0.001" : p < 0.1 ? p.toFixed(3) : p.toFixed(2);
  return guard(
    p >= 0.05
      ? `Pre-trend test p = ${shown}: no evidence that higher- and lower-interest states were already drifting apart before launch.`
      : `Pre-trend test p = ${shown}: higher- and lower-interest states were already drifting apart before launch, so treat this estimate with caution.`,
  );
}

export function didInsufficientNote(nStates: number): string {
  return guard(
    `Not enough states to estimate: ${nStates} states have both search-interest data and an included city, and the model needs at least 8.`,
  );
}

export function placeboStatement(nPlacebos: number, placeboP: number | null): string {
  const base = `The same model was re-run on ${nPlacebos} placebo launch dates when no game launched.`;
  if (placeboP === null) return guard(base);
  return guard(
    `${base} ${Math.round(placeboP * 100)}% of them showed a change at least as large as the estimate for the real launch (placebo p = ${placeboP < 0.1 ? placeboP.toFixed(3) : placeboP.toFixed(2)}).`,
  );
}

export function falsePositiveStatement(fpr: number): string {
  return guard(
    `Model A flagged a change on ${Math.round(fpr * 100)}% of placebo dates (its empirical false-positive rate).`,
  );
}

export function notYetEstimatedPanel(minDays: number): string {
  return guard(`Appears once estimates are available, after ${minDays} complete days of post-launch data.`);
}

// ------------------------------------------------------------------ offense groups

const OFFENSE_LABEL: Record<OffenseGroup, string> = {
  homicide: "Homicide",
  aggravated_assault: "Aggravated assault",
  robbery: "Robbery",
  burglary: "Burglary",
  larceny_theft: "Larceny-theft",
  motor_vehicle_theft: "Motor vehicle theft",
  violent_total: "Violent crime (total)",
  property_total: "Property crime (total)",
  all_total: "All reported crime",
};

export function offenseLabel(offense: OffenseGroup): string {
  return guard(OFFENSE_LABEL[offense]);
}

/** Display order: the six base groups, then the two aggregates (PRD §4.2). */
export const OFFENSE_ORDER: readonly OffenseGroup[] = [
  "homicide",
  "aggravated_assault",
  "robbery",
  "burglary",
  "larceny_theft",
  "motor_vehicle_theft",
  "violent_total",
  "property_total",
];
