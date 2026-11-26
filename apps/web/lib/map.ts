/**
 * Pure helpers for the home-page US map (PRD §7.2 item 3): projection, state paths,
 * the exposure ramp, and the city-dot encoding. No React here, so every rule is unit-tested.
 *
 * Geometry is computed on the server: the us-atlas TopoJSON is imported from node_modules
 * (bundled locally, never fetched at runtime) and only the projected SVG path strings reach
 * the page. d3-geo and topojson-client never ship to the browser.
 */

import { geoAlbersUsa, geoPath } from "d3-geo";
import type { FeatureCollection, Geometry } from "geojson";
import { feature } from "topojson-client";
import type { GeometryCollection, Topology } from "topojson-specification";
import statesTopology from "us-atlas/states-10m.json";

import type { AppStatus, City, ExposureState, ResultsBundle, Verdict } from "@/lib/generated/types";

// ------------------------------------------------------------------ geometry

/** us-atlas' standard Albers USA frame (the same one its pre-projected files use). */
export const MAP_WIDTH = 975;
export const MAP_HEIGHT = 610;

const projection = geoAlbersUsa().scale(1300).translate([MAP_WIDTH / 2, MAP_HEIGHT / 2]);

export interface StatePath {
  fips: string;
  name: string;
  d: string;
}

type StateProps = { name: string };

/** One SVG path per state + DC, projected with geoAlbersUsa. Territories (no projection) are dropped. */
export function buildStatePaths(): StatePath[] {
  const topo = statesTopology as unknown as Topology<{ states: GeometryCollection<StateProps> }>;
  const fc = feature(topo, topo.objects.states) as unknown as FeatureCollection<Geometry, StateProps>;
  // One decimal is sub-pixel at this scale and keeps the HTML small.
  const path = geoPath(projection).digits(1);
  return fc.features
    .map((f) => ({ fips: String(f.id), name: f.properties.name, d: path(f) ?? "" }))
    .filter((s) => s.d !== "")
    .sort((a, b) => a.fips.localeCompare(b.fips));
}

/** [x, y] in the map frame, or null outside the Albers USA extent. */
export function projectLonLat(lon: number, lat: number): [number, number] | null {
  const p = projection([lon, lat]);
  return p ? [Math.round(p[0] * 10) / 10, Math.round(p[1] * 10) / 10] : null;
}

// ------------------------------------------------------------------ exposure (choropleth)

export type ExposureWindow = "pre" | "post";

/** Before launch there is no post-launch interest yet, so the map shows the anticipation window. */
export function exposureWindow(status: AppStatus): ExposureWindow {
  return status === "pre_launch" ? "pre" : "post";
}

export function exposureValue(state: ExposureState, window: ExposureWindow): number | null {
  return window === "pre" ? state.interest_pre : state.interest_post;
}

/** Google Trends interest is 0–100; the ramp has 5 equal steps. */
export const EXPOSURE_STEPS = [
  { low: 0, high: 20 },
  { low: 20, high: 40 },
  { low: 40, high: 60 },
  { low: 60, high: 80 },
  { low: 80, high: 100 },
] as const;

/** Index into EXPOSURE_STEPS, or null for missing data (never imputed as 0, PRD §4.5). */
export function exposureStep(value: number | null): number | null {
  if (value === null || !Number.isFinite(value)) return null;
  const v = Math.min(100, Math.max(0, value));
  return Math.min(EXPOSURE_STEPS.length - 1, Math.floor(v / 20));
}

/** Porcelain share at the top step. Full Porcelain states outshone the Ash and Yellow dots. */
export const EXPOSURE_RAMP_MAX = 80;

/**
 * Steel → Porcelain ramp built from the design tokens with color-mix, so no raw color
 * value appears outside app/globals.css. The top step stops at 80% Porcelain so the
 * verdict dots keep contrast against the brightest states.
 */
export function exposureFill(step: number): string {
  const pct = Math.round((step / (EXPOSURE_STEPS.length - 1)) * EXPOSURE_RAMP_MAX);
  return `color-mix(in oklab, var(--color-porcelain) ${pct}%, var(--color-steel))`;
}

// ------------------------------------------------------------------ city dots

export type DotTone = "decrease" | "no-change" | "increase" | "neutral" | "stale";

export interface DotStyle {
  tone: DotTone;
  /** Tailwind token classes for the circle (fill, stroke, opacity). */
  className: string;
  hollow: boolean;
}

const VERDICT_TONE: Record<Verdict, DotTone> = {
  decrease: "decrease",
  increase: "increase",
  no_detectable_change: "no-change",
  insufficient_data: "no-change",
};

const TONE_CLASS: Record<DotTone, string> = {
  decrease: "fill-data-decrease stroke-obsidian",
  "no-change": "fill-data-no-change stroke-obsidian",
  increase: "fill-data-increase stroke-obsidian",
  neutral: "fill-transparent stroke-porcelain",
  stale: "fill-transparent stroke-ash opacity-60",
};

/**
 * Dot encoding (PRD §7.2, §7.4): verdict colors only while estimating; neutral Porcelain
 * outlines before that; stale cities are greyed, hollow, and dimmed whatever their verdict.
 */
export function dotStyle(input: { status: AppStatus; verdict: Verdict | null; stale: boolean }): DotStyle {
  let tone: DotTone;
  if (input.status !== "estimating") tone = "neutral";
  else if (input.stale) tone = "stale";
  else tone = input.verdict ? VERDICT_TONE[input.verdict] : "no-change";
  return { tone, className: TONE_CLASS[tone], hollow: tone === "neutral" || tone === "stale" };
}

/** Dot area ∝ population (radius ∝ √population), with a floor so small cities stay clickable. */
export function dotRadius(population: number, maxPopulation: number, maxRadius = 28, minRadius = 5): number {
  if (maxPopulation <= 0 || population <= 0) return minRadius;
  const r = maxRadius * Math.sqrt(population / maxPopulation);
  return Math.round(Math.max(minRadius, r) * 10) / 10;
}

export interface MapCity {
  slug: string;
  name: string;
  state: string;
  population: number;
  x: number;
  y: number;
  r: number;
  stale: boolean;
  dataThrough: string;
  effect: City["overall"];
  style: DotStyle;
}

/**
 * Cities placed on the map, largest first. This is both the paint order (small dots stay on
 * top of large ones) and the keyboard focus order (PRD §7.3: descending population).
 */
export function mapCities(bundle: Pick<ResultsBundle, "cities" | "status">): MapCity[] {
  const maxPop = Math.max(0, ...bundle.cities.map((c) => c.population));
  return [...bundle.cities]
    .sort((a, b) => b.population - a.population || a.name.localeCompare(b.name))
    .flatMap((c) => {
      const p = projectLonLat(c.lon, c.lat);
      if (!p) return [];
      const effect = bundle.status === "estimating" ? c.overall : null;
      return [
        {
          slug: c.slug,
          name: c.name,
          state: c.state,
          population: c.population,
          x: p[0],
          y: p[1],
          r: dotRadius(c.population, maxPop),
          stale: c.stale,
          dataThrough: c.data_through,
          effect,
          style: dotStyle({ status: bundle.status, verdict: effect?.verdict ?? null, stale: c.stale }),
        },
      ];
    });
}

/** Cities that enter the pooled national estimate: fresh and with an estimate (PRD §5.6, §7.4). */
export function pooledCityCount(cities: readonly City[]): number {
  return cities.filter((c) => !c.stale && c.overall && c.overall.verdict !== "insufficient_data").length;
}
