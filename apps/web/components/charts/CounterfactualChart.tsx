"use client";

import { scaleLinear, scaleUtc } from "@visx/scale";
import { Area, LinePath } from "@visx/shape";
import { useId, useMemo, useState } from "react";

import type { AppStatus, Game, SeriesPoint } from "@/lib/generated/types";
import {
  EARLY_LOOK_LABEL,
  LAG_BUFFER_LABEL,
  SERIES_UNAVAILABLE,
  counterfactualSummary,
  launchMarkerLabel,
} from "@/lib/copy";
import {
  dayToDate,
  formatCount,
  monthTickLabel,
  monthTicks,
  nearestIndex,
  seriesShape,
  tickCount,
} from "@/lib/charts";
import { formatDate, formatInteger } from "@/lib/format";

import { ChartTooltip, SrTable } from "./ChartTooltip";
import { FIT, useChartWidth } from "./useChartWidth";

const HEIGHT = 320;
const M = { top: 32, right: 16, bottom: 32, left: 56 };

/**
 * Observed daily counts vs the Model A counterfactual (PRD §5.2, §7.2 item 5): observed line
 * (Porcelain), counterfactual mean (Ash dashed), 95% band (Steel), launch marker (Optical
 * Yellow 1px), and the reporting-lag tail shaded and labeled. Crosshair tooltip on hover;
 * the hidden table carries every value for screen readers.
 */
export function CounterfactualChart({
  series,
  launchDate,
  game,
  status,
  title,
}: {
  series: SeriesPoint[] | null;
  launchDate: string;
  game: Game;
  status: AppStatus;
  title: string;
}) {
  const shape = useMemo(() => seriesShape(series), [series]);
  const [ref, width] = useChartWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId();
  const titleId = `${uid}-title`;
  const descId = `${uid}-desc`;

  if (!shape.usable) {
    return (
      <figure className="m-0" data-chart="counterfactual" data-empty="true">
        <figcaption className="text-body-strong text-porcelain">{title}</figcaption>
        <p className="mt-8 text-body text-ash">{SERIES_UNAVAILABLE}</p>
      </figure>
    );
  }

  const pts = shape.points;
  const dates = pts.map((p) => dayToDate(p.date));
  const innerW = Math.max(120, width - M.left - M.right);
  const innerH = HEIGHT - M.top - M.bottom;
  const x = scaleUtc({ domain: [dates[0], dates.at(-1)!], range: [M.left, M.left + innerW] });
  const values = pts.flatMap((p) => [p.observed, p.cf_low ?? p.observed, p.cf_high ?? p.observed]);
  const y = scaleLinear({
    domain: [Math.min(...values) * 0.95, Math.max(...values) * 1.03],
    range: [M.top + innerH, M.top],
    nice: true,
  });
  const xs = dates.map((d) => x(d));
  const launch = dayToDate(launchDate);
  const launchInRange = launch >= dates[0] && launch <= dates.at(-1)!;
  const lagStart = shape.lagStart ? x(dayToDate(shape.lagStart)) - (innerW / pts.length) / 2 : null;
  const ticksX = monthTicks(dates[0], dates.at(-1)!, tickCount(innerW, 80));
  const ticksY = y.ticks(Math.min(5, tickCount(innerH, 56)));
  const withCf = pts.map((p, i) => ({ p, i })).filter(({ p }) => p.cf_low !== null && p.cf_high !== null);
  const complete = pts.map((p, i) => ({ p, i })).filter(({ p }) => !p.is_lag_buffer);
  const tail = pts.map((p, i) => ({ p, i })).filter(({ p }, i) => p.is_lag_buffer || pts[i + 1]?.is_lag_buffer);
  const hp = hover === null ? null : pts[hover];
  const summary = counterfactualSummary({
    firstIso: shape.first!,
    lastIso: shape.last!,
    launchIso: launchDate,
    game,
    lagDays: shape.lagCount,
    hasPost: shape.postCount > 0,
  });

  return (
    <figure className="m-0" data-chart="counterfactual" aria-labelledby={titleId} aria-describedby={descId}>
      <div className="flex flex-wrap items-baseline justify-between gap-8">
        <figcaption id={titleId} className="text-body-strong text-porcelain">
          {title}
        </figcaption>
        {status === "collecting" && shape.postCount > 0 ? (
          <span data-testid="early-look" className="rounded-pills border border-slate px-10 py-2 text-utility-nav text-porcelain">
            {EARLY_LOOK_LABEL}
          </span>
        ) : null}
      </div>
      <p id={descId} className="sr-only">
        {summary}
      </p>
      <Legend />
      <div ref={ref} className="relative mt-8 w-full" style={{ height: HEIGHT }}>
        <svg width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} style={FIT} role="img" aria-label={summary} className="block overflow-visible">
          {ticksY.map((t) => (
            <g key={t}>
              <line x1={M.left} x2={M.left + innerW} y1={y(t)} y2={y(t)} className="stroke-steel" strokeWidth={1} />
              <text x={M.left - 8} y={y(t)} dy="0.32em" textAnchor="end" className="fill-porcelain/70 text-[12px] tabular-nums">
                {formatCount(t)}
              </text>
            </g>
          ))}
          {ticksX.map((t, i) => (
            <text key={t.toISOString()} x={x(t)} y={HEIGHT - 8} textAnchor="middle" className="fill-porcelain/70 text-[12px]">
              {monthTickLabel(t, i, ticksX)}
            </text>
          ))}

          {lagStart !== null ? (
            <g data-testid="lag-buffer">
              <rect x={lagStart} y={M.top} width={M.left + innerW - lagStart} height={innerH} className="fill-porcelain/10" />
              <text x={M.left + innerW} y={M.top - 8} textAnchor="end" className="fill-porcelain/70 text-[12px]">
                {LAG_BUFFER_LABEL}
              </text>
            </g>
          ) : null}

          <Area
            data={withCf}
            x={({ i }) => xs[i]}
            y0={({ p }) => y(p.cf_low!)}
            y1={({ p }) => y(p.cf_high!)}
            className="fill-steel opacity-80"
          />
          <LinePath
            data={withCf}
            x={({ i }) => xs[i]}
            y={({ p }) => y(p.cf_mean!)}
            className="stroke-ash"
            strokeWidth={1.5}
            strokeDasharray="5 4"
            fill="none"
          />
          <LinePath
            data={complete}
            x={({ i }) => xs[i]}
            y={({ p }) => y(p.observed)}
            className="stroke-porcelain"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            fill="none"
          />
          {tail.length > 1 ? (
            <LinePath
              data={tail}
              x={({ i }) => xs[i]}
              y={({ p }) => y(p.observed)}
              className="stroke-porcelain/50"
              strokeWidth={2}
              strokeDasharray="2 3"
              fill="none"
            />
          ) : null}

          {launchInRange ? (
            <g data-testid="launch-marker">
              <line x1={x(launch)} x2={x(launch)} y1={M.top} y2={M.top + innerH} className="stroke-data-launch" strokeWidth={1} />
              <text
                x={x(launch) + 6}
                y={M.top + 12}
                className="fill-porcelain text-[12px]"
                textAnchor={x(launch) > M.left + innerW * 0.75 ? "end" : "start"}
                dx={x(launch) > M.left + innerW * 0.75 ? -12 : 0}
              >
                {launchMarkerLabel(game)}
              </text>
            </g>
          ) : null}

          {hp && hover !== null ? (
            <g pointerEvents="none">
              <line x1={xs[hover]} x2={xs[hover]} y1={M.top} y2={M.top + innerH} className="stroke-porcelain/40" strokeWidth={1} />
              {hp.cf_mean !== null ? (
                <circle cx={xs[hover]} cy={y(hp.cf_mean)} r={4} className="fill-ash stroke-carbon" strokeWidth={2} />
              ) : null}
              <circle cx={xs[hover]} cy={y(hp.observed)} r={4} className="fill-porcelain stroke-carbon" strokeWidth={2} />
            </g>
          ) : null}
          <rect
            x={M.left}
            y={M.top}
            width={innerW}
            height={innerH}
            fill="transparent"
            onMouseMove={(e) => {
              const box = e.currentTarget.ownerSVGElement!.getBoundingClientRect();
              setHover(nearestIndex(xs, e.clientX - box.left));
            }}
            onMouseLeave={() => setHover(null)}
          />
        </svg>
        {hp && hover !== null ? (
          <ChartTooltip x={xs[hover]} y={y(hp.observed)} width={width}>
            <span className="text-body-strong">{formatDate(hp.date)}</span>
            <span>Observed: {formatInteger(hp.observed)}</span>
            {hp.cf_mean !== null ? (
              <span className="text-porcelain/80">
                Counterfactual: {formatInteger(hp.cf_mean)}
                {hp.cf_low !== null && hp.cf_high !== null
                  ? ` (95% interval ${formatInteger(hp.cf_low)} to ${formatInteger(hp.cf_high)})`
                  : ""}
              </span>
            ) : null}
            {hp.is_lag_buffer ? <span className="text-porcelain/80">{LAG_BUFFER_LABEL}</span> : null}
          </ChartTooltip>
        ) : null}
      </div>
      <SrTable
        caption={`${title}: daily values`}
        head={["Date", "Observed", "Counterfactual mean", "95% interval low", "95% interval high", "Note"]}
        rows={pts.map((p) => [
          formatDate(p.date),
          formatInteger(p.observed),
          p.cf_mean === null ? "—" : formatInteger(p.cf_mean),
          p.cf_low === null ? "—" : formatInteger(p.cf_low),
          p.cf_high === null ? "—" : formatInteger(p.cf_high),
          [p.is_post ? "after launch" : "before launch", p.is_lag_buffer ? LAG_BUFFER_LABEL.toLowerCase() : null]
            .filter(Boolean)
            .join(", "),
        ])}
      />
    </figure>
  );
}

function Legend() {
  return (
    <ul className="mt-8 flex flex-wrap gap-x-16 gap-y-4 text-body text-ash" aria-hidden="true">
      <li className="flex items-center gap-6">
        <svg width="20" height="8">
          <line x1="0" x2="20" y1="4" y2="4" className="stroke-porcelain" strokeWidth="2" />
        </svg>
        Observed
      </li>
      <li className="flex items-center gap-6">
        <svg width="20" height="8">
          <line x1="0" x2="20" y1="4" y2="4" className="stroke-ash" strokeWidth="1.5" strokeDasharray="5 4" />
        </svg>
        Counterfactual (no launch)
      </li>
      <li className="flex items-center gap-6">
        <span className="inline-block h-10 w-20 rounded-[2px] bg-steel" />
        95% interval
      </li>
    </ul>
  );
}
