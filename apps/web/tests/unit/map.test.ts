import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { AppStatus, ResultsBundle, Verdict } from "@/lib/generated/types";
import {
  EXPOSURE_RAMP_MAX,
  EXPOSURE_STEPS,
  MAP_HEIGHT,
  MAP_WIDTH,
  buildStatePaths,
  dotRadius,
  dotStyle,
  exposureFill,
  exposureStep,
  exposureValue,
  exposureWindow,
  mapCities,
  pooledCityCount,
  projectLonLat,
} from "@/lib/map";

const FIXTURES = resolve(__dirname, "../../../../contracts/fixtures");
const load = (name: string) => JSON.parse(readFileSync(resolve(FIXTURES, name), "utf8")) as ResultsBundle;

describe("state geometry", () => {
  const paths = buildStatePaths();

  it("has the 50 states and DC, and drops territories", () => {
    expect(paths).toHaveLength(51);
    const fips = paths.map((p) => p.fips);
    expect(fips).toContain("11"); // DC is its own "state" (PRD §4.5)
    expect(fips).toContain("02"); // Alaska inset
    expect(fips).toContain("15"); // Hawaii inset
    expect(fips).not.toContain("72"); // Puerto Rico has no Albers USA projection
    for (const p of paths) expect(p.d).toMatch(/^M[\d.,-]+/);
  });

  it("matches every exposure FIPS in the fixtures", () => {
    const fips = new Set(paths.map((p) => p.fips));
    for (const e of load("bundle.estimating.json").exposure) expect(fips.has(e.fips)).toBe(true);
  });

  it("projects cities inside the frame and rejects points outside the US", () => {
    for (const [lon, lat] of [
      [-87.63, 41.88], // Chicago
      [-157.86, 21.31], // Honolulu (inset)
      [-149.9, 61.22], // Anchorage (inset)
    ]) {
      const p = projectLonLat(lon, lat);
      expect(p).not.toBeNull();
      expect(p![0]).toBeGreaterThan(0);
      expect(p![0]).toBeLessThan(MAP_WIDTH);
      expect(p![1]).toBeGreaterThan(0);
      expect(p![1]).toBeLessThan(MAP_HEIGHT);
    }
    expect(projectLonLat(-0.13, 51.5)).toBeNull(); // London
  });
});

describe("exposure ramp", () => {
  it("uses the pre-launch window only before launch", () => {
    expect(exposureWindow("pre_launch")).toBe("pre");
    expect(exposureWindow("collecting")).toBe("post");
    expect(exposureWindow("estimating")).toBe("post");
    const s = { state: "TX", fips: "48", interest_pre: 61, interest_post: 74, z: 0.8 };
    expect(exposureValue(s, "pre")).toBe(61);
    expect(exposureValue(s, "post")).toBe(74);
  });

  it.each([
    [null, null],
    [Number.NaN, null],
    [0, 0],
    [19.9, 0],
    [20, 1],
    [59, 2],
    [79.99, 3],
    [80, 4],
    [100, 4],
    [130, 4],
    [-5, 0],
  ] as const)("interest %s → step %s", (value, step) => {
    expect(exposureStep(value)).toBe(step);
  });

  it("missing data is never imputed as the lowest step", () => {
    expect(exposureStep(null)).not.toBe(0);
  });

  it("ramps Steel → Porcelain from tokens, without raw colors", () => {
    const fills = EXPOSURE_STEPS.map((_, i) => exposureFill(i));
    expect(fills[0]).toBe("color-mix(in oklab, var(--color-porcelain) 0%, var(--color-steel))");
    expect(fills.at(-1)).toContain(`var(--color-porcelain) ${EXPOSURE_RAMP_MAX}%`);
    for (const f of fills) expect(f).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    const pcts = fills.map((f) => Number(/(\d+)%/.exec(f)![1]));
    expect(pcts).toEqual([...pcts].sort((a, b) => a - b)); // monotonic: lighter = higher interest
  });
});

describe("dot color mapping (verdict × stale × status → token)", () => {
  const VERDICTS: (Verdict | null)[] = ["increase", "decrease", "no_detectable_change", "insufficient_data", null];

  const expected = (status: AppStatus, verdict: Verdict | null, stale: boolean) => {
    if (status !== "estimating") return { tone: "neutral", cls: "stroke-porcelain", hollow: true };
    if (stale) return { tone: "stale", cls: "stroke-ash", hollow: true };
    if (verdict === "increase") return { tone: "increase", cls: "fill-data-increase", hollow: false };
    if (verdict === "decrease") return { tone: "decrease", cls: "fill-data-decrease", hollow: false };
    return { tone: "no-change", cls: "fill-data-no-change", hollow: false };
  };

  const rows = (["pre_launch", "collecting", "estimating"] as const).flatMap((status) =>
    VERDICTS.flatMap((verdict) => [false, true].map((stale) => [status, verdict, stale] as const)),
  );

  it.each(rows)("%s / %s / stale=%s", (status, verdict, stale) => {
    const got = dotStyle({ status, verdict, stale });
    const want = expected(status, verdict, stale);
    expect(got.tone).toBe(want.tone);
    expect(got.className).toContain(want.cls);
    expect(got.hollow).toBe(want.hollow);
  });

  it("stale dots are dimmed and never carry a verdict color", () => {
    for (const verdict of VERDICTS) {
      const s = dotStyle({ status: "estimating", verdict, stale: true });
      expect(s.className).toContain("opacity-60");
      expect(s.className).not.toMatch(/data-(increase|decrease)/);
    }
  });
});

describe("dot size", () => {
  it("area is proportional to population above the floor", () => {
    const big = dotRadius(8_000_000, 8_000_000);
    const quarter = dotRadius(2_000_000, 8_000_000);
    expect(big).toBe(28);
    expect(quarter).toBeCloseTo(14, 1); // √(1/4) of the radius = 1/4 of the area
  });

  it("keeps a minimum radius for small or invalid populations", () => {
    expect(dotRadius(10_000, 8_000_000)).toBe(5);
    expect(dotRadius(0, 8_000_000)).toBe(5);
    expect(dotRadius(100, 0)).toBe(5);
  });
});

describe("mapCities", () => {
  it("orders cities by descending population (paint and focus order)", () => {
    const cities = mapCities(load("bundle.estimating.json"));
    const pops = cities.map((c) => c.population);
    expect(pops).toEqual([...pops].sort((a, b) => b - a));
    expect(cities[0].slug).toBe("new-york");
  });

  it("carries effects only while estimating", () => {
    const est = mapCities(load("bundle.estimating.json"));
    expect(est.find((c) => c.slug === "austin")!.style.tone).toBe("increase");
    expect(est.find((c) => c.slug === "los-angeles")!.style.tone).toBe("decrease");
    expect(est.find((c) => c.slug === "philadelphia")!.style.tone).toBe("stale");
    for (const name of ["bundle.collecting.json", "bundle.pre_launch.json"]) {
      for (const c of mapCities(load(name))) {
        expect(c.effect).toBeNull();
        expect(c.style.tone).toBe("neutral");
      }
    }
  });

  it("counts pooled cities: fresh and estimable only", () => {
    // 10 fixture cities: Philadelphia is stale, Denver has insufficient data.
    expect(pooledCityCount(load("bundle.estimating.json").cities)).toBe(8);
    expect(pooledCityCount(load("bundle.collecting.json").cities)).toBe(0);
  });
});
