/**
 * Every user-facing string that describes a result goes through here (CLAUDE.md §1, §4).
 *
 * The wording is neutral: change can be up, down, or not detectable. `guard` rejects
 * the banned terms (kept in sync with pipeline/src/gta6fx/config/summaries.yaml by a
 * test) and throws outside production, so a bad string fails tests and dev renders.
 */

import type { AppStatus, Effect, Verdict } from "@/lib/generated/types";
import { formatDate, formatInterval, formatPct } from "@/lib/format";

export const GAME_NAME = "GTA 6";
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

export function headlineStatement(nCities: number): string {
  return guard(
    `Estimated change in reported crime across ${nCities} US cities since ${GAME_NAME} launched.`,
  );
}
