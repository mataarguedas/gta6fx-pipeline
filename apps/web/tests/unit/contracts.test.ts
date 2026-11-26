import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

import type { ResultsBundle, SeriesFile } from "@/lib/generated/types";
import { manifestSchema, resultsBundleSchema, seriesFileSchema } from "@/lib/generated/zod";

const FIXTURES = resolve(__dirname, "../../../../contracts/fixtures");

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : name.endsWith(".json") ? [full] : [];
  });
}

const load = (path: string): unknown => JSON.parse(readFileSync(path, "utf8"));
const files = walk(FIXTURES);
const rel = (p: string) => relative(FIXTURES, p);

function schemaFor(path: string) {
  const name = rel(path);
  if (name.startsWith("series/") || name.includes("/series/")) return seriesFileSchema;
  if (name.startsWith("manifest.")) return manifestSchema;
  return resultsBundleSchema;
}

describe("generated Zod schemas", () => {
  it("finds the canonical fixtures", () => {
    const names = files.map(rel);
    for (const expected of [
      "bundle.pre_launch.json",
      "bundle.collecting.json",
      "bundle.estimating.json",
      "gtav.bundle.json",
      "series/national/all_total.json",
    ]) {
      expect(names).toContain(expected);
    }
  });

  it.each(files.map((f) => [rel(f), f]))("parses fixture %s", (_name, path) => {
    const result = schemaFor(path).safeParse(load(path));
    expect(result.success, JSON.stringify(result.error?.issues?.slice(0, 3))).toBe(true);
  });

  it("parsed bundle matches the generated TypeScript type", () => {
    const parsed: ResultsBundle = resultsBundleSchema.parse(
      load(join(FIXTURES, "bundle.estimating.json")),
    ) as ResultsBundle;
    expect(parsed.status).toBe("estimating");
    expect(parsed.headline?.verdict).toBe("no_detectable_change");
    const series = seriesFileSchema.parse(
      load(join(FIXTURES, "series/national/all_total.json")),
    ) as SeriesFile;
    expect(series.length).toBeGreaterThan(28);
  });

  describe("rejects broken documents", () => {
    const base = () =>
      structuredClone(load(join(FIXTURES, "bundle.estimating.json"))) as Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

    it.each<[string, (b: Record<string, any>) => void]>([ // eslint-disable-line @typescript-eslint/no-explicit-any
      ["unknown offense", (b) => (b.offenses[0].offense = "carjacking")],
      ["unknown verdict", (b) => (b.headline.verdict = "big_jump")],
      ["missing interval", (b) => delete b.headline.ci_low],
      ["wrong schema_version", (b) => (b.schema_version = "2.0.0")],
      ["unexpected incident field", (b) => (b.cities[0].incident_address = "123 Main St")],
      ["bad date", (b) => (b.data_through = "Jan 13, 2027")],
      ["probability out of range", (b) => (b.headline.q_value = 1.7)],
    ])("%s", (_label, mutate) => {
      const broken = base();
      mutate(broken);
      expect(resultsBundleSchema.safeParse(broken).success).toBe(false);
    });

    it("rejects a series point with a non-numeric count", () => {
      const series = load(join(FIXTURES, "series/national/all_total.json")) as Record<
        string,
        unknown
      >[];
      series[0] = { ...series[0], observed: "lots" };
      expect(seriesFileSchema.safeParse(series).success).toBe(false);
    });
  });
});
