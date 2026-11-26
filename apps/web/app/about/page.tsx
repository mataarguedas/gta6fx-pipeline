import type { Metadata } from "next";
import Link from "next/link";

import { CarbonPanel } from "@/components/design-system";
import { DISCLAIMER } from "@/lib/copy";
import { getBundle } from "@/lib/data";
import { REPO_URL, ROUTES } from "@/lib/site";

export const metadata: Metadata = { title: "About" };

/** Sources and attribution (from the bundle), data handling, disclaimers, author, repo (PRD §7.1). */
export default async function AboutPage() {
  const bundle = await getBundle();
  return (
    <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
      <div className="mx-auto flex w-full max-w-[1024px] flex-col gap-24 px-16 pt-48 pb-90">
        <header className="flex flex-col gap-12">
          <h1 className="font-display text-hero-product-name text-porcelain">About</h1>
          <p className="max-w-[680px] text-body text-ash">
            GTA 6 Effect Tracker is an independent portfolio project that estimates whether reported crime in large US
            cities changed after the game launched, in either direction, with uncertainty intervals. See the{" "}
            <Link href={ROUTES.methodology} className="text-electric-link underline underline-offset-2">
              methodology
            </Link>{" "}
            for how.
          </p>
        </header>

        <CarbonPanel id="sources" title="Data sources and attribution">
          <ul className="flex flex-col gap-16 text-body">
            {bundle.sources.map((s) => (
              <li key={s.url}>
                <a href={s.url} className="text-electric-link hover:underline" rel="noopener noreferrer">
                  {s.name}
                </a>
                <p className="mt-2 text-ash">{s.attribution}</p>
              </li>
            ))}
          </ul>
        </CarbonPanel>

        <CarbonPanel id="data-handling" title="How the data is handled">
          <ul className="flex list-disc flex-col gap-6 pl-20 text-body text-ash">
            <li>Incident records are pulled nightly and reduced to daily counts per offense group on our server.</li>
            <li>Only aggregated counts and model results are published. No incident rows, addresses, or locations.</li>
            <li>Summaries are generated once per nightly run from the published numbers, and checked against them.</li>
            <li>The site has no accounts, no tracking of individual visitors, and no comments.</li>
          </ul>
        </CarbonPanel>

        <CarbonPanel id="disclaimers" title="Disclaimers">
          <p className="max-w-[720px] text-body text-ash">
            Every figure is an estimate with a 95% interval. An estimated change describes aggregate reported crime
            and is an association in time, not evidence about any individual or about why a change happened.
          </p>
          <p className="mt-12 text-body text-ash">
            {DISCLAIMER} Game names are used as plain text for identification only.
          </p>
        </CarbonPanel>

        <CarbonPanel id="author" title="Author and source code">
          <p className="text-body text-ash">Built by Emmanuel (S&amp;HWARE) as a portfolio project.</p>
          <p className="mt-12 text-body">
            <a href={REPO_URL} className="text-electric-link hover:underline" rel="noopener noreferrer">
              Source code
            </a>
          </p>
        </CarbonPanel>
      </div>
    </main>
  );
}
