import type { Metadata } from "next";

import { LocalNav } from "@/components/design-system";
import { UsMap } from "@/components/map/UsMap";
import { Headline } from "@/components/sections/Headline";
import { ResultsPanels } from "@/components/sections/Panels";
import { getGtavBundle, getSeries } from "@/lib/data";
import { HOME_SECTIONS, ROUTES } from "@/lib/site";

export const metadata: Metadata = { title: "GTA V (2013)" };

const GTAV_TITLE = "What happened after GTA V (2013)";

/**
 * The 2013 historical analog (PRD §1.1 G4, §7.1): the home layout fed by the GTA V bundle.
 * It is always "estimating", so there is no countdown or collecting state. Map dots link to
 * this page's city table, because /city pages show GTA 6 results.
 */
export default async function GtavPage() {
  const [bundle, series] = await Promise.all([getGtavBundle(), getSeries("national", "all_total", "GTAV")]);
  return (
    <>
      <LocalNav label="GTA V (2013)" links={HOME_SECTIONS} cta={{ href: ROUTES.methodology, label: "Read the methodology" }} />
      <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
        <UsMap bundle={bundle} title={GTAV_TITLE} anchorPrefix="gtav-city-" />
        <Headline bundle={bundle} />
        <ResultsPanels bundle={bundle} series={series} />
      </main>
    </>
  );
}
