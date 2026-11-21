/**
 * Number and date formatting for every estimate on the site (CLAUDE.md §4).
 *
 * - Signed percent with a true minus sign "−" (U+2212), one decimal: "−1.2%", "+1.5%", "0.0%".
 * - Intervals: "−3.8% to +1.5%".
 * - Dates: "Dec 14, 2026", from ISO dates, never shifted by the viewer's time zone.
 */

export const MINUS = "−";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "+1.5%" / "−3.8%" / "0.0%" (anything that rounds to zero has no sign). */
export function formatPct(value: number, decimals = 1): string {
  if (!Number.isFinite(value)) throw new RangeError(`not a finite number: ${value}`);
  const text = Math.abs(value).toFixed(decimals);
  if (Number(text) === 0) return `${text}%`;
  return `${value < 0 ? MINUS : "+"}${text}%`;
}

/** "−3.8% to +1.5%" */
export function formatInterval(low: number, high: number, decimals = 1): string {
  return `${formatPct(low, decimals)} to ${formatPct(high, decimals)}`;
}

/** Parse "YYYY-MM-DD" as a calendar date (no time zone). */
export function parseIsoDate(iso: string): { year: number; month: number; day: number } {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) throw new RangeError(`not an ISO date: ${iso}`);
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (month < 1 || month > 12 || day < 1 || day > 31) throw new RangeError(`bad date: ${iso}`);
  return { year, month, day };
}

/** "Dec 14, 2026" */
export function formatDate(iso: string): string {
  const { year, month, day } = parseIsoDate(iso);
  return `${MONTHS[month - 1]} ${day}, ${year}`;
}

/** "Dec 22, 2026, 09:00 UTC" for run timestamps. */
export function formatDateTimeUtc(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) throw new RangeError(`not a timestamp: ${iso}`);
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}, ${hh}:${mm} UTC`;
}

/** "2,664,452" */
export function formatInteger(value: number): string {
  return Math.round(value).toLocaleString("en-US");
}

/** p- and q-values: "0.41", "0.049", "<0.001". */
export function formatProbability(p: number): string {
  if (p < 0 || p > 1 || !Number.isFinite(p)) throw new RangeError(`not a probability: ${p}`);
  if (p < 0.001) return "<0.001";
  return p < 0.1 ? p.toFixed(3) : p.toFixed(2);
}

/** Whole days between two ISO dates (b - a). */
export function daysBetween(a: string, b: string): number {
  const toUtc = (iso: string) => {
    const { year, month, day } = parseIsoDate(iso);
    return Date.UTC(year, month - 1, day);
  };
  return Math.round((toUtc(b) - toUtc(a)) / 86_400_000);
}
