import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { VerdictBadge } from "@/components/design-system";
import { collectingStatement, dataThroughText, estimateText } from "@/lib/copy";
import { getBundle } from "@/lib/data";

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

/** City stub: the full page (charts, offense grid) lands in Prompt 19. */
export default async function CityPage({ params }: PageProps<"/city/[slug]">) {
  const { slug } = await params;
  const bundle = await getBundle();
  const city = bundle.cities.find((c) => c.slug === slug);
  if (!city) notFound();
  return (
    <main id="main" className="mx-auto flex w-full max-w-[1024px] flex-1 flex-col gap-12 px-16 py-48">
      <h1 className="font-display text-hero-product-name text-porcelain">{city.name}</h1>
      {city.overall ? (
        <div className="flex flex-wrap items-center gap-12 text-body text-porcelain">
          <span>{estimateText(city.overall)}</span>
          <VerdictBadge verdict={city.overall.verdict} />
        </div>
      ) : (
        <p className="text-body text-ash">{collectingStatement(bundle.min_days_required)}</p>
      )}
      <p className="text-body text-ash">
        {dataThroughText(city.data_through)}
        {city.stale ? " · Stale data" : ""}
      </p>
    </main>
  );
}
