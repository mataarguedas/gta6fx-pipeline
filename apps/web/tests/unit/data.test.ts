import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ cacheLife: vi.fn(), cacheTag: vi.fn(), revalidateTag: vi.fn() }));

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { cacheTag } from "next/cache";

import { DataError, getBundle, getGtavBundle, getManifest, getSeries } from "@/lib/data";

const FIXTURES = resolve(__dirname, "../../../../contracts/fixtures");
const fixture = (name: string) => JSON.parse(readFileSync(resolve(FIXTURES, name), "utf8"));

beforeEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());

describe("fixture mode", () => {
  beforeEach(() => vi.stubEnv("DATA_SOURCE", "fixture"));

  it.each(["pre_launch", "collecting", "estimating"] as const)("loads the %s bundle", async (state) => {
    vi.stubEnv("FIXTURE_STATE", state);
    const b = await getBundle();
    expect(b.status).toBe(state);
    expect(b.game).toBe("GTA6");
  });

  it("loads the GTA V bundle, manifest, and series", async () => {
    expect((await getGtavBundle()).game).toBe("GTAV");
    expect((await getManifest()).schema_version).toBe("1.0.0");
    const s = await getSeries("national", "all_total");
    expect(s?.length).toBeGreaterThan(28);
    expect(await getSeries("chicago", "homicide")).toBeNull();
  });

  it.each([
    ["estimating", "2027-01-20"],
    ["collecting", "2026-12-06"],
    ["pre_launch", "2026-11-15"],
  ] as const)("serves the %s national series (ends on its run date)", async (state, lastDate) => {
    vi.stubEnv("FIXTURE_STATE", state);
    const s = await getSeries("national", "all_total");
    expect(s?.at(-1)?.date).toBe(lastDate);
  });

  it("serves the GTA V series from gtav/series", async () => {
    vi.stubEnv("FIXTURE_STATE", "collecting"); // GTA V ignores the GTA 6 state
    const s = await getSeries("national", "all_total", "GTAV");
    expect(s?.[0].date).toBe("2013-06-01");
    expect(s?.some((p) => p.is_lag_buffer)).toBe(false);
    // City series are GTA 6 estimating only.
    expect(await getSeries("chicago", "all_total", "GTAV")).toBeNull();
  });

  it("rejects an unknown FIXTURE_STATE", async () => {
    vi.stubEnv("FIXTURE_STATE", "bogus");
    await expect(getBundle()).rejects.toThrow(DataError);
  });

  it("tags every read for on-demand revalidation", async () => {
    await getBundle();
    expect(cacheTag).toHaveBeenCalledWith("bundle");
  });
});

describe("remote mode", () => {
  beforeEach(() => {
    vi.stubEnv("DATA_SOURCE", "remote");
    vi.stubEnv("DATA_BASE_URL", "https://data.test/v1/latest/");
  });

  function stubFetch(body: unknown, status = 200) {
    const fn = vi.fn(async () => new Response(JSON.stringify(body), { status }));
    vi.stubGlobal("fetch", fn);
    return fn;
  }

  it("fetches and validates the bundle", async () => {
    const fetchMock = stubFetch(fixture("bundle.estimating.json"));
    const b = await getBundle();
    expect(b.headline?.verdict).toBe("no_detectable_change");
    expect(fetchMock).toHaveBeenCalledWith("https://data.test/v1/latest/bundle.json", expect.anything());
  });

  it("fetches GTA V and series paths", async () => {
    const fetchMock = stubFetch(fixture("series/national/all_total.json"));
    await getSeries("national", "all_total", "GTAV");
    expect(fetchMock).toHaveBeenCalledWith(
      "https://data.test/v1/latest/gtav/series/national/all_total.json",
      expect.anything(),
    );
  });

  it("throws on an invalid payload (so ISR keeps the last good page)", async () => {
    const broken = fixture("bundle.estimating.json");
    broken.headline.verdict = "big_jump";
    stubFetch(broken);
    await expect(getBundle()).rejects.toThrow(DataError);
  });

  it("throws on HTTP errors", async () => {
    stubFetch({}, 500);
    await expect(getBundle()).rejects.toThrow(/HTTP 500/);
  });

  it("returns null for a missing series but throws for a missing bundle", async () => {
    stubFetch({}, 404);
    expect(await getSeries("chicago", "robbery")).toBeNull();
    await expect(getBundle()).rejects.toThrow(/not found/);
  });

  it("refuses unsafe series scopes", async () => {
    stubFetch([]);
    await expect(getSeries("../secrets", "robbery")).rejects.toThrow(DataError);
  });

  it("requires DATA_BASE_URL", async () => {
    vi.stubEnv("DATA_BASE_URL", "");
    await expect(getBundle()).rejects.toThrow(/DATA_BASE_URL/);
  });
});
