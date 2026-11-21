import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { describe, expect, it } from "vitest";

/** CLAUDE.md §4: no raw hex colors in components or routes; tokens live in app/globals.css. */
const WEB = resolve(__dirname, "../..");
const HEX = /#[0-9a-fA-F]{3,8}\b/g;

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return walk(full);
    return /\.(tsx?|jsx?|css)$/.test(name) && full !== join(WEB, "app/globals.css") ? [full] : [];
  });
}


describe("no raw hex colors", () => {
  const files = [...walk(join(WEB, "components")), ...walk(join(WEB, "app"))];

  it("scans the component and route sources", () => expect(files.length).toBeGreaterThan(10));

  it.each(files.map((f) => [f.slice(WEB.length + 1), f]))("%s", (_name, file) => {
    const offenders = readFileSync(file, "utf8")
      .split("\n")
      .flatMap((line, i) =>
        [...line.matchAll(HEX)].map((m) => `${i + 1}: ${m[0]}`),
      );
    expect(offenders).toEqual([]);
  });

  it("catches a raw hex", () => {
    const line = 'className="bg-[#1d1d1f]"';
    expect([...line.matchAll(HEX)]).toHaveLength(1);
    // in-page anchors used on the site are not hex-like
    expect([..."#map #main #cities #headline #offenses #methods".matchAll(HEX)]).toHaveLength(0);
  });
});
