import { LocalNav } from "@/components/design-system";
import { UsMap } from "@/components/map/UsMap";
import { Headline } from "@/components/sections/Headline";
import { ResultsPanels } from "@/components/sections/Panels";
import { PRODUCT_NAME } from "@/lib/copy";
import { getBundle, getGtavBundle, getSeries } from "@/lib/data";
import { HOME_SECTIONS, ROUTES } from "@/lib/site";

/**
 * Home, top to bottom (PRD §7.2): local nav → hero map → headline number (Obsidian),
 * then the Carbon panels: counterfactual, offenses, cities, methods, GTA V teaser.
 */
export default async function HomePage() {
  const [bundle, gtav, series] = await Promise.all([
    getBundle(),
    getGtavBundle(),
    getSeries("national", "all_total"),
  ]);
  return (
    <>
      <LocalNav
        label={PRODUCT_NAME}
        links={HOME_SECTIONS}
        cta={{ href: ROUTES.methodology, label: "Read the methodology" }}
      />
      <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
        <UsMap bundle={bundle} />
        <Headline bundle={bundle} />
        <ResultsPanels bundle={bundle} series={series} gtav={gtav} />
      </main>
    </>
  );
}
