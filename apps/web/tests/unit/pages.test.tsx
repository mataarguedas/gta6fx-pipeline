import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ cacheLife: vi.fn(), cacheTag: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

import AboutPage from "@/app/about/page";
import CityPage from "@/app/city/[slug]/page";
import GtavPage from "@/app/gta-v/page";
import MethodologyPage from "@/app/methodology/page";
import HomePage from "@/app/page";
import { findBanned } from "@/lib/copy";

const STATES = ["pre_launch", "collecting", "estimating"] as const;
const city = (slug: string) => CityPage({ params: Promise.resolve({ slug }) } as never);

const PAGES: [string, () => Promise<React.ReactElement>][] = [
  ["/", () => HomePage()],
  ["/city/chicago", () => city("chicago")],
  ["/city/denver", () => city("denver")],
  ["/city/philadelphia", () => city("philadelphia")],
  ["/gta-v", () => GtavPage()],
  ["/methodology", () => MethodologyPage()],
  ["/about", () => AboutPage()],
];

beforeEach(() => vi.stubEnv("DATA_SOURCE", "fixture"));

describe.each(STATES)("copy guardrails (%s)", (state) => {
  beforeEach(() => vi.stubEnv("FIXTURE_STATE", state));

  it.each(PAGES)("%s renders with no banned terms", async (_route, page) => {
    const { container } = render(await page());
    expect(container.textContent!.length).toBeGreaterThan(200);
    expect(findBanned(container.textContent ?? "")).toEqual([]);
  });
});

describe("home panels", () => {
  const ids = () =>
    ["map", "headline", "counterfactual", "offenses", "cities", "methods"].map((id) => document.getElementById(id));

  it("estimating: map → headline → panels, GTA V teaser last", async () => {
    vi.stubEnv("FIXTURE_STATE", "estimating");
    render(await HomePage());
    const els = ids();
    for (const el of els) expect(el).not.toBeNull();
    for (let i = 1; i < els.length; i++) {
      expect(els[i - 1]!.compareDocumentPosition(els[i]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    const teaser = screen.getByRole("heading", { name: "What happened in 2013" });
    expect(document.getElementById("methods")!.compareDocumentPosition(teaser) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each(["collecting", "pre_launch"] as const)("%s: GTA V teaser is promoted above the panels", async (state) => {
    vi.stubEnv("FIXTURE_STATE", state);
    render(await HomePage());
    const teaser = screen.getByRole("heading", { name: "What happened in 2013" });
    expect(teaser.compareDocumentPosition(document.getElementById("counterfactual")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.querySelector("[data-verdict]")).toBeNull();
  });

  it("collecting: the chart is labeled as an early look", async () => {
    vi.stubEnv("FIXTURE_STATE", "collecting");
    render(await HomePage());
    expect(screen.getByTestId("early-look")).toBeInTheDocument();
  });
});

describe("city page", () => {
  beforeEach(() => vi.stubEnv("FIXTURE_STATE", "estimating"));

  it("shows the estimate with interval, verdict, chart, offenses, and freshness", async () => {
    render(await city("chicago"));
    expect(screen.getByRole("heading", { level: 1, name: "Chicago" })).toBeInTheDocument();
    expect(screen.getByTestId("city-number")).toHaveTextContent("−0.8%");
    expect(screen.getByText("95% interval −4.1% to +2.6% · No detectable change")).toBeInTheDocument();
    expect(document.querySelector("[data-chart=counterfactual]:not([data-empty])")).not.toBeNull();
    expect(screen.getAllByRole("listitem").some((li) => li.hasAttribute("data-offense"))).toBe(true);
    expect(screen.getByText("Daily series per offense group are not published for this city yet.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Data freshness" })).toBeInTheDocument();
    expect(screen.getByText(/Last checked/)).toBeInTheDocument();
  });

  it("stale city says it is excluded; city without a series shows the empty state", async () => {
    render(await city("philadelphia"));
    expect(screen.getByText(/Stale data, excluded from the national estimate/)).toBeInTheDocument();
    expect(document.querySelector("[data-chart=counterfactual][data-empty=true]")).not.toBeNull();
  });

  it("insufficient-data city explains why there are no offense tiles", async () => {
    render(await city("denver"));
    expect(screen.getByTestId("city-number")).toHaveTextContent("Insufficient data");
    expect(screen.getByText(/No offense group passed the minimum-data checks/)).toBeInTheDocument();
  });

  it("unknown slug is a 404", async () => {
    await expect(city("atlantis")).rejects.toThrow("NEXT_NOT_FOUND");
  });
});

describe("GTA V page", () => {
  it("uses the home layout with GTA V data and no countdown", async () => {
    vi.stubEnv("FIXTURE_STATE", "pre_launch"); // must not leak into the GTA V page
    render(await GtavPage());
    expect(screen.getByRole("heading", { level: 1, name: "What happened after GTA V (2013)" })).toBeInTheDocument();
    expect(screen.getByTestId("headline-number")).toHaveTextContent("+0.4%");
    expect(screen.getByText(/since GTA V launched/)).toBeInTheDocument();
    expect(screen.getByTestId("launch-marker")).toHaveTextContent("GTA V launch");
    expect(document.querySelector('#map a[data-slug="chicago"]')).toHaveAttribute("href", "#gtav-city-chicago");
    expect(document.getElementById("gtav-city-chicago")).not.toBeNull();
    expect(screen.queryByText(/until GTA 6 launches/)).toBeNull();
  });
});

describe("methodology page", () => {
  it("has a table of contents whose anchors all resolve, with live numbers", async () => {
    vi.stubEnv("FIXTURE_STATE", "estimating");
    render(await MethodologyPage());
    const toc = screen.getByRole("navigation", { name: "On this page" });
    const links = toc.querySelectorAll("a");
    expect(links.length).toBe(9);
    for (const a of links) expect(document.getElementById(a.getAttribute("href")!.slice(1))).not.toBeNull();
    expect(screen.getByText(/24 placebo dates in the current run/)).toBeInTheDocument();
    expect(screen.getByText(/currently 6%/)).toBeInTheDocument();
  });
});
