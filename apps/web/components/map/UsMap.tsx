import { NewMarker } from "@/components/design-system";
import type { ResultsBundle } from "@/lib/generated/types";
import { PRODUCT_NAME, exposureLegendTitle, mapSummary, updatedText } from "@/lib/copy";
import {
  MAP_HEIGHT,
  MAP_WIDTH,
  buildStatePaths,
  exposureFill,
  exposureStep,
  exposureValue,
  exposureWindow,
  mapCities,
} from "@/lib/map";

import { MapInteractive } from "./MapInteractive";
import { MapLegend } from "./MapLegend";

export const HATCH_ID = "map-no-data-hatch";

/** State geometry is identical on every render; compute the path strings once per server. */
let statePathsCache: ReturnType<typeof buildStatePaths> | null = null;
function statePaths() {
  statePathsCache ??= buildStatePaths();
  return statePathsCache;
}

/**
 * Hero stage (PRD §7.2 item 3): product label + "Updated" marker, then the US map.
 * Server component: the state shapes render to static SVG here; only the city dots,
 * tooltip, and table toggle hydrate (MapInteractive).
 */
export function UsMap({
  bundle,
  title = PRODUCT_NAME,
  anchorPrefix,
}: {
  bundle: ResultsBundle;
  /** The page's h1 (the product name on home, the page title on /gta-v). */
  title?: string;
  /** When set, dots link to `#${anchorPrefix}${slug}` (a table row) instead of /city pages. */
  anchorPrefix?: string;
}) {
  const window = exposureWindow(bundle.status);
  const exposure = new Map(bundle.exposure.map((e) => [e.fips, e]));
  const cities = mapCities(bundle);

  const states = (
    <g aria-hidden="true" data-layer="states">
      <defs>
        <pattern id={HATCH_ID} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="6" height="6" className="fill-graphite" />
          <line x1="0" y1="0" x2="0" y2="6" className="stroke-slate" strokeWidth="1.5" />
        </pattern>
      </defs>
      {statePaths().map((s) => {
        const e = exposure.get(s.fips);
        const value = e ? exposureValue(e, window) : null;
        const step = exposureStep(value);
        return (
          <path
            key={s.fips}
            d={s.d}
            data-fips={s.fips}
            data-step={step ?? "none"}
            className="stroke-obsidian"
            strokeWidth={0.75}
            style={{ fill: step === null ? `url(#${HATCH_ID})` : exposureFill(step) }}
          >
            <title>{`${s.name}: ${value === null ? "no data" : `search interest ${value}`}`}</title>
          </path>
        );
      })}
    </g>
  );

  return (
    <section id="map" aria-labelledby="map-title" className="scroll-mt-80 bg-obsidian">
      <div className="mx-auto flex max-w-[1024px] flex-col gap-24 px-16 pt-48 pb-24">
        <header className="flex flex-col gap-8">
          <NewMarker>{updatedText(bundle.generated_at)}</NewMarker>
          <h1 id="map-title" className="font-display text-hero-product-name text-porcelain">
            {title}
          </h1>
          <p className="max-w-[640px] text-body text-ash">{exposureLegendTitle(window, bundle.game)}.</p>
        </header>
        <MapInteractive
          cities={cities}
          status={bundle.status}
          width={MAP_WIDTH}
          height={MAP_HEIGHT}
          summary={mapSummary(cities.length, window, bundle.status, bundle.game)}
          anchorPrefix={anchorPrefix}
          legend={<MapLegend window={window} status={bundle.status} />}
        >
          {states}
        </MapInteractive>
      </div>
    </section>
  );
}
