import { BluePill, MethodsAgreementBadge, PriceCapsule } from "@/components/design-system";
import type { ResultsBundle } from "@/lib/generated/types";
import {
  collectingStatement,
  countdownStatement,
  countdownText,
  dataThroughText,
  dayCounterText,
  headlineStatement,
  intervalCapsuleText,
  summarySourceNote,
  verdictLabel,
} from "@/lib/copy";
import { daysBetween, formatPct } from "@/lib/format";
import { pooledCityCount } from "@/lib/map";
import { ROUTES } from "@/lib/site";

/** 56px on phones, 80px from 640px, 96px from 1440px (PRD §7.2 item 4, DESIGN.md display). */
export const DISPLAY_CLASSES =
  "font-display text-display-sm text-porcelain tabular-nums sm:text-display xl2:text-display-xl";

/**
 * Headline block directly under the map, still on Obsidian (PRD §7.2 item 4, §5.7):
 * - estimating: the pooled effect, its interval and verdict, summary, methods agreement;
 * - collecting: "Day N of 28", no verdict;
 * - pre_launch: a countdown computed from the bundle date (static, no ticking).
 */
export function Headline({ bundle }: { bundle: ResultsBundle }) {
  return (
    <section id="headline" aria-label="Headline estimate" className="scroll-mt-80 bg-obsidian">
      <div className="mx-auto flex max-w-[1024px] flex-col items-start gap-16 px-16 pt-24 pb-90">
        {bundle.status === "estimating" && bundle.headline ? (
          <Estimating bundle={bundle} headline={bundle.headline} />
        ) : bundle.status === "pre_launch" ? (
          <PreLaunch bundle={bundle} />
        ) : (
          <Collecting bundle={bundle} />
        )}
      </div>
    </section>
  );
}

function Estimating({
  bundle,
  headline,
}: {
  bundle: ResultsBundle;
  headline: NonNullable<ResultsBundle["headline"]>;
}) {
  const display =
    headline.effect_pct === null ? verdictLabel(headline.verdict) : formatPct(headline.effect_pct);
  return (
    <>
      <p data-testid="headline-number" className={DISPLAY_CLASSES}>
        {display}
      </p>
      <p className="max-w-[640px] font-display text-product-label text-porcelain">
        {headlineStatement(pooledCityCount(bundle.cities), bundle.game)}
      </p>
      <PriceCapsule>{intervalCapsuleText(headline)}</PriceCapsule>
      <p className="max-w-[640px] text-body text-ash">
        {headline.summary.text}{" "}
        <span className="text-porcelain/80">({summarySourceNote(headline.summary.source)})</span>
      </p>
      <div className="flex flex-wrap items-center gap-16">
        <MethodsAgreementBadge agree={headline.methods_agree} />
        <span className="text-body text-ash">{dataThroughText(headline.data_through)}</span>
      </div>
    </>
  );
}

function Collecting({ bundle }: { bundle: ResultsBundle }) {
  return (
    <>
      <p data-testid="headline-number" className={DISPLAY_CLASSES}>
        {dayCounterText(bundle.days_post_launch, bundle.min_days_required)}
      </p>
      <p className="max-w-[640px] font-display text-product-label text-porcelain">
        {collectingStatement(bundle.min_days_required)}
      </p>
      {bundle.status_summary ? (
        <p className="max-w-[640px] text-body text-ash">
          {bundle.status_summary.text}{" "}
          <span className="text-porcelain/80">({summarySourceNote(bundle.status_summary.source)})</span>
        </p>
      ) : null}
      <span className="text-body text-ash">{dataThroughText(bundle.data_through)}</span>
    </>
  );
}

function PreLaunch({ bundle }: { bundle: ResultsBundle }) {
  // The bundle date, not the request time: pages are static and the pipeline publishes
  // nightly, so "as of" keeps the number honest without a ticking client-side clock.
  const asOf = bundle.generated_at.slice(0, 10);
  const days = daysBetween(asOf, bundle.launch_date);
  return (
    <>
      <p data-testid="headline-number" className={DISPLAY_CLASSES}>
        {countdownText(days)}
      </p>
      <p className="max-w-[640px] font-display text-product-label text-porcelain">
        {countdownStatement(bundle.launch_date, asOf)}
      </p>
      {bundle.status_summary ? (
        <p className="max-w-[640px] text-body text-ash">
          {bundle.status_summary.text}{" "}
          <span className="text-porcelain/80">({summarySourceNote(bundle.status_summary.source)})</span>
        </p>
      ) : (
        <p className="max-w-[640px] text-body text-ash">
          {collectingStatement(bundle.min_days_required)}
        </p>
      )}
      <BluePill href={ROUTES.gtav}>See what happened after GTA V in 2013</BluePill>
    </>
  );
}
