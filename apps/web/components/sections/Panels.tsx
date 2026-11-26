import Link from "next/link";

import { CityForestPlot } from "@/components/charts/CityForestPlot";
import { CounterfactualChart } from "@/components/charts/CounterfactualChart";
import { EventStudyChart } from "@/components/charts/EventStudyChart";
import { PlaceboHistogram } from "@/components/charts/PlaceboHistogram";
import { CarbonPanel, PaleCard, PriceCapsule, VerdictBadge } from "@/components/design-system";
import type { ResultsBundle, SeriesPoint } from "@/lib/generated/types";
import {
  dataThroughText,
  didInsufficientNote,
  didStatement,
  estimateText,
  falsePositiveStatement,
  gameName,
  intervalCapsuleText,
  notYetEstimatedPanel,
  placeboStatement,
  pretrendNote,
  verdictLabel,
} from "@/lib/copy";
import { preLaunchAverage } from "@/lib/charts";
import { formatDate, formatPct } from "@/lib/format";
import { ROUTES } from "@/lib/site";

import { CityTable } from "./CityTable";
import { OffenseGrid } from "./OffenseGrid";

type Bundle = ResultsBundle;

export function CounterfactualPanel({ bundle, series }: { bundle: Bundle; series: SeriesPoint[] | null }) {
  const name = gameName(bundle.game);
  const description =
    bundle.status === "pre_launch"
      ? `Daily reported incidents so far, with the counterfactual baseline. ${name} has not launched yet.`
      : `All reported crime, pooled across the included cities, against Model A's counterfactual: a forecast of what would have been reported without the ${name} launch.`;
  return (
    <CarbonPanel id="counterfactual" title="Observed vs counterfactual" description={description}>
      <CounterfactualChart
        series={series}
        launchDate={bundle.launch_date}
        game={bundle.game}
        status={bundle.status}
        title="Reported incidents per day"
      />
    </CarbonPanel>
  );
}

export function OffensesPanel({ bundle, series }: { bundle: Bundle; series: SeriesPoint[] | null }) {
  return (
    <CarbonPanel
      id="offenses"
      title="By offense"
      description={
        bundle.status === "estimating"
          ? `Pooled estimate for each offense group across the included cities. ${dataThroughText(bundle.data_through)}.`
          : notYetEstimatedPanel(bundle.min_days_required)
      }
    >
      <OffenseGrid offenses={bundle.offenses} status={bundle.status} baseline={preLaunchAverage(series)} />
    </CarbonPanel>
  );
}

export function CitiesPanel({ bundle }: { bundle: Bundle }) {
  const estimating = bundle.status === "estimating";
  const gtav = bundle.game === "GTAV";
  return (
    <CarbonPanel
      id="cities"
      title="By city"
      description={
        estimating
          ? "Each city's estimate with its 95% interval. Cities where Models A and B disagree are flagged; stale cities are excluded from the pooled estimate."
          : notYetEstimatedPanel(bundle.min_days_required)
      }
    >
      <div className="flex flex-col gap-32">
        {estimating ? (
          <>
            <CityForestPlot cities={bundle.cities} pooled={bundle.headline} />
            <p className="flex items-center gap-6 text-body text-ash">
              <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                <path d="M1 11 L6 1 L11 11 Z" className="fill-none stroke-porcelain" strokeWidth="1.3" />
              </svg>
              Methods disagree (Models A and B reach different conclusions)
            </p>
          </>
        ) : null}
        <CityTable
          cities={bundle.cities}
          estimating={estimating}
          rowIdPrefix={gtav ? "gtav-city-" : undefined}
          linkToCityPages={!gtav}
        />
      </div>
    </CarbonPanel>
  );
}

export function ExposurePanel({ bundle }: { bundle: Bundle }) {
  const did = bundle.did;
  let body;
  if (!did) {
    body = <p className="text-body text-ash">{notYetEstimatedPanel(bundle.min_days_required)}</p>;
  } else if (did.beta_pct_per_sd === null || did.ci_low === null || did.ci_high === null || did.verdict === "insufficient_data") {
    body = (
      <div className="flex flex-col items-start gap-8">
        <VerdictBadge verdict="insufficient_data" />
        <p className="text-body text-ash">{didInsufficientNote(did.n_states)}</p>
      </div>
    );
  } else {
    body = (
      <div className="flex flex-col gap-24">
        <div className="flex flex-col items-start gap-12">
          <p className="font-display text-feature-stat text-porcelain">
            {formatPct(did.beta_pct_per_sd)} <span className="text-body text-ash">per standard deviation</span>
          </p>
          <PriceCapsule>{intervalCapsuleText({ ci_low: did.ci_low, ci_high: did.ci_high, verdict: did.verdict })}</PriceCapsule>
          <p className="text-body text-ash">
            {did.n_cities} cities in {did.n_states} states · {dataThroughText(did.data_through)}
          </p>
          {did.pretrend_p !== null ? (
            <p className="max-w-[680px] text-body text-porcelain" data-testid="pretrend-note">
              {pretrendNote(did.pretrend_p)}
            </p>
          ) : null}
        </div>
        {did.event_study.length > 0 ? <EventStudyChart points={did.event_study} game={bundle.game} /> : null}
      </div>
    );
  }
  return (
    <CarbonPanel id="exposure" title="Search interest and crime" description={didStatement(bundle.game)}>
      {body}
    </CarbonPanel>
  );
}

export function PlaceboPanel({ bundle }: { bundle: Bundle }) {
  const p = bundle.placebo;
  return (
    <CarbonPanel
      id="placebo"
      title="Placebo checks"
      description="How often does this method find a change when nothing launched? Comparing the real estimate with placebo dates shows how unusual it is."
    >
      {p ? (
        <div className="flex flex-col gap-16">
          <p className="max-w-[680px] text-body text-porcelain">{placeboStatement(p.n_placebos, bundle.headline?.placebo_p ?? null)}</p>
          <p className="max-w-[680px] text-body text-ash">{falsePositiveStatement(p.fpr_model_a)}</p>
          <PlaceboHistogram bins={p.histogram} realEffect={bundle.headline?.effect_pct ?? null} />
        </div>
      ) : (
        <p className="text-body text-ash">{notYetEstimatedPanel(bundle.min_days_required)}</p>
      )}
    </CarbonPanel>
  );
}

/** Pale Comparison Card linking to the 2013 analysis (PRD §7.2 item 5). */
export function GtavTeaser({ gtav }: { gtav: Bundle }) {
  const h = gtav.headline;
  return (
    <PaleCard title="What happened in 2013" headingLevel={2} className="p-24 md:p-32">
      <p>
        The same pipeline, run on the GTA V launch ({formatDate(gtav.launch_date)}) across {gtav.cities.length} cities with
        long enough histories.
        {h ? ` Estimated change: ${estimateText(h)}, ${verdictLabel(h.verdict).toLowerCase()}. ${dataThroughText(h.data_through)}.` : ""}
      </p>
      <p className="mt-12">
        <Link href={ROUTES.gtav} className="font-semibold">
          See the GTA V analysis →
        </Link>
      </p>
    </PaleCard>
  );
}

/**
 * Everything under the headline (PRD §7.2 item 5), in Carbon bands with 24px gaps.
 * Before estimates exist the GTA V card is promoted to the top (PRD §7.4).
 */
export function ResultsPanels({
  bundle,
  series,
  gtav,
}: {
  bundle: Bundle;
  series: SeriesPoint[] | null;
  gtav?: Bundle | null;
}) {
  const teaser = gtav ? <GtavTeaser gtav={gtav} /> : null;
  const promoted = bundle.status !== "estimating";
  return (
    <div className="mx-auto flex w-full max-w-[1024px] flex-col gap-24 px-16 pb-90">
      {promoted ? teaser : null}
      <CounterfactualPanel bundle={bundle} series={series} />
      <OffensesPanel bundle={bundle} series={series} />
      <CitiesPanel bundle={bundle} />
      <div id="methods" className="flex scroll-mt-80 flex-col gap-24">
        <ExposurePanel bundle={bundle} />
        <PlaceboPanel bundle={bundle} />
      </div>
      {promoted ? null : teaser}
    </div>
  );
}
