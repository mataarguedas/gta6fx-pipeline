"use client";

import { scaleLinear } from "@visx/scale";
import { useId, useState } from "react";

import type { PlaceboBin } from "@/lib/generated/types";
import { tickCount } from "@/lib/charts";
import { formatPct } from "@/lib/format";

import { ChartTooltip, SrTable } from "./ChartTooltip";
import { FIT, useChartWidth } from "./useChartWidth";

const HEIGHT = 240;
const M = { top: 32, right: 16, bottom: 36, left: 40 };

/**
 * Distribution of Model A "effects" on placebo launch dates (PRD §5.5), with the real
 * launch's estimate marked. One series, one color; bars capped at 24px with air between.
 */
export function PlaceboHistogram({ bins, realEffect }: { bins: PlaceboBin[]; realEffect: number | null }) {
  const [ref, width] = useChartWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId();
  const sorted = [...bins].sort((a, b) => a.bin_low - b.bin_low);
  const lo = Math.min(sorted[0]?.bin_low ?? -1, realEffect ?? 0);
  const hi = Math.max(sorted.at(-1)?.bin_high ?? 1, realEffect ?? 0);
  const innerW = Math.max(120, width - M.left - M.right);
  const innerH = HEIGHT - M.top - M.bottom;
  const x = scaleLinear({ domain: [lo, hi], range: [M.left, M.left + innerW] });
  const maxN = Math.max(1, ...sorted.map((b) => b.n));
  const y = scaleLinear({ domain: [0, maxN], range: [M.top + innerH, M.top], nice: true });
  const ticksY = y.ticks(Math.min(4, tickCount(innerH, 40))).filter(Number.isInteger);
  const ticksX = x.ticks(tickCount(innerW, 70));
  const total = sorted.reduce((s, b) => s + b.n, 0);
  const hb = hover === null ? null : sorted[hover];
  const summary = `Histogram of ${total} placebo estimates, from ${formatPct(lo, 0)} to ${formatPct(hi, 0)}.${
    realEffect === null ? "" : ` The estimate for the real launch, ${formatPct(realEffect)}, is marked.`
  }`;

  return (
    <figure className="m-0" data-chart="placebo" aria-describedby={`${uid}-desc`}>
      <p id={`${uid}-desc`} className="sr-only">
        {summary}
      </p>
      <div ref={ref} className="relative w-full" style={{ height: HEIGHT }}>
        <svg width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} style={FIT} role="img" aria-label={summary} className="block overflow-visible">
          {ticksY.map((t) => (
            <g key={t}>
              <line x1={M.left} x2={M.left + innerW} y1={y(t)} y2={y(t)} className="stroke-steel" strokeWidth={1} />
              <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-porcelain/70 text-[12px] tabular-nums">
                {t}
              </text>
            </g>
          ))}
          {ticksX.map((t) => (
            <text key={t} x={x(t)} y={HEIGHT - 16} textAnchor="middle" className="fill-porcelain/70 text-[12px] tabular-nums">
              {formatPct(t, 0)}
            </text>
          ))}
          <text x={M.left + innerW / 2} y={HEIGHT - 2} textAnchor="middle" className="fill-porcelain/70 text-[12px]">
            Estimated change on placebo dates
          </text>
          {sorted.map((b, i) => {
            const slot = x(b.bin_high) - x(b.bin_low);
            const w = Math.max(2, Math.min(24, slot - 2));
            const cx = (x(b.bin_low) + x(b.bin_high)) / 2;
            const h = y(0) - y(b.n);
            return (
              <g
                key={b.bin_low}
                data-bin={b.bin_low}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover((v) => (v === i ? null : v))}
              >
                <rect x={cx - slot / 2} y={M.top} width={slot} height={innerH} fill="transparent" />
                {b.n > 0 ? (
                  <path
                    // 4px rounded data end, square at the baseline.
                    d={roundedTop(cx - w / 2, y(b.n), w, h, Math.min(4, h, w / 2))}
                    className={hover === i ? "fill-porcelain/70" : "fill-slate"}
                  />
                ) : null}
              </g>
            );
          })}
          {realEffect !== null ? (
            <g data-testid="real-effect" pointerEvents="none">
              <line x1={x(realEffect)} x2={x(realEffect)} y1={M.top - 4} y2={M.top + innerH} className="stroke-porcelain" strokeWidth={2} />
              <text
                x={x(realEffect)}
                y={M.top - 12}
                textAnchor={x(realEffect) > M.left + innerW * 0.7 ? "end" : x(realEffect) < M.left + innerW * 0.3 ? "start" : "middle"}
                className="fill-porcelain text-[12px]"
              >
                This launch: {formatPct(realEffect)}
              </text>
            </g>
          ) : null}
        </svg>
        {hb ? (
          <ChartTooltip x={(x(hb.bin_low) + x(hb.bin_high)) / 2} y={y(hb.n)} width={width}>
            <span className="text-body-strong">
              {formatPct(hb.bin_low, 0)} to {formatPct(hb.bin_high, 0)}
            </span>
            <span>
              {hb.n} placebo {hb.n === 1 ? "date" : "dates"}
            </span>
          </ChartTooltip>
        ) : null}
      </div>
      <SrTable
        caption="Placebo estimates by range"
        head={["Range", "Placebo dates"]}
        rows={sorted.map((b) => [`${formatPct(b.bin_low, 0)} to ${formatPct(b.bin_high, 0)}`, b.n])}
      />
    </figure>
  );
}

function roundedTop(x: number, y: number, w: number, h: number, r: number): string {
  if (h <= 0) return "";
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}
