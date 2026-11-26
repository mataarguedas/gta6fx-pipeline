"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";

import { VerdictBadge } from "@/components/design-system";
import { OUTLINED_PILL_CLASSES } from "@/components/design-system/OutlinedPill";
import type { AppStatus } from "@/lib/generated/types";
import {
  NOT_YET_ESTIMATED,
  STALE_NOTE,
  dataThroughText,
  estimateText,
  methodsAgreementLabel,
} from "@/lib/copy";
import { formatDate, formatInteger } from "@/lib/format";
import type { MapCity } from "@/lib/map";
import { ROUTES } from "@/lib/site";

/**
 * Interactive layer of the hero map: city dots (links, focusable in descending population
 * order), a tooltip on hover and focus, and the "View as table" toggle (PRD §7.2, §7.3).
 * The state shapes arrive pre-rendered from the server as `children`.
 */
export function MapInteractive({
  cities,
  status,
  width,
  height,
  summary,
  legend,
  anchorPrefix,
  children,
}: {
  anchorPrefix?: string;
  cities: MapCity[];
  status: AppStatus;
  width: number;
  height: number;
  summary: string;
  legend: ReactNode;
  children: ReactNode;
}) {
  const router = useRouter();
  const [activeSlug, setActiveSlug] = useState<string | null>(null);
  const [showTable, setShowTable] = useState(false);
  const uid = useId();
  const tooltipId = `${uid}-tooltip`;
  const summaryId = `${uid}-summary`;
  const tableId = `${uid}-table`;
  const active = cities.find((c) => c.slug === activeSlug) ?? null;

  const hrefFor = (slug: string) => (anchorPrefix ? `#${anchorPrefix}${slug}` : ROUTES.city(slug));

  function onDotClick(e: MouseEvent<Element>, slug: string) {
    if (anchorPrefix) return; // in-page anchor: let the browser jump
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    router.push(ROUTES.city(slug));
  }

  function onDotKeyDown(e: KeyboardEvent<Element>) {
    if (e.key === "Escape") setActiveSlug(null);
  }

  return (
    <div className="flex flex-col gap-24">
      <figure aria-describedby={summaryId} className="relative m-0">
        <p id={summaryId} className="sr-only">
          {summary}
        </p>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="block h-auto w-full"
          role="group"
          aria-label="US map with city dots, largest city first"
        >
          {children}
          <g data-layer="cities">
            {cities.map((c) => (
              <a
                key={c.slug}
                href={hrefFor(c.slug)}
                data-slug={c.slug}
                data-tone={c.style.tone}
                aria-label={c.name}
                aria-describedby={activeSlug === c.slug ? tooltipId : undefined}
                className="group cursor-pointer outline-none"
                onClick={(e) => onDotClick(e, c.slug)}
                onKeyDown={onDotKeyDown}
                onFocus={() => setActiveSlug(c.slug)}
                onBlur={() => setActiveSlug((s) => (s === c.slug ? null : s))}
                onMouseEnter={() => setActiveSlug(c.slug)}
                onMouseLeave={() => setActiveSlug((s) => (s === c.slug ? null : s))}
              >
                <circle
                  cx={c.x}
                  cy={c.y}
                  r={c.r}
                  className={c.style.className}
                  strokeWidth={c.style.hollow ? 2 : 1.5}
                />
                <circle
                  cx={c.x}
                  cy={c.y}
                  r={c.r + 4}
                  className="pointer-events-none fill-none stroke-apple-blue opacity-0 group-hover:opacity-60 group-focus-visible:opacity-100"
                  strokeWidth={2}
                />
              </a>
            ))}
          </g>
        </svg>
        {active ? <Tooltip id={tooltipId} city={active} status={status} width={width} height={height} /> : null}
      </figure>

      {legend}

      <div>
        <button
          type="button"
          className={OUTLINED_PILL_CLASSES}
          aria-expanded={showTable}
          aria-controls={tableId}
          onClick={() => setShowTable((v) => !v)}
        >
          {showTable ? "Hide table" : "View as table"}
        </button>
        <div id={tableId} hidden={!showTable} className="mt-16 overflow-x-auto">
          {showTable ? <CityTable cities={cities} status={status} hrefFor={hrefFor} /> : null}
        </div>
      </div>
    </div>
  );
}

function Tooltip({
  id,
  city,
  status,
  width,
  height,
}: {
  id: string;
  city: MapCity;
  status: AppStatus;
  width: number;
  height: number;
}) {
  const fx = city.x / width;
  const above = city.y - city.r > height * 0.25;
  const tx = fx < 0.2 ? "-12%" : fx > 0.8 ? "-88%" : "-50%";
  const ty = above ? "calc(-100% - 10px)" : "10px";
  const top = above ? city.y - city.r : city.y + city.r;
  return (
    <div
      id={id}
      role="tooltip"
      data-testid="map-tooltip"
      className="pointer-events-none absolute z-10 flex w-max max-w-[260px] flex-col gap-4 rounded-links bg-graphite px-12 py-10 text-body text-porcelain shadow-subtle"
      style={{ left: `${fx * 100}%`, top: `${(top / height) * 100}%`, transform: `translate(${tx}, ${ty})` }}
    >
      <span className="text-body-strong">
        {city.name}, {city.state}
      </span>
      {status === "estimating" && city.effect ? (
        <>
          <VerdictBadge verdict={city.effect.verdict} />
          {city.effect.effect_pct !== null ? <span>{estimateText(city.effect)}</span> : null}
          {city.effect.methods_agree === false ? <span>{methodsAgreementLabel(false)}</span> : null}
        </>
      ) : (
        <span className="text-ash">{NOT_YET_ESTIMATED}</span>
      )}
      <span className="text-ash">{dataThroughText(city.dataThrough)}</span>
      {city.stale ? <span className="text-ash">{STALE_NOTE}</span> : null}
    </div>
  );
}

function CityTable({
  cities,
  status,
  hrefFor,
}: {
  cities: MapCity[];
  status: AppStatus;
  hrefFor: (slug: string) => string;
}) {
  const estimating = status === "estimating";
  const th = "px-12 py-8 text-left text-body-strong text-porcelain";
  const td = "px-12 py-8 align-top text-body";
  return (
    <table className="w-full min-w-[560px] border-collapse">
      <caption className="mb-8 text-left text-body text-ash">
        Cities on the map, largest first{estimating ? ", with each city's estimated change" : ""}.
      </caption>
      <thead>
        <tr className="border-b border-steel">
          <th scope="col" className={th}>City</th>
          <th scope="col" className={th}>Population</th>
          <th scope="col" className={th}>{estimating ? "Verdict" : "Status"}</th>
          {estimating ? <th scope="col" className={th}>Estimate (95% interval)</th> : null}
          <th scope="col" className={th}>Data through</th>
          {estimating ? <th scope="col" className={th}>Notes</th> : null}
        </tr>
      </thead>
      <tbody>
        {cities.map((c) => {
          const notes = [
            c.stale ? STALE_NOTE : null,
            c.effect?.methods_agree === false ? methodsAgreementLabel(false) : null,
          ].filter(Boolean);
          return (
            <tr key={c.slug} className="border-b border-steel/60">
              <th scope="row" className={`${td} text-left font-normal`}>
                <Link href={hrefFor(c.slug)} className="text-electric-link hover:underline">
                  {c.name}, {c.state}
                </Link>
              </th>
              <td className={`${td} text-porcelain`}>{formatInteger(c.population)}</td>
              <td className={td}>
                {estimating && c.effect ? (
                  <VerdictBadge verdict={c.effect.verdict} />
                ) : (
                  <span className="text-ash">{NOT_YET_ESTIMATED}</span>
                )}
              </td>
              {estimating ? (
                <td className={`${td} text-porcelain`}>
                  {c.effect && c.effect.effect_pct !== null ? estimateText(c.effect) : "—"}
                </td>
              ) : null}
              <td className={`${td} text-ash`}>{formatDate(c.dataThrough)}</td>
              {estimating ? <td className={`${td} text-ash`}>{notes.join(" · ") || "—"}</td> : null}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
