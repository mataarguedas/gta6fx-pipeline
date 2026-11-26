import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { CounterfactualChart } from "@/components/charts/CounterfactualChart";
import { CarbonPanel, MethodsAgreementBadge, NewMarker, PriceCapsule } from "@/components/design-system";
import { OffenseGrid } from "@/components/sections/OffenseGrid";
import type { City, OffenseGroup, SourceFreshness } from "@/lib/generated/types";
import {
  STALE_NOTE,
  collectingStatement,
  dataThroughText,
  estimateText,
  intervalCapsuleText,
  offenseLabel,
  summarySourceNote,
  updatedText,
  verdictLabel,
} from "@/lib/copy";
import { getBundle, getManifest, getSeries } from "@/lib/data";
import { formatDate, formatDateTimeUtc, formatInteger, formatPct } from "@/lib/format";
import { ROUTES } from "@/lib/site";

/**
 * Unknown slugs must get a real 404 (Cache Components has no `dynamicParams`):
 * - `ensureStatic = "navigation"`: an unlisted slug waits for the complete render instead
 *   of streaming the App Shell first, so notFound() runs before the response starts.
 * - `instant = false`: declares this a blocking route (params read outside Suspense),
 *   which silences the dev-only instant-navigation error.
 * Known slugs are prerendered by generateStaticParams and still load as static HTML.
 */
export const ensureStatic = "navigation";
export const instant = false;

export async function generateStaticParams() {
  const bundle = await getBundle();
  return bundle.cities.map((c) => ({ slug: c.slug }));
}

export async function generateMetadata({ params }: PageProps<"/city/[slug]">): Promise<Metadata> {
  const { slug } = await params;
  const city = (await getBundle()).cities.find((c) => c.slug === slug);
  return { title: city ? city.name : "City not found" };
}

/** One city (PRD §7.1): summary, estimate, counterfactual chart, offense grid, freshness. */
export default async function CityPage({ params }: PageProps<"/city/[slug]">) {
  const { slug } = await params;
  const [bundle, manifest] = await Promise.all([getBundle(), getManifest()]);
  const city = bundle.cities.find((c) => c.slug === slug);
  if (!city) notFound();
  const estimating = bundle.status === "estimating";
  const offenses: OffenseGroup[] = estimating ? city.offenses.map((o) => o.offense) : [];
  const [overallSeries, ...offenseSeries] = await Promise.all([
    getSeries(city.slug, "all_total"),
    ...offenses.map((o) => getSeries(city.slug, o)),
  ]);
  const published = offenses
    .map((o, i) => ({ offense: o, series: offenseSeries[i] }))
    .filter((x) => x.series !== null && x.series.length >= 2);
  const freshness = manifest.freshness.filter((f) => f.city_slug === city.slug);

  return (
    <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
      <div className="mx-auto flex w-full max-w-[1024px] flex-col gap-24 px-16 pt-48 pb-90">
        <nav aria-label="Breadcrumb" className="text-body">
          <Link href={ROUTES.home} className="text-electric-link hover:underline">
            ← All cities
          </Link>
        </nav>
        <header className="flex flex-col items-start gap-12">
          <NewMarker>{updatedText(bundle.generated_at)}</NewMarker>
          <h1 className="font-display text-hero-product-name text-porcelain">{city.name}</h1>
          <p className="text-body text-ash">
            {city.state} · population {formatInteger(city.population)}
          </p>
          <CityHeadline city={city} estimating={estimating} minDays={bundle.min_days_required} />
        </header>

        <CarbonPanel title="Observed vs counterfactual" description="All reported crime in this city, against Model A's counterfactual.">
          <CounterfactualChart
            series={overallSeries}
            launchDate={bundle.launch_date}
            game={bundle.game}
            status={bundle.status}
            title={`${city.name}: reported incidents per day`}
          />
        </CarbonPanel>

        <CarbonPanel
          title="By offense"
          description={estimating ? `${dataThroughText(city.data_through)}.` : collectingStatement(bundle.min_days_required)}
        >
          <OffenseGrid
            offenses={city.offenses}
            status={bundle.status}
            baseline={null}
            emptyNote="No offense group passed the minimum-data checks for this city, so none is estimated."
          />
          {estimating ? (
            published.length > 0 ? (
              <div className="mt-32 flex flex-col gap-32">
                {published.map(({ offense, series }) => (
                  <CounterfactualChart
                    key={offense}
                    series={series}
                    launchDate={bundle.launch_date}
                    game={bundle.game}
                    status={bundle.status}
                    title={`${offenseLabel(offense)} per day`}
                  />
                ))}
              </div>
            ) : (
              <p className="mt-16 text-body text-ash">Daily series per offense group are not published for this city yet.</p>
            )
          ) : null}
        </CarbonPanel>

        <CarbonPanel title="Data freshness" description="When this city's data was last pulled and how recent it is.">
          <Freshness city={city} rows={freshness} />
        </CarbonPanel>
      </div>
    </main>
  );
}

function CityHeadline({ city, estimating, minDays }: { city: City; estimating: boolean; minDays: number }) {
  const e = city.overall;
  if (!estimating || !e) {
    return (
      <>
        <p className="text-body text-ash">{collectingStatement(minDays)}</p>
        <p className="text-body text-ash">{dataThroughText(city.data_through)}</p>
      </>
    );
  }
  return (
    <>
      <p className="font-display text-display-sm text-porcelain sm:text-display" data-testid="city-number">
        {e.effect_pct === null ? verdictLabel(e.verdict) : formatPct(e.effect_pct)}
      </p>
      <PriceCapsule>{intervalCapsuleText(e)}</PriceCapsule>
      {city.summary ? (
        <p className="max-w-[640px] text-body text-ash">
          {city.summary.text} <span className="text-porcelain/80">({summarySourceNote(city.summary.source)})</span>
        </p>
      ) : e.effect_pct !== null ? (
        <p className="max-w-[640px] text-body text-ash">Estimated change in reported crime: {estimateText(e)}.</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-16">
        <MethodsAgreementBadge agree={e.methods_agree} />
        <span className="text-body text-ash">{dataThroughText(e.data_through)}</span>
      </div>
      {city.stale ? <p className="text-body-strong text-porcelain">{STALE_NOTE}.</p> : null}
    </>
  );
}

function Freshness({ city, rows }: { city: City; rows: SourceFreshness[] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-24 gap-y-12 text-body sm:grid-cols-[max-content_1fr]">
      <dt className="text-ash">Latest occurrence date</dt>
      <dd className="text-porcelain">{formatDate(city.data_through)}</dd>
      <dt className="text-ash">Status</dt>
      <dd className="text-porcelain">{city.stale ? "Stale (no fresh data for more than 14 days)" : "Fresh"}</dd>
      {rows.map((r) => (
        <div key={`${r.source}-${r.checked_at}`} className="contents">
          <dt className="text-ash">Last checked</dt>
          <dd className="text-porcelain">
            {formatDateTimeUtc(r.checked_at)} · {formatInteger(r.rows)} rows · {r.status}
            {r.error ? ` · ${r.error}` : ""}
          </dd>
        </div>
      ))}
    </dl>
  );
}
