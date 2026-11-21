import type { Metadata } from "next";

import { DISCLAIMER } from "@/lib/copy";
import { getBundle } from "@/lib/data";
import { REPO_URL } from "@/lib/site";

export const metadata: Metadata = { title: "About" };

/** About stub: sources and attribution from the bundle, disclaimers, repo link. */
export default async function AboutPage() {
  const bundle = await getBundle();
  return (
    <main id="main" className="mx-auto flex w-full max-w-[1024px] flex-1 flex-col gap-24 px-16 py-48">
      <h1 className="font-display text-hero-product-name text-porcelain">About</h1>
      <section aria-labelledby="sources-h">
        <h2 id="sources-h" className="font-display text-product-label text-porcelain">
          Data sources and attribution
        </h2>
        <ul className="mt-12 flex flex-col gap-12 text-body">
          {bundle.sources.map((s) => (
            <li key={s.url}>
              <a href={s.url} className="text-electric-link hover:underline" rel="noopener noreferrer">
                {s.name}
              </a>
              <p className="text-ash">{s.attribution}</p>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="disclaimer-h">
        <h2 id="disclaimer-h" className="font-display text-product-label text-porcelain">
          Disclaimers
        </h2>
        <p className="mt-8 text-body text-ash">
          This site reports estimated changes in aggregate reported crime, with uncertainty
          intervals. An estimate is an association, not evidence about any individual. {DISCLAIMER}
        </p>
        <p className="mt-8 text-body">
          <a href={REPO_URL} className="text-electric-link hover:underline" rel="noopener noreferrer">
            Source code
          </a>
        </p>
      </section>
    </main>
  );
}
