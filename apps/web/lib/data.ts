/**
 * The web app's only data source: the published JSON (CLAUDE.md §1 rule 6, PRD §8.4).
 *
 * - `DATA_SOURCE=remote` (default): fetch `${DATA_BASE_URL}/{bundle,gtav/bundle,manifest,
 *   series/...}.json`, cached with `'use cache'` for 6 hours and tagged `bundle`, so the
 *   pipeline's POST /api/revalidate refreshes it on demand.
 * - `DATA_SOURCE=fixture`: read `contracts/fixtures` (bundle chosen by `FIXTURE_STATE`:
 *   pre_launch | collecting | estimating) for local dev, tests, and preview deploys.
 *
 * Every payload is validated with the generated Zod schemas. Invalid or unreachable data
 * throws: the cached entry is not replaced, so ISR keeps serving the last good page.
 *
 * PRD §8.4 describes `fetch(url, { next: { revalidate, tags } })`. With Cache Components
 * (next.config `cacheComponents: true`) fetch is not cached by default; the equivalent is
 * `'use cache'` + `cacheLife` + `cacheTag`, used below.
 */

import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

import { cacheLife, cacheTag } from "next/cache";
import type { ZodType } from "zod";

import type { AppStatus, Manifest, OffenseGroup, ResultsBundle, SeriesFile } from "@/lib/generated/types";
import { manifestSchema, resultsBundleSchema, seriesFileSchema } from "@/lib/generated/zod";

import { BUNDLE_TAG } from "@/lib/revalidate";

export { BUNDLE_TAG };
export const REVALIDATE_SECONDS = 21_600; // 6 hours (PRD §8.4)
const CACHE_LIFE = { stale: 300, revalidate: REVALIDATE_SECONDS, expire: 30 * 86_400 };

export const FIXTURE_STATES = ["pre_launch", "collecting", "estimating"] as const satisfies readonly AppStatus[];
export type FixtureState = (typeof FIXTURE_STATES)[number];

const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

export class DataError extends Error {}

export type DataSource = "remote" | "fixture";

export function dataSource(): DataSource {
  const v = process.env.DATA_SOURCE ?? "remote";
  if (v !== "remote" && v !== "fixture") throw new DataError(`DATA_SOURCE must be remote|fixture, got ${v}`);
  return v;
}

export function fixtureState(): FixtureState {
  const v = process.env.FIXTURE_STATE ?? "estimating";
  if (!(FIXTURE_STATES as readonly string[]).includes(v)) {
    throw new DataError(`FIXTURE_STATE must be one of ${FIXTURE_STATES.join(", ")}, got ${v}`);
  }
  return v as FixtureState;
}

function fixtureDir(): string {
  // Fixture mode only (dev, tests, previews): keep the whole repo out of the server trace.
  return resolve(/*turbopackIgnore: true*/ process.cwd(), process.env.FIXTURE_DIR ?? "../../contracts/fixtures");
}

function baseUrl(): string {
  const base = process.env.DATA_BASE_URL;
  if (!base) throw new DataError("DATA_BASE_URL is not set (or use DATA_SOURCE=fixture)");
  return base.replace(/\/+$/, "");
}

function validate<T>(schema: ZodType, raw: unknown, what: string): T {
  const parsed = schema.safeParse(raw);
  if (!parsed.success) {
    const issues = parsed.error.issues.slice(0, 3).map((i) => `${i.path.join(".")}: ${i.message}`);
    console.error(`[data] invalid ${what}: ${issues.join("; ")}`);
    throw new DataError(`invalid ${what}`);
  }
  return parsed.data as T;
}

/** Raw JSON for a published path, or null when the document does not exist. */
async function loadJson(path: string, fixturePath: string): Promise<unknown | null> {
  if (dataSource() === "fixture") {
    try {
      return JSON.parse(await readFile(resolve(fixtureDir(), fixturePath), "utf8"));
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
      throw err;
    }
  }
  const url = `${baseUrl()}/${path}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  if (res.status === 404) return null;
  if (!res.ok) {
    console.error(`[data] ${path}: HTTP ${res.status}`);
    throw new DataError(`fetch ${path} failed with HTTP ${res.status}`);
  }
  return res.json();
}

async function required<T>(schema: ZodType, path: string, fixturePath: string): Promise<T> {
  const raw = await loadJson(path, fixturePath);
  if (raw === null) throw new DataError(`${path} not found`);
  return validate<T>(schema, raw, path);
}

export async function getBundle(): Promise<ResultsBundle> {
  "use cache";
  cacheLife(CACHE_LIFE);
  cacheTag(BUNDLE_TAG);
  const state = dataSource() === "fixture" ? fixtureState() : null;
  return required<ResultsBundle>(resultsBundleSchema, "bundle.json", `bundle.${state}.json`);
}

export async function getGtavBundle(): Promise<ResultsBundle> {
  "use cache";
  cacheLife(CACHE_LIFE);
  cacheTag(BUNDLE_TAG);
  return required<ResultsBundle>(resultsBundleSchema, "gtav/bundle.json", "gtav.bundle.json");
}

export async function getManifest(): Promise<Manifest> {
  "use cache";
  cacheLife(CACHE_LIFE);
  cacheTag(BUNDLE_TAG);
  // Only an estimating manifest fixture exists; it stands in for every state.
  return required<Manifest>(manifestSchema, "manifest.json", "manifest.estimating.json");
}

/**
 * Fixture layout: GTA 6 estimating series under series/ (national + 3 cities), the other
 * two states' national series under {state}/series/, GTA V under gtav/series/.
 */
function seriesFixturePath(path: string, game: "GTA6" | "GTAV"): string {
  if (game === "GTAV") return path; // already gtav/series/...
  const state = fixtureState();
  return state === "estimating" ? path : `${state}/${path}`;
}

/** One series file, or null if it is not published (e.g. an offense a city cannot map). */
export async function getSeries(
  scope: string,
  offense: OffenseGroup,
  game: "GTA6" | "GTAV" = "GTA6",
): Promise<SeriesFile | null> {
  "use cache";
  cacheLife(CACHE_LIFE);
  cacheTag(BUNDLE_TAG);
  if (scope !== "national" && !SLUG.test(scope)) throw new DataError(`bad series scope ${scope}`);
  const prefix = game === "GTAV" ? "gtav/" : "";
  const path = `${prefix}series/${scope}/${offense}.json`;
  const raw = await loadJson(path, seriesFixturePath(path, game));
  return raw === null ? null : validate<SeriesFile>(seriesFileSchema, raw, path);
}
