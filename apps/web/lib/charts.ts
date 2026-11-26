/**
 * Pure chart helpers shared by components/charts (no React): date parsing, tick choice,
 * count formatting, nearest-point lookup, and series summaries for tables and tooltips.
 */

import type { SeriesPoint } from "@/lib/generated/types";
import { parseIsoDate } from "@/lib/format";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "YYYY-MM-DD" → UTC midnight Date (calendar date, never shifted by the viewer's zone). */
export function dayToDate(iso: string): Date {
  const { year, month, day } = parseIsoDate(iso);
  return new Date(Date.UTC(year, month - 1, day));
}

/** First-of-month ticks inside [start, end]; thinned to at most `max` ticks. */
export function monthTicks(start: Date, end: Date, max: number): Date[] {
  const ticks: Date[] = [];
  let d = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + (start.getUTCDate() > 1 ? 1 : 0), 1));
  while (d <= end) {
    ticks.push(d);
    d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
  }
  if (ticks.length <= max || max < 1) return ticks;
  const step = Math.ceil(ticks.length / max);
  return ticks.filter((_, i) => i % step === 0);
}

/** "Sep" for most ticks, "Jan 2027" when the year changes (and on the first tick). */
export function monthTickLabel(d: Date, i: number, all: Date[]): string {
  const prev = all[i - 1];
  const showYear = i === 0 || d.getUTCMonth() === 0 || (prev && prev.getUTCFullYear() !== d.getUTCFullYear());
  return showYear ? `${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}` : MONTHS[d.getUTCMonth()];
}

/** Axis counts: in full under 10,000, compact above ("12K"). */
export function formatCount(n: number): string {
  if (Math.abs(n) >= 10_000) {
    const k = n / 1000;
    return `${Number.isInteger(k) ? k : k.toFixed(1)}K`;
  }
  return Math.round(n).toLocaleString("en-US");
}

/** Tick count that keeps labels apart at a given plot width. */
export function tickCount(width: number, minSpacing = 90): number {
  return Math.max(2, Math.floor(width / minSpacing));
}

/** Index of the item whose x is nearest to `x` (xs sorted ascending). -1 for empty input. */
export function nearestIndex(xs: readonly number[], x: number): number {
  if (xs.length === 0) return -1;
  let lo = 0;
  let hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] < x) lo = mid;
    else hi = mid;
  }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

export interface SeriesShape {
  usable: boolean;
  points: SeriesPoint[];
  postCount: number;
  lagCount: number;
  first: string | null;
  last: string | null;
  lagStart: string | null;
}

/** A series needs at least two days to draw a line; anything less renders the empty state. */
export function seriesShape(series: readonly SeriesPoint[] | null | undefined): SeriesShape {
  const points = series ? [...series] : [];
  const lag = points.filter((p) => p.is_lag_buffer);
  return {
    usable: points.length >= 2,
    points,
    postCount: points.filter((p) => p.is_post).length,
    lagCount: lag.length,
    first: points[0]?.date ?? null,
    last: points.at(-1)?.date ?? null,
    lagStart: lag[0]?.date ?? null,
  };
}

/** Mean daily observed count over the pre-launch, complete days (baseline tile). */
export function preLaunchAverage(series: readonly SeriesPoint[] | null | undefined): number | null {
  const pre = (series ?? []).filter((p) => !p.is_post && !p.is_lag_buffer);
  if (pre.length === 0) return null;
  return pre.reduce((s, p) => s + p.observed, 0) / pre.length;
}
