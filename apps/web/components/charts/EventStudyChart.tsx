"use client";

import { scaleLinear } from "@visx/scale";
import { useId, useState } from "react";

import type { EventStudyPoint, Game } from "@/lib/generated/types";
import { launchMarkerLabel } from "@/lib/copy";
import { tickCount } from "@/lib/charts";
import { formatInterval, formatPct } from "@/lib/format";

import { ChartTooltip, SrTable } from "./ChartTooltip";
import { FIT, useChartWidth } from "./useChartWidth";

const HEIGHT = 280;
const M = { top: 28, right: 16, bottom: 36, left: 52 };
export const REFERENCE_WEEK = -1;

/**
 * Model C event study (PRD §5.4): weekly coefficients with 95% intervals. Leads (before
 * launch) test parallel trends and are drawn in Ash; lags in Porcelain. Week −1 is the
 * omitted reference (0 by construction), drawn hollow and labeled.
 */
export function EventStudyChart({ points, game }: { points: EventStudyPoint[]; game: Game }) {
  const [ref, width] = useChartWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId();
  const sorted = [...points].sort((a, b) => a.week - b.week);
  const minWeek = Math.min(REFERENCE_WEEK, ...sorted.map((p) => p.week));
  const maxWeek = Math.max(REFERENCE_WEEK, ...sorted.map((p) => p.week));
  const innerW = Math.max(120, width - M.left - M.right);
  const innerH = HEIGHT - M.top - M.bottom;
  const x = scaleLinear({ domain: [minWeek - 0.5, maxWeek + 0.5], range: [M.left, M.left + innerW] });
  const lo = Math.min(0, ...sorted.map((p) => p.low));
  const hi = Math.max(0, ...sorted.map((p) => p.high));
  const y = scaleLinear({ domain: [lo, hi], range: [M.top + innerH, M.top], nice: true });
  const ticksY = y.ticks(Math.min(5, tickCount(innerH, 50)));
  const everyN = innerW / (maxWeek - minWeek + 1) < 28 ? 4 : 2;
  const weeks = Array.from({ length: maxWeek - minWeek + 1 }, (_, i) => minWeek + i);
  const hp = hover === null ? null : sorted[hover];
  const summary = `Event study: weekly estimated change (percent per standard deviation of search interest) with 95% intervals, from week ${minWeek} to week ${maxWeek} around the ${launchMarkerLabel(game)}. Week ${REFERENCE_WEEK} is the reference week and is fixed at zero.`;

  return (
    <figure className="m-0" data-chart="event-study" aria-describedby={`${uid}-desc`}>
      <p id={`${uid}-desc`} className="sr-only">
        {summary}
      </p>
      <ul className="flex flex-wrap gap-x-16 gap-y-4 text-body text-ash" aria-hidden="true">
        <li className="flex items-center gap-6">
          <svg width="10" height="10"><circle cx="5" cy="5" r="4" className="fill-ash" /></svg>
          Before launch (pre-trend check)
        </li>
        <li className="flex items-center gap-6">
          <svg width="10" height="10"><circle cx="5" cy="5" r="4" className="fill-porcelain" /></svg>
          After launch
        </li>
        <li className="flex items-center gap-6">
          <svg width="10" height="10"><circle cx="5" cy="5" r="3.5" className="fill-none stroke-porcelain" strokeWidth="1.5" /></svg>
          Reference week (fixed at 0)
        </li>
      </ul>
      <div ref={ref} className="relative mt-8 w-full" style={{ height: HEIGHT }}>
        <svg width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} style={FIT} role="img" aria-label={summary} className="block overflow-visible">
          {ticksY.map((t) => (
            <g key={t}>
              <line
                x1={M.left}
                x2={M.left + innerW}
                y1={y(t)}
                y2={y(t)}
                className={t === 0 ? "stroke-slate" : "stroke-steel"}
                strokeWidth={1}
              />
              <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-porcelain/70 text-[12px] tabular-nums">
                {formatPct(t, 0)}
              </text>
            </g>
          ))}
          {weeks
            .filter((w) => w % everyN === 0 || w === minWeek)
            .map((w) => (
              <text key={w} x={x(w)} y={HEIGHT - 16} textAnchor="middle" className="fill-porcelain/70 text-[12px] tabular-nums">
                {w}
              </text>
            ))}
          <text x={M.left + innerW / 2} y={HEIGHT - 2} textAnchor="middle" className="fill-porcelain/70 text-[12px]">
            Weeks relative to launch
          </text>
          <line
            x1={x(REFERENCE_WEEK + 0.5)}
            x2={x(REFERENCE_WEEK + 0.5)}
            y1={M.top}
            y2={M.top + innerH}
            className="stroke-data-launch"
            strokeWidth={1}
          />
          <text x={x(REFERENCE_WEEK + 0.5) + 6} y={M.top - 10} className="fill-porcelain text-[12px]">
            {launchMarkerLabel(game)}
          </text>
          <circle
            data-testid="reference-week"
            cx={x(REFERENCE_WEEK)}
            cy={y(0)}
            r={4}
            className="fill-carbon stroke-porcelain"
            strokeWidth={1.5}
          />
          {sorted.map((p, i) => {
            // Literal class names so Tailwind generates them.
            const pre = p.week < 0;
            return (
              <g
                key={p.week}
                data-week={p.week}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover((h) => (h === i ? null : h))}
              >
                <rect x={x(p.week) - 10} y={M.top} width={20} height={innerH} fill="transparent" />
                <line x1={x(p.week)} x2={x(p.week)} y1={y(p.low)} y2={y(p.high)} className={pre ? "stroke-ash" : "stroke-porcelain"} strokeWidth={2} strokeLinecap="round" />
                <circle cx={x(p.week)} cy={y(p.coef)} r={4} className={pre ? "fill-ash stroke-carbon" : "fill-porcelain stroke-carbon"} strokeWidth={2} />
              </g>
            );
          })}
        </svg>
        {hp ? (
          <ChartTooltip x={x(hp.week)} y={y(hp.high)} width={width}>
            <span className="text-body-strong">Week {hp.week}</span>
            <span>
              {formatPct(hp.coef)} (95% interval {formatInterval(hp.low, hp.high)})
            </span>
          </ChartTooltip>
        ) : null}
      </div>
      <SrTable
        caption="Event-study coefficients by week"
        head={["Week", "Estimate", "95% interval"]}
        rows={sorted.map((p) => [String(p.week), formatPct(p.coef), formatInterval(p.low, p.high)])}
      />
    </figure>
  );
}
