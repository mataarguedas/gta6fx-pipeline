import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CityForestPlot, forestRows } from "@/components/charts/CityForestPlot";
import { CounterfactualChart } from "@/components/charts/CounterfactualChart";
import { EventStudyChart } from "@/components/charts/EventStudyChart";
import { PlaceboHistogram } from "@/components/charts/PlaceboHistogram";
import type { ResultsBundle, SeriesPoint } from "@/lib/generated/types";
import {
  dayToDate,
  formatCount,
  monthTickLabel,
  monthTicks,
  nearestIndex,
  preLaunchAverage,
  seriesShape,
  tickCount,
} from "@/lib/charts";

const FIXTURES = resolve(__dirname, "../../../../contracts/fixtures");
const load = <T,>(name: string) => JSON.parse(readFileSync(resolve(FIXTURES, name), "utf8")) as T;
const est = load<ResultsBundle>("bundle.estimating.json");
const gtav = load<ResultsBundle>("gtav.bundle.json");
const national = load<SeriesPoint[]>("series/national/all_total.json");
const collectingSeries = load<SeriesPoint[]>("collecting/series/national/all_total.json");
const preSeries = load<SeriesPoint[]>("pre_launch/series/national/all_total.json");
const gtavSeries = load<SeriesPoint[]>("gtav/series/national/all_total.json");

describe("chart helpers", () => {
  it("parses calendar dates in UTC", () => {
    expect(dayToDate("2026-11-19").toISOString()).toBe("2026-11-19T00:00:00.000Z");
  });

  it("puts month ticks on the first of each month, thinned to a maximum", () => {
    const ticks = monthTicks(dayToDate("2026-09-01"), dayToDate("2027-01-20"), 10);
    expect(ticks.map((t) => t.toISOString().slice(0, 10))).toEqual([
      "2026-09-01",
      "2026-10-01",
      "2026-11-01",
      "2026-12-01",
      "2027-01-01",
    ]);
    expect(monthTicks(dayToDate("2026-09-15"), dayToDate("2026-11-20"), 10)[0].toISOString()).toMatch(/^2026-10-01/);
    expect(monthTicks(dayToDate("2026-01-01"), dayToDate("2026-12-31"), 4).length).toBeLessThanOrEqual(4);
  });

  it("labels the year on the first tick and at January", () => {
    const ticks = monthTicks(dayToDate("2026-11-01"), dayToDate("2027-02-01"), 10);
    expect(ticks.map((t, i) => monthTickLabel(t, i, ticks))).toEqual(["Nov 2026", "Dec", "Jan 2027", "Feb"]);
  });

  it("formats counts in full under 10,000 and compact above", () => {
    expect(formatCount(3500)).toBe("3,500");
    expect(formatCount(12000)).toBe("12K");
    expect(formatCount(12500)).toBe("12.5K");
  });

  it("finds the nearest x", () => {
    expect(nearestIndex([], 3)).toBe(-1);
    expect(nearestIndex([0, 10, 20], 4)).toBe(0);
    expect(nearestIndex([0, 10, 20], 6)).toBe(1);
    expect(nearestIndex([0, 10, 20], 99)).toBe(2);
  });

  it("keeps tick counts readable", () => {
    expect(tickCount(100)).toBe(2);
    expect(tickCount(900)).toBe(10);
  });

  it("describes series shape and treats <2 points as unusable", () => {
    expect(seriesShape(null).usable).toBe(false);
    expect(seriesShape([national[0]]).usable).toBe(false);
    const s = seriesShape(national);
    expect(s.usable).toBe(true);
    expect(s.lagCount).toBe(7);
    expect(s.lagStart).toBe("2027-01-14");
    expect(s.postCount).toBe(63);
  });

  it("averages complete pre-launch days only", () => {
    const pts: SeriesPoint[] = [
      { ...national[0], observed: 10, is_post: false, is_lag_buffer: false },
      { ...national[1], observed: 20, is_post: false, is_lag_buffer: false },
      { ...national[2], observed: 999, is_post: true, is_lag_buffer: false },
      { ...national[3], observed: 999, is_post: false, is_lag_buffer: true },
    ];
    expect(preLaunchAverage(pts)).toBe(15);
    expect(preLaunchAverage([])).toBeNull();
  });
});

describe("CounterfactualChart", () => {
  const base = { launchDate: "2026-11-19", game: "GTA6" as const, title: "Reported incidents per day" };

  it("draws observed, counterfactual, launch marker, and the lag buffer", () => {
    const { container } = render(<CounterfactualChart {...base} series={national} status="estimating" />);
    expect(screen.getByTestId("launch-marker")).toHaveTextContent("GTA 6 launch");
    expect(screen.getByTestId("lag-buffer")).toHaveTextContent("Incomplete recent data");
    expect(container.querySelectorAll("path").length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByTestId("early-look")).toBeNull();
  });

  it("exposes an accessible summary and a full data table", () => {
    const { container } = render(<CounterfactualChart {...base} series={national} status="estimating" />);
    const fig = container.querySelector("figure")!;
    const desc = document.getElementById(fig.getAttribute("aria-describedby")!)!;
    expect(desc).toHaveTextContent(/observed counts \(solid line\) against the modeled counterfactual/);
    expect(desc).toHaveTextContent(/The last 7 days are incomplete/);
    expect(screen.getByRole("img")).toHaveAccessibleName(/Line chart of daily reported incidents/);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(national.length + 1);
  });

  it("labels the collecting state as an early look", () => {
    render(<CounterfactualChart {...base} series={collectingSeries} status="collecting" />);
    expect(screen.getByTestId("early-look")).toHaveTextContent("Early look, not an estimate");
  });

  it("before launch: no launch marker inside the plot and the summary says so", () => {
    const { container } = render(<CounterfactualChart {...base} series={preSeries} status="pre_launch" />);
    expect(screen.queryByTestId("launch-marker")).toBeNull();
    const desc = document.getElementById(container.querySelector("figure")!.getAttribute("aria-describedby")!)!;
    expect(desc).toHaveTextContent(/launches on Nov 19, 2026, after the last day shown/);
  });

  it("GTA V: historical series has no lag buffer and a GTA V launch label", () => {
    render(<CounterfactualChart {...base} launchDate="2013-09-17" game="GTAV" series={gtavSeries} status="estimating" />);
    expect(screen.getByTestId("launch-marker")).toHaveTextContent("GTA V launch");
    expect(screen.queryByTestId("lag-buffer")).toBeNull();
  });

  it.each([
    ["missing", null],
    ["empty", []],
    ["one point", [national[0]]],
  ])("renders the empty state for a %s series", (_n, series) => {
    const { container } = render(<CounterfactualChart {...base} series={series as SeriesPoint[] | null} status="estimating" />);
    expect(container.querySelector("[data-empty=true]")).not.toBeNull();
    expect(screen.getByText("This series is not published yet.")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("shows a crosshair tooltip on hover", () => {
    const { container } = render(<CounterfactualChart {...base} series={national} status="estimating" />);
    const overlay = container.querySelector("svg > rect[fill=transparent]")!;
    fireEvent.mouseMove(overlay, { clientX: 300 });
    const tip = screen.getByTestId("chart-tooltip");
    expect(tip).toHaveTextContent(/Observed: [\d,]+/);
    expect(tip).toHaveTextContent(/Counterfactual: [\d,]+ \(95% interval [\d,]+ to [\d,]+\)/);
    fireEvent.mouseLeave(overlay);
    expect(screen.queryByTestId("chart-tooltip")).toBeNull();
  });
});

describe("EventStudyChart", () => {
  const points = est.did!.event_study;

  it("draws one mark per week plus the reference week, and a launch line", () => {
    const { container } = render(<EventStudyChart points={points} game="GTA6" />);
    expect(container.querySelectorAll("[data-week]")).toHaveLength(points.length);
    expect(container.querySelector("[data-week='-1']")).toBeNull(); // omitted reference
    expect(screen.getByTestId("reference-week")).toBeInTheDocument();
    expect(screen.getByRole("img")).toHaveAccessibleName(/Week -1 is the reference week/);
  });

  it("lists every coefficient with its interval in the table", () => {
    render(<EventStudyChart points={points} game="GTA6" />);
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows).toHaveLength(points.length + 1);
    expect(rows[1]).toHaveTextContent(/^-8.*95%|^-8/);
  });

  it("shows a tooltip per week", () => {
    const { container } = render(<EventStudyChart points={points} game="GTA6" />);
    fireEvent.mouseEnter(container.querySelector("[data-week='0']")!);
    expect(screen.getByTestId("chart-tooltip")).toHaveTextContent(/Week 0.*95% interval/);
  });
});

describe("PlaceboHistogram", () => {
  const p = est.placebo!;

  it("marks the real effect and draws non-empty bins", () => {
    const { container } = render(<PlaceboHistogram bins={p.histogram} realEffect={-1.2} />);
    expect(screen.getByTestId("real-effect")).toHaveTextContent("This launch: −1.2%");
    const nonEmpty = p.histogram.filter((b) => b.n > 0).length;
    expect(container.querySelectorAll("[data-bin] path")).toHaveLength(nonEmpty);
    expect(screen.getByRole("img")).toHaveAccessibleName(/Histogram of 24 placebo estimates/);
  });

  it("works without a real effect (no marker)", () => {
    render(<PlaceboHistogram bins={p.histogram} realEffect={null} />);
    expect(screen.queryByTestId("real-effect")).toBeNull();
  });

  it("handles an empty histogram", () => {
    const { container } = render(<PlaceboHistogram bins={[]} realEffect={null} />);
    expect(container.querySelectorAll("[data-bin]")).toHaveLength(0);
  });
});

describe("CityForestPlot", () => {
  it("orders pooled first, then estimates descending, insufficient last", () => {
    const rows = forestRows(est.cities, est.headline, "All cities (pooled)");
    expect(rows[0].key).toBe("pooled");
    expect(rows[1].key).toBe("austin");
    expect(rows.at(-1)!.key).toBe("denver");
  });

  it("encodes verdicts like the map and flags disagreement and staleness", () => {
    const { container } = render(<CityForestPlot cities={est.cities} pooled={est.headline} />);
    const tone = (k: string) => container.querySelector(`[data-row="${k}"]`)!.getAttribute("data-tone");
    expect(tone("austin")).toBe("increase");
    expect(tone("los-angeles")).toBe("decrease");
    expect(tone("philadelphia")).toBe("stale");
    expect(screen.getByTestId("disagree-new-york")).toBeInTheDocument();
    expect(container.querySelector('[data-row="philadelphia"]')).toHaveTextContent("Philadelphia (stale)");
    expect(container.querySelector('[data-row="denver"]')).toHaveTextContent("Insufficient data");
  });

  it("has a text alternative with intervals for every row", () => {
    render(<CityForestPlot cities={est.cities} pooled={est.headline} />);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(est.cities.length + 2);
    expect(within(table).getByRole("rowheader", { name: "Los Angeles" }).closest("tr")).toHaveTextContent(/95% interval/);
  });

  it("works for GTA V's smaller city set", () => {
    const { container } = render(<CityForestPlot cities={gtav.cities} pooled={gtav.headline} />);
    expect(container.querySelectorAll("[data-row]")).toHaveLength(gtav.cities.length + 1);
  });
});
