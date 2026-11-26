import type { ReactNode } from "react";

/**
 * Hover tooltip for charts: positioned in container pixels, flips to stay inside the chart.
 * Same surface as the map tooltip (Graphite, 1px keyline, 10px radius).
 */
export function ChartTooltip({
  x,
  y,
  width,
  children,
}: {
  x: number;
  y: number;
  width: number;
  children: ReactNode;
}) {
  const tx = x < width * 0.25 ? "8px" : x > width * 0.75 ? "calc(-100% - 8px)" : "-50%";
  const ty = tx === "-50%" ? "calc(-100% - 12px)" : "-50%";
  return (
    <div
      role="presentation"
      data-testid="chart-tooltip"
      className="pointer-events-none absolute z-10 flex w-max max-w-[240px] flex-col gap-2 rounded-links bg-graphite px-12 py-8 text-body text-porcelain shadow-subtle"
      style={{ left: x, top: y, transform: `translate(${tx}, ${ty})` }}
    >
      {children}
    </div>
  );
}

/**
 * Plain table that only screen readers see: every chart's text alternative (PRD §7.3).
 * The sr-only clip sits on a wrapper div: a <table> ignores `width: 1px` and would widen
 * the page on phones.
 */
export function SrTable({
  caption,
  head,
  rows,
}: {
  caption: string;
  head: string[];
  rows: (string | number)[][];
}) {
  return (
    <div className="sr-only">
      <table>
        <caption>{caption}</caption>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) =>
                j === 0 ? (
                  <th key={j} scope="row">
                    {c}
                  </th>
                ) : (
                  <td key={j}>{c}</td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
