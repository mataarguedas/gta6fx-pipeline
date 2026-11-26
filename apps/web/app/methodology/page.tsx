import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { CarbonPanel } from "@/components/design-system";
import { formatDate } from "@/lib/format";
import { getBundle } from "@/lib/data";
import { ROUTES } from "@/lib/site";

export const metadata: Metadata = { title: "Methodology" };

const SECTIONS = [
  { id: "overview", title: "What is measured" },
  { id: "model-a", title: "Model A: counterfactual time series" },
  { id: "model-b", title: "Model B: interrupted time series" },
  { id: "model-c", title: "Model C: dose-response difference-in-differences" },
  { id: "placebos", title: "Placebo launch dates" },
  { id: "pooling", title: "Pooling and multiple comparisons" },
  { id: "verdicts", title: "Verdict rule" },
  { id: "limitations", title: "Limitations" },
  { id: "glossary", title: "Glossary" },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

/**
 * How every number on the site is produced (PRD §5). Written as a TSX page rather than MDX:
 * several passages quote live numbers from the bundle, and this avoids adding an MDX
 * toolchain for one page.
 */
export default async function MethodologyPage() {
  const b = await getBundle();
  const nCities = b.cities.length;
  const fpr = b.placebo ? `${Math.round(b.placebo.fpr_model_a * 100)}%` : null;
  const nPlacebos = b.placebo?.n_placebos ?? null;

  const body: Record<SectionId, ReactNode> = {
    overview: (
      <>
        <P>
          The site estimates whether reported crime in {nCities} large US cities changed after GTA 6 launched on{" "}
          {formatDate(b.launch_date)}. Each estimate compares what was reported with a modeled counterfactual: what
          would likely have been reported without the launch. The answer can be an increase, a decrease, or no
          detectable change, and every estimate is shown with its 95% interval and the date its data runs through.
        </P>
        <P>
          It measures aggregate reported crime only. It says nothing about any individual player, and an estimated
          change is an association in time, not evidence about why it happened.
        </P>
        <P>
          Estimates appear only after {b.min_days_required} complete days of post-launch data. The most recent days
          (7 by default, per city) are excluded because police reports are filed and revised late.
        </P>
      </>
    ),
    "model-a": (
      <>
        <P>
          The headline model. For each city and offense group, a structural time-series model (local linear trend,
          day-of-week pattern, annual seasonality, and holiday indicators) is fit to the daily counts before launch,
          from July 1, 2021. It then forecasts the post-launch period as if nothing had happened. Simulating that
          forecast many times gives the counterfactual band.
        </P>
        <P>
          The estimated change is the average gap between observed counts and the counterfactual, as a percentage,
          with a 95% interval from the same simulations. Low-count series (under 5 incidents a day, and homicide
          always) are modeled weekly instead of daily.
        </P>
      </>
    ),
    "model-b": (
      <P>
        A cross-check. A negative binomial regression on the counts, with the same calendar features, adds a level
        change and a slope change at the launch date. If Models A and B point the same way (or both find nothing),
        the result is marked “Methods agree”; otherwise “Methods disagree” is shown prominently, and the estimate
        deserves extra caution.
      </P>
    ),
    "model-c": (
      <>
        <P>
          A different angle. If the launch were associated with a change in crime, places where more people play
          might show a larger change. Model C uses Google Trends search interest by state as a stand-in for how much
          people play, and compares cities in high-interest and low-interest states before and after launch.
        </P>
        <P>
          City fixed effects absorb level differences between cities, and date fixed effects absorb anything that hit
          every city at once, including Thanksgiving and the winter holidays. Standard errors are clustered by state.
          The result reads as the change associated with one standard deviation higher search interest.
        </P>
        <P>
          An event-study version estimates the same relationship week by week. The weeks before launch should show
          nothing: if they do, high- and low-interest states were already drifting apart, and the pre-trend test
          flags it
          {b.did?.pretrend_p != null ? ` (current pre-trend test p = ${b.did.pretrend_p.toFixed(2)})` : ""}.
        </P>
      </>
    ),
    placebos: (
      <P>
        Model A is re-run on placebo launch dates when no game launched: the same calendar date in 2022 to 2025, plus
        20 random dates before launch
        {nPlacebos !== null ? ` (${nPlacebos} placebo dates in the current run)` : ""}. The placebo p-value is the
        share of placebo dates with a change at least as large as the real estimate. How often placebos cross the
        significance line is the method’s empirical false-positive rate{fpr ? `, currently ${fpr}` : ""}.
      </P>
    ),
    pooling: (
      <>
        <P>
          The national figure pools the city estimates with a random-effects meta-analysis (DerSimonian–Laird), which
          allows real differences between cities. Stale cities (no fresh data for more than 14 days) and cities with
          insufficient data are left out of the pool.
        </P>
        <P>
          Testing many city and offense combinations makes some false alarms likely by chance. Benjamini–Hochberg
          q-values correct for that across the whole grid.
        </P>
      </>
    ),
    verdicts: (
      <>
        <P>Each estimate gets one verdict:</P>
        <ul className="mt-8 flex list-disc flex-col gap-6 pl-20 text-body text-ash">
          <li>
            <strong className="text-porcelain">Increase</strong>: the 95% interval is entirely above zero, and the
            q-value and the placebo p-value are both below 0.05.
          </li>
          <li>
            <strong className="text-porcelain">Decrease</strong>: the 95% interval is entirely below zero, and the
            same two checks pass.
          </li>
          <li>
            <strong className="text-porcelain">No detectable change</strong>: anything else.
          </li>
          <li>
            <strong className="text-porcelain">Insufficient data</strong>: the series fails the minimum-data checks.
          </li>
        </ul>
        <P>The rule is deliberately conservative: all three checks must agree before a change is reported.</P>
      </>
    ),
    limitations: (
      <ul className="flex list-disc flex-col gap-6 pl-20 text-body text-ash">
        <li>Reported crime is not all crime: reporting practices differ between cities and change over time.</li>
        <li>
          The launch falls in the holiday season. Holiday indicators, date fixed effects, and same-date placebos
          address this, but cannot rule out every seasonal coincidence.
        </li>
        <li>Search interest is a rough stand-in for play, and it may track other differences between states.</li>
        <li>Only cities with timely, machine-readable incident data are included, so they are not a random sample.</li>
        <li>Weather is not modeled.</li>
        <li>
          Results are associations at the city and national level. They do not describe individual behavior.
        </li>
      </ul>
    ),
    glossary: (
      <dl className="grid grid-cols-1 gap-x-24 gap-y-12 text-body sm:grid-cols-[max-content_1fr]">
        {[
          ["Counterfactual", "A model’s estimate of what would have been reported without the launch."],
          ["95% interval", "The range the estimate falls in with 95% probability under the model’s assumptions."],
          ["Placebo date", "A date with no launch, used to see how often the method finds a change by chance."],
          ["Placebo p-value", "The share of placebo dates with a change at least as large as the real estimate."],
          ["q-value", "A p-value adjusted for testing many cities and offenses at once (Benjamini–Hochberg)."],
          ["Pre-trend test", "Checks that high- and low-interest states moved together before launch."],
          ["Reporting lag", "Recent days with reports still being filed; excluded from estimates."],
          ["Stale city", "A city whose data has not updated for more than 14 days; excluded from pooling."],
        ].map(([term, def]) => (
          <div key={term} className="contents">
            <dt className="text-body-strong text-porcelain">{term}</dt>
            <dd className="text-ash">{def}</dd>
          </div>
        ))}
      </dl>
    ),
  };

  return (
    <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
      <div className="mx-auto flex w-full max-w-[1024px] flex-col gap-24 px-16 pt-48 pb-90">
        <header className="flex flex-col gap-12">
          <h1 className="font-display text-hero-product-name text-porcelain">Methodology</h1>
          <p className="max-w-[680px] text-body text-ash">
            Three complementary models, checked against placebo dates and corrected for multiple comparisons. The
            source code is linked from the <Link href={ROUTES.about} className="text-electric-link underline underline-offset-2">About</Link> page.
          </p>
        </header>
        <nav aria-label="On this page" className="rounded-cards bg-graphite p-24 shadow-subtle">
          <ol className="grid grid-cols-1 gap-x-24 gap-y-6 text-body sm:grid-cols-2">
            {SECTIONS.map((s) => (
              <li key={s.id}>
                <a href={`#${s.id}`} className="text-electric-link hover:underline">
                  {s.title}
                </a>
              </li>
            ))}
          </ol>
        </nav>
        {SECTIONS.map((s) => (
          <CarbonPanel key={s.id} id={s.id} title={s.title}>
            {body[s.id]}
          </CarbonPanel>
        ))}
      </div>
    </main>
  );
}

function P({ children }: { children: ReactNode }) {
  return <p className="mt-12 max-w-[720px] text-body text-ash first:mt-0">{children}</p>;
}
