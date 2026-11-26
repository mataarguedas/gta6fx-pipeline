"use client";

import Link from "next/link";
import { useState } from "react";

import { MethodsAgreementBadge, VerdictBadge } from "@/components/design-system";
import type { City } from "@/lib/generated/types";
import { NOT_YET_ESTIMATED, STALE_DATA } from "@/lib/copy";
import { formatDate, formatInteger, formatInterval, formatPct, formatProbability } from "@/lib/format";
import { ROUTES } from "@/lib/site";

export type SortKey = "population" | "name" | "effect" | "q" | "placebo";
type Dir = "asc" | "desc";

const NUM = (v: number | null | undefined) => (v === null || v === undefined ? null : v);

/** Pure sort used by the table (and its tests). Missing values always sort last. */
export function sortCities(cities: readonly City[], key: SortKey, dir: Dir): City[] {
  const val = (c: City): number | string | null => {
    switch (key) {
      case "name":
        return c.name;
      case "population":
        return c.population;
      case "effect":
        return NUM(c.overall?.effect_pct);
      case "q":
        return NUM(c.overall?.q_value);
      case "placebo":
        return NUM(c.overall?.placebo_p);
    }
  };
  return [...cities].sort((a, b) => {
    const va = val(a);
    const vb = val(b);
    if (va === null && vb === null) return a.name.localeCompare(b.name);
    if (va === null) return 1;
    if (vb === null) return -1;
    const cmp = typeof va === "string" ? va.localeCompare(vb as string) : va - (vb as number);
    return (dir === "asc" ? cmp : -cmp) || a.name.localeCompare(b.name);
  });
}

/**
 * Sortable city table (PRD §7.2 item 5): estimate, interval, verdict, q, placebo p,
 * methods agreement, data-through. "Methods disagree" rows are flagged; stale rows say so.
 * Before estimates exist it lists cities, population, and freshness only.
 */
export function CityTable({
  cities,
  estimating,
  rowIdPrefix,
  linkToCityPages = true,
}: {
  cities: readonly City[];
  estimating: boolean;
  /** Gives each row an id (`${prefix}${slug}`) so map dots can link to it. */
  rowIdPrefix?: string;
  linkToCityPages?: boolean;
}) {
  const [sort, setSort] = useState<{ key: SortKey; dir: Dir }>({ key: estimating ? "effect" : "population", dir: "desc" });
  const rows = sortCities(cities, sort.key, sort.dir);
  const th = "px-12 py-8 text-left text-body-strong text-porcelain whitespace-nowrap";
  const td = "px-12 py-8 align-top text-body";

  function header(label: string, key: SortKey | null) {
    if (!key) {
      return (
        <th scope="col" className={th}>
          {label}
        </th>
      );
    }
    const active = sort.key === key;
    return (
      <th scope="col" className={th} aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
        <button
          type="button"
          className="inline-flex items-center gap-4 hover:text-porcelain/80"
          onClick={() =>
            setSort((s) =>
              s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: key === "name" ? "asc" : "desc" },
            )
          }
        >
          {label}
          <span aria-hidden="true" className={active ? "text-porcelain" : "text-slate"}>
            {active ? (sort.dir === "asc" ? "▲" : "▼") : "↕"}
          </span>
        </button>
      </th>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse" data-testid="city-table">
        <caption className="mb-8 text-left text-body text-ash">
          {estimating
            ? "Estimated change by city. Select a column header to sort."
            : "Included cities. Estimates appear once enough post-launch data is in."}
        </caption>
        <thead>
          <tr className="border-b border-steel">
            {header("City", "name")}
            {estimating ? (
              <>
                {header("Estimate", "effect")}
                {header("95% interval", null)}
                {header("Verdict", null)}
                {header("q-value", "q")}
                {header("Placebo p", "placebo")}
                {header("Methods", null)}
              </>
            ) : (
              <>
                {header("Population", "population")}
                {header("Status", null)}
              </>
            )}
            {header("Data through", null)}
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => {
            const e = c.overall;
            const disagree = estimating && e?.methods_agree === false;
            return (
              <tr
                key={c.slug}
                id={rowIdPrefix ? `${rowIdPrefix}${c.slug}` : undefined}
                data-slug={c.slug}
                data-disagree={disagree || undefined}
                data-stale={c.stale || undefined}
                className="scroll-mt-80 border-b border-steel/60"
              >
                {/* Disagreement is marked with a Porcelain keyline (a tint would drop Ash text below AA). */}
                <th
                  scope="row"
                  className={`${td} border-l-2 text-left font-normal ${disagree ? "border-porcelain" : "border-transparent"}`}
                >
                  {linkToCityPages ? (
                    <Link href={ROUTES.city(c.slug)} className="text-electric-link hover:underline">
                      {c.name}
                    </Link>
                  ) : (
                    <span className="text-porcelain">{c.name}</span>
                  )}
                  <span className="text-ash">, {c.state}</span>
                  {c.stale ? <span className="mt-2 block text-ash">{STALE_DATA}</span> : null}
                </th>
                {estimating ? (
                  <>
                    <td className={`${td} tabular-nums text-porcelain`}>
                      {e?.effect_pct != null ? formatPct(e.effect_pct) : "—"}
                    </td>
                    <td className={`${td} tabular-nums whitespace-nowrap text-porcelain`}>
                      {e?.ci_low != null && e.ci_high != null ? formatInterval(e.ci_low, e.ci_high) : "—"}
                    </td>
                    <td className={td}>{e ? <VerdictBadge verdict={e.verdict} /> : "—"}</td>
                    <td className={`${td} tabular-nums text-porcelain`}>{e?.q_value != null ? formatProbability(e.q_value) : "—"}</td>
                    <td className={`${td} tabular-nums text-porcelain`}>
                      {e?.placebo_p != null ? formatProbability(e.placebo_p) : "—"}
                    </td>
                    <td className={td}>
                      <MethodsAgreementBadge agree={e?.methods_agree ?? null} />
                    </td>
                  </>
                ) : (
                  <>
                    <td className={`${td} tabular-nums text-porcelain`}>{formatInteger(c.population)}</td>
                    <td className={`${td} text-ash`}>{NOT_YET_ESTIMATED}</td>
                  </>
                )}
                <td className={`${td} whitespace-nowrap text-ash`}>{formatDate(c.data_through)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
