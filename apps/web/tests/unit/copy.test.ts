import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { describe, expect, it } from "vitest";

import {
  BANNED_TERMS,
  BannedCopyError,
  DISCLAIMER,
  collectingStatement,
  countdownStatement,
  countdownText,
  dayCounterText,
  estimateText,
  findBanned,
  guard,
  headlineStatement,
  exposureLegendTitle,
  intervalCapsuleText,
  mapSummary,
  methodsAgreementLabel,
  summarySourceNote,
  verdictDescription,
  verdictLabel,
} from "@/lib/copy";
import type { Verdict } from "@/lib/generated/types";

const WEB = resolve(__dirname, "../..");
const REPO = resolve(WEB, "../..");
const VERDICTS: Verdict[] = ["increase", "decrease", "no_detectable_change", "insufficient_data"];

describe("guard", () => {
  it.each(["The launch caused a rise", "This proves it", "Because of GTA, crime", "GTA 6 is making people"])(
    "rejects %j",
    (text) => expect(() => guard(text)).toThrow(BannedCopyError),
  );
  it("passes neutral wording and respects word boundaries", () => {
    expect(guard("No detectable change, because data are noisy")).toContain("because");
    expect(findBanned("a causal-inference model")).toEqual([]);
  });
});

describe("banned-terms list", () => {
  it("matches the pipeline's summary guardrails (config/summaries.yaml)", () => {
    const yaml = readFileSync(join(REPO, "pipeline/src/gta6fx/config/summaries.yaml"), "utf8");
    const block = yaml.split("banned_terms:")[1].split(/\n\S/)[0];
    const terms = [...block.matchAll(/^\s+-\s+(.+?)\s*$/gm)].map((m) => m[1]);
    expect([...BANNED_TERMS].sort()).toEqual(terms.sort());
  });
});

describe("result phrases", () => {
  it.each(VERDICTS)("verdict %s has a label and a description", (v) => {
    expect(verdictLabel(v)).toBeTruthy();
    expect(verdictDescription(v)).toBeTruthy();
  });

  it("never shows a bare estimate", () => {
    const e = { effect_pct: -1.2, ci_low: -3.8, ci_high: 1.5, verdict: "no_detectable_change" as const };
    expect(estimateText(e)).toBe("−1.2% (95% interval −3.8% to +1.5%)");
    expect(intervalCapsuleText(e)).toBe("95% interval −3.8% to +1.5% · No detectable change");
    const none = { effect_pct: null, ci_low: null, ci_high: null, verdict: "insufficient_data" as const };
    expect(estimateText(none)).toBe("Insufficient data");
  });

  it("status and agreement phrases", () => {
    expect(dayCounterText(9, 28)).toBe("Day 9 of 28");
    expect(collectingStatement(28)).toBe(
      "Collecting post-launch data. Estimates appear after 28 complete days.",
    );
    expect(headlineStatement(21)).toBe(
      "Estimated change in reported crime across 21 US cities since GTA 6 launched.",
    );
    expect(methodsAgreementLabel(false)).toBe("Methods disagree");
    expect(methodsAgreementLabel(true)).toBe("Methods agree");
    expect(methodsAgreementLabel(null)).toBe("Methods not compared");
    expect(DISCLAIMER).toMatch(/Not affiliated with Rockstar Games or Take-Two Interactive/);
  });
});

// ------------------------------------------------------------------ copy scans (CLAUDE.md §5)

function walk(dir: string, exts: string[]): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (["node_modules", ".next", "generated", "test-results", "playwright-report"].includes(name)) return [];
    return statSync(full).isDirectory() ? walk(full, exts) : exts.some((e) => name.endsWith(e)) ? [full] : [];
  });
}

/** String literals and JSX text in a source file (comments stripped). */
function sourceStrings(text: string): string[] {
  const code = text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:])\/\/.*$/gm, "$1");
  const literals = [...code.matchAll(/(["'`])((?:\\.|(?!\1).)*)\1/g)].map((m) => m[2]);
  const jsxText = [...code.matchAll(/>([^<>{}]+)</g)].map((m) => m[1]);
  return [...literals, ...jsxText];
}

describe("no banned terms in web copy or fixture summaries", () => {
  const files = ["app", "components", "lib"].flatMap((d) => walk(join(WEB, d), [".ts", ".tsx"]));
  const copyFile = join(WEB, "lib/copy.ts");

  it.each(files.filter((f) => f !== copyFile).map((f) => [f.slice(WEB.length + 1), f]))("%s", (_n, f) => {
    const hits = sourceStrings(readFileSync(f, "utf8")).flatMap(findBanned);
    expect(hits).toEqual([]);
  });

  it("fixture summaries", () => {
    const fixtures = walk(join(REPO, "contracts/fixtures"), [".json"]).filter((f) => f.includes("bundle"));
    expect(fixtures.length).toBeGreaterThanOrEqual(4);
    for (const f of fixtures) {
      const texts = [...readFileSync(f, "utf8").matchAll(/"text":\s*"((?:\\.|[^"])*)"/g)].map((m) => m[1]);
      expect(texts.length).toBeGreaterThan(0);
      expect(texts.flatMap(findBanned)).toEqual([]);
    }
  });
});

describe("hero copy (Prompt 18)", () => {
  it("countdown pluralizes and handles launch day", () => {
    expect(countdownText(4)).toBe("4 days");
    expect(countdownText(1)).toBe("1 day");
    expect(countdownText(0)).toBe("Launch day");
    expect(countdownText(-2)).toBe("Launch day");
  });

  it("countdown statement names the launch date and the as-of date", () => {
    expect(countdownStatement("2026-11-19", "2026-11-15")).toBe(
      "until GTA 6 launches on Nov 19, 2026 (as of Nov 15, 2026).",
    );
  });

  it("labels the summary source", () => {
    expect(summarySourceNote("ai")).toBe("AI summary");
    expect(summarySourceNote("template")).toBe("Auto summary");
  });

  it("exposure legend says which window is shown", () => {
    expect(exposureLegendTitle("pre")).toMatch(/8 weeks before launch/);
    expect(exposureLegendTitle("post")).toMatch(/since launch/);
  });

  it("map summary mentions verdict colors only while estimating", () => {
    expect(mapSummary(10, "post", "estimating")).toMatch(/blue for an estimated decrease/);
    expect(mapSummary(10, "post", "estimating")).toMatch(/yellow for an estimated increase/);
    expect(mapSummary(10, "pre", "pre_launch")).toMatch(/Verdicts appear once estimates are available/);
    expect(mapSummary(10, "pre", "pre_launch")).toMatch(/10 cities are shown/);
  });
});
