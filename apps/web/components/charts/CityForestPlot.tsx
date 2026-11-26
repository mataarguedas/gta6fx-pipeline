"use client";

import { scaleLinear } from "@visx/scale";
import { useId, useState } from "react";

import type { City, Effect } from "@/lib/generated/types";
import { STALE_DATA, estimateText, methodsAgreementLabel, verdictLabel } from "@/lib/copy";
import { tickCount } from "@/lib/charts";
import { formatPct, formatProbability } from "@/lib/format";
import { dotStyle } from "@/lib/map";

import { ChartTooltip, SrTable } from "./ChartTooltip";
import { FIT, useChartWidth } from "./useChartWidth";

const ROW = 32;
const M = { top: 8, right: 16, bottom: 36 };

interface Row {
  key: string;
  label: string;
  effect: Effect | null;
  stale: boolean;
  pooled: boolean;
}

/** Pooled row first, then cities by estimate (largest first); no-estimate cities last. */
export function forestRows(cities: readonly City[], pooled: Effect | null, pooledLabel: string): Row[] {
  const rows: Row[] = cities.map((c) => ({ key: c.slug, label: c.name, effect: c.overall, stale: c.stale, pooled: false }));
  rows.sort((a, b) => (b.effect?.effect_pct ?? -Infinity) - (a.effect?.effect_pct ?? -Infinity) || a.label.localeCompare(b.label));
  return pooled ? [{ key: "pooled", label: pooledLabel, effect: pooled, stale: false, pooled: true }, ...rows] : rows;
}

/**
 * City × effect forest plot (PRD §7.2 item 5): each city's estimate and 95% interval on one
 * axis around zero, colored by verdict like the map. Cities whose methods disagree carry
 * a warning glyph; stale cities are hollow and greyed.
 */
export function CityForestPlot({
  cities,
  pooled,
  pooledLabel = "All cities (pooled)",
}: {
  cities: readonly City[];
  pooled: Effect | null;
  pooledLabel?: string;
}) {
  const [ref, width] = useChartWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const uid = useId();
  const rows = forestRows(cities, pooled, pooledLabel);
  const labelW = Math.min(170, Math.max(110, width * 0.32));
  const height = M.top + rows.length * ROW + M.bottom;
  const left = labelW + 12;
  const innerW = Math.max(100, width - left - M.right);
  const bounds = rows.flatMap((r) => (r.effect?.ci_low != null && r.effect.ci_high != null ? [r.effect.ci_low, r.effect.ci_high] : []));
  const x = scaleLinear({ domain: [Math.min(0, ...bounds), Math.max(0, ...bounds)], range: [left, left + innerW], nice: true });
  const ticks = x.ticks(tickCount(innerW, 64));
  const rowY = (i: number) => M.top + i * ROW + ROW / 2;
  const hr = hover === null ? null : rows[hover];

  return (
    <figure className="m-0" data-chart="forest" aria-describedby={`${uid}-desc`}>
      <p id={`${uid}-desc`} className="sr-only">
        Forest plot of the estimated change in reported crime for each city, with 95% intervals; the pooled
        estimate is the first row. The table that follows lists the same values.
      </p>
      <div ref={ref} className="relative w-full" style={{ height }}>
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} style={FIT} role="img" aria-label="Forest plot of city estimates with 95% intervals" className="block overflow-visible">
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={x(t)}
                x2={x(t)}
                y1={M.top}
                y2={height - M.bottom}
                className={t === 0 ? "stroke-slate" : "stroke-steel"}
                strokeWidth={1}
              />
              <text x={x(t)} y={height - M.bottom + 16} textAnchor="middle" className="fill-porcelain/70 text-[12px] tabular-nums">
                {formatPct(t, 0)}
              </text>
            </g>
          ))}
          <text x={left + innerW / 2} y={height - 2} textAnchor="middle" className="fill-porcelain/70 text-[12px]">
            Estimated change vs counterfactual
          </text>
          {rows.map((r, i) => {
            const e = r.effect;
            const has = e && e.effect_pct !== null && e.ci_low !== null && e.ci_high !== null;
            const style = dotStyle({ status: "estimating", verdict: e?.verdict ?? null, stale: r.stale });
            const cy = rowY(i);
            return (
              <g
                key={r.key}
                data-row={r.key}
                data-tone={r.pooled ? "pooled" : style.tone}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover((h) => (h === i ? null : h))}
              >
                <rect x={0} y={cy - ROW / 2} width={width} height={ROW} className={hover === i ? "fill-porcelain/5" : "fill-transparent"} />
                <text
                  x={labelW}
                  y={cy}
                  dy="0.32em"
                  textAnchor="end"
                  className={`text-[13px] ${r.pooled ? "fill-porcelain font-semibold" : r.stale ? "fill-porcelain/60" : "fill-porcelain"}`}
                >
                  {r.label}
                  {r.stale ? " (stale)" : ""}
                </text>
                {e?.methods_agree === false ? (
                  <path
                    data-testid={`disagree-${r.key}`}
                    d={`M${labelW + 6},${cy + 5} l5,-10 l5,10 z`}
                    className="fill-none stroke-porcelain"
                    strokeWidth={1.3}
                  />
                ) : null}
                {has ? (
                  <>
                    <line x1={x(e.ci_low!)} x2={x(e.ci_high!)} y1={cy} y2={cy} className="stroke-porcelain/60" strokeWidth={2} strokeLinecap="round" />
                    {r.pooled ? (
                      <path d={`M${x(e.effect_pct!)},${cy - 7} l7,7 l-7,7 l-7,-7 z`} className="fill-porcelain stroke-carbon" strokeWidth={2} />
                    ) : (
                      <circle cx={x(e.effect_pct!)} cy={cy} r={5} className={style.className} strokeWidth={2} />
                    )}
                  </>
                ) : (
                  <text x={left + 4} y={cy} dy="0.32em" className="fill-porcelain/60 text-[12px]">
                    {e ? verdictLabel(e.verdict) : "No estimate"}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        {hr && hover !== null ? (
          <ChartTooltip
            x={hr.effect?.effect_pct != null ? x(hr.effect.effect_pct) : left + 40}
            y={rowY(hover) - 8}
            width={width}
          >
            <span className="text-body-strong">{hr.label}</span>
            {hr.effect ? (
              <>
                <span>{estimateText(hr.effect)}</span>
                <span className="text-porcelain/80">{verdictLabel(hr.effect.verdict)}</span>
                {hr.effect.methods_agree === false ? <span>{methodsAgreementLabel(false)}</span> : null}
              </>
            ) : null}
            {hr.stale ? <span className="text-porcelain/80">{STALE_DATA}</span> : null}
          </ChartTooltip>
        ) : null}
      </div>
      <SrTable
        caption="City estimates"
        head={["City", "Estimate (95% interval)", "Verdict", "q-value", "Placebo p", "Methods"]}
        rows={rows.map((r) => [
          r.label + (r.stale ? " (stale)" : ""),
          r.effect ? estimateText(r.effect) : "—",
          r.effect ? verdictLabel(r.effect.verdict) : "—",
          r.effect?.q_value != null ? formatProbability(r.effect.q_value) : "—",
          r.effect?.placebo_p != null ? formatProbability(r.effect.placebo_p) : "—",
          methodsAgreementLabel(r.effect?.methods_agree ?? null),
        ])}
      />
    </figure>
  );
}
