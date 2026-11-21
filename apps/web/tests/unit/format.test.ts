import { describe, expect, it } from "vitest";

import {
  MINUS,
  daysBetween,
  formatDate,
  formatDateTimeUtc,
  formatInteger,
  formatInterval,
  formatPct,
  formatProbability,
  parseIsoDate,
} from "@/lib/format";

describe("formatPct", () => {
  it.each([
    [-1.2, "−1.2%"],
    [1.5, "+1.5%"],
    [0, "0.0%"],
    [-0.04, "0.0%"],
    [0.04, "0.0%"],
    [12.345, "+12.3%"],
    [-80.06, "−80.1%"],
  ])("%s -> %s", (x, want) => expect(formatPct(x)).toBe(want));

  it("uses a true minus sign, never a hyphen", () => {
    expect(formatPct(-3.8)).not.toContain("-");
    expect(formatPct(-3.8).startsWith(MINUS)).toBe(true);
  });

  it("rejects non-finite numbers", () => {
    expect(() => formatPct(Number.NaN)).toThrow(RangeError);
  });
});

describe("formatInterval", () => {
  it("joins two signed percents", () => {
    expect(formatInterval(-3.8, 1.5)).toBe("−3.8% to +1.5%");
  });
});

describe("dates", () => {
  it("formats ISO dates without time-zone drift", () => {
    expect(formatDate("2026-12-14")).toBe("Dec 14, 2026");
    expect(formatDate("2027-01-01")).toBe("Jan 1, 2027");
    expect(formatDate("2026-11-19T23:59:00Z")).toBe("Nov 19, 2026");
  });
  it("formats run timestamps in UTC", () => {
    expect(formatDateTimeUtc("2026-12-22T09:00:00Z")).toBe("Dec 22, 2026, 09:00 UTC");
  });
  it("rejects bad dates", () => {
    expect(() => parseIsoDate("Dec 14")).toThrow(RangeError);
    expect(() => parseIsoDate("2026-13-01")).toThrow(RangeError);
  });
  it("counts days", () => {
    expect(daysBetween("2026-11-19", "2026-12-17")).toBe(28);
  });
});

describe("numbers", () => {
  it("formats integers with separators", () => expect(formatInteger(2664452)).toBe("2,664,452"));
  it.each([
    [0.41, "0.41"],
    [0.049, "0.049"],
    [0.0004, "<0.001"],
    [1, "1.00"],
  ])("probability %s -> %s", (p, want) => expect(formatProbability(p)).toBe(want));
  it("rejects probabilities outside [0, 1]", () => expect(() => formatProbability(1.2)).toThrow());
});
