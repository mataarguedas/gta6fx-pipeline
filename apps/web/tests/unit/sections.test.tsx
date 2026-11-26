import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CityTable, sortCities } from "@/components/sections/CityTable";
import { OffenseGrid } from "@/components/sections/OffenseGrid";
import { ExposurePanel, GtavTeaser, PlaceboPanel } from "@/components/sections/Panels";
import type { ResultsBundle } from "@/lib/generated/types";

const FIXTURES = resolve(__dirname, "../../../../contracts/fixtures");
const load = (name: string) => JSON.parse(readFileSync(resolve(FIXTURES, name), "utf8")) as ResultsBundle;
const est = load("bundle.estimating.json");
const collecting = load("bundle.collecting.json");
const gtav = load("gtav.bundle.json");

describe("sortCities", () => {
  it("sorts by estimate both ways, missing estimates last", () => {
    const desc = sortCities(est.cities, "effect", "desc").map((c) => c.slug);
    expect(desc[0]).toBe("austin");
    expect(desc.at(-1)).toBe("denver");
    const asc = sortCities(est.cities, "effect", "asc").map((c) => c.slug);
    expect(asc[0]).toBe("los-angeles");
    expect(asc.at(-1)).toBe("denver"); // still last
  });

  it("sorts by name, population, q, and placebo p", () => {
    expect(sortCities(est.cities, "name", "asc")[0].name).toBe("Austin");
    expect(sortCities(est.cities, "population", "desc")[0].slug).toBe("new-york");
    const q = sortCities(est.cities, "q", "asc").map((c) => c.overall?.q_value ?? null);
    const present = q.filter((v): v is number => v !== null);
    expect(present).toEqual([...present].sort((a, b) => a - b));
    expect(sortCities(est.cities, "placebo", "asc")[0].overall?.placebo_p).toBeLessThan(0.05);
  });
});

describe("CityTable", () => {
  const slugs = () =>
    within(screen.getByTestId("city-table"))
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.getAttribute("data-slug"));

  it("sorts by estimate (desc) by default and toggles on header click", () => {
    render(<CityTable cities={est.cities} estimating />);
    const header = screen.getByRole("columnheader", { name: /Estimate/ });
    expect(header).toHaveAttribute("aria-sort", "descending");
    expect(slugs()[0]).toBe("austin");
    fireEvent.click(within(header).getByRole("button"));
    expect(header).toHaveAttribute("aria-sort", "ascending");
    expect(slugs()[0]).toBe("los-angeles");
    fireEvent.click(within(screen.getByRole("columnheader", { name: /City/ })).getByRole("button"));
    expect(screen.getByRole("columnheader", { name: /City/ })).toHaveAttribute("aria-sort", "ascending");
    expect(header).toHaveAttribute("aria-sort", "none");
    expect(slugs()[0]).toBe("austin");
  });

  it("flags methods-disagree rows and stale rows", () => {
    render(<CityTable cities={est.cities} estimating />);
    const ny = screen.getByRole("link", { name: "New York City" }).closest("tr")!;
    expect(ny).toHaveAttribute("data-disagree", "true");
    expect(within(ny).getByText("Methods disagree")).toBeInTheDocument();
    const philly = screen.getByRole("link", { name: "Philadelphia" }).closest("tr")!;
    expect(philly).toHaveAttribute("data-stale", "true");
    expect(within(philly).getByText("Stale data")).toBeInTheDocument();
    const la = screen.getByRole("link", { name: "Los Angeles" }).closest("tr")!;
    expect(la).toHaveTextContent("−6.3%");
    expect(la).toHaveTextContent(/−\d+\.\d% to −\d+\.\d%/);
    expect(la).toHaveTextContent("Decrease");
    expect(la).toHaveTextContent("Jan 13, 2027");
  });

  it("before estimates: lists population and status, no verdicts", () => {
    render(<CityTable cities={collecting.cities} estimating={false} />);
    expect(screen.getByRole("columnheader", { name: /Population/ })).toHaveAttribute("aria-sort", "descending");
    expect(screen.queryByRole("columnheader", { name: /Verdict/ })).toBeNull();
    expect(screen.getAllByText("Not yet estimated")).toHaveLength(collecting.cities.length);
  });

  it("GTA V mode: row anchors for map dots, no links to GTA 6 city pages", () => {
    render(<CityTable cities={gtav.cities} estimating rowIdPrefix="gtav-city-" linkToCityPages={false} />);
    expect(document.getElementById("gtav-city-chicago")).not.toBeNull();
    expect(within(screen.getByTestId("city-table")).queryAllByRole("link")).toHaveLength(0);
  });
});

describe("OffenseGrid", () => {
  it("one tile per offense with interval and verdict, base groups first", () => {
    render(<OffenseGrid offenses={est.offenses} status="estimating" />);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(8);
    expect(items[0]).toHaveAttribute("data-offense", "homicide");
    expect(items.at(-1)).toHaveAttribute("data-offense", "property_total");
    for (const li of items) {
      expect(li).toHaveTextContent(/95% interval/);
      expect(li.querySelector("[data-verdict]")).not.toBeNull();
    }
    expect(within(items[0]).getByRole("heading", { name: "Homicide" })).toBeInTheDocument();
  });

  it("before estimates: shows the baseline instead", () => {
    render(<OffenseGrid offenses={[]} status="collecting" baseline={3456.4} />);
    expect(screen.getByTestId("offense-baseline")).toHaveTextContent("3,456");
    expect(document.querySelector("[data-verdict]")).toBeNull();
  });

  it("estimating with no mappable offenses shows the note", () => {
    render(<OffenseGrid offenses={[]} status="estimating" emptyNote="Nothing here." />);
    expect(screen.getByText("Nothing here.")).toBeInTheDocument();
  });
});

describe("panels", () => {
  it("exposure: coefficient, interval, verdict, pre-trend note, event study", () => {
    render(<ExposurePanel bundle={est} />);
    expect(screen.getByText("95% interval −0.9% to +1.4% · No detectable change")).toBeInTheDocument();
    expect(screen.getByTestId("pretrend-note")).toHaveTextContent(/p = 0.55: no evidence/);
    expect(document.querySelector("[data-chart=event-study]")).not.toBeNull();
    expect(screen.getByText(/Data through Jan 13, 2027/)).toBeInTheDocument();
  });

  it("exposure: GTA V has too few states", () => {
    render(<ExposurePanel bundle={gtav} />);
    expect(screen.getByText(/5 states have both search-interest data/)).toBeInTheDocument();
    expect(document.querySelector("[data-chart=event-study]")).toBeNull();
  });

  it("exposure and placebo wait for estimates while collecting", () => {
    render(
      <>
        <ExposurePanel bundle={collecting} />
        <PlaceboPanel bundle={collecting} />
      </>,
    );
    expect(screen.getAllByText(/Appears once estimates are available/)).toHaveLength(2);
  });

  it("placebo: placebo p and false-positive rate in words, plus the histogram", () => {
    render(<PlaceboPanel bundle={est} />);
    expect(screen.getByText(/24 placebo launch dates.*41% of them.*placebo p = 0.41/)).toBeInTheDocument();
    expect(screen.getByText(/flagged a change on 6% of placebo dates/)).toBeInTheDocument();
    expect(document.querySelector("[data-chart=placebo]")).not.toBeNull();
  });

  it("GTA V teaser: estimate with interval, verdict, data-through, and a link", () => {
    render(<GtavTeaser gtav={gtav} />);
    expect(screen.getByRole("heading", { level: 2, name: "What happened in 2013" })).toBeInTheDocument();
    expect(screen.getByText(/\+0.4% \(95% interval −2.9% to \+3.8%\), no detectable change/)).toBeInTheDocument();
    expect(screen.getByText(/Data through Dec 9, 2013/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /See the GTA V analysis/ })).toHaveAttribute("href", "/gta-v");
  });
});
