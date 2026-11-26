import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ cacheLife: vi.fn(), cacheTag: vi.fn() }));
const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

import HomePage from "@/app/page";
import { findBanned } from "@/lib/copy";

beforeEach(() => {
  vi.stubEnv("DATA_SOURCE", "fixture");
  push.mockReset();
});

async function renderHome(state: "pre_launch" | "collecting" | "estimating") {
  vi.stubEnv("FIXTURE_STATE", state);
  return render(await HomePage());
}

const mapSection = () => document.getElementById("map")!;
const headlineSection = () => document.getElementById("headline")!;
const dots = () => within(mapSection()).getAllByRole("link").filter((a) => a.hasAttribute("data-slug"));

describe.each(["pre_launch", "collecting", "estimating"] as const)("home hero (%s)", (state) => {
  beforeEach(() => vi.stubEnv("FIXTURE_STATE", state));

  it("renders local nav → map → headline, in that DOM order", async () => {
    await renderHome(state);
    const nav = screen.getByRole("navigation", { name: /sections/ });
    expect(screen.getByRole("link", { name: "Read the methodology" })).toHaveAttribute("href", "/methodology");
    const map = mapSection();
    const headline = headlineSection();
    expect(nav.compareDocumentPosition(map) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(map.compareDocumentPosition(headline) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("labels the map with the product name and an Updated marker", async () => {
    await renderHome(state);
    const h1 = screen.getByRole("heading", { level: 1, name: "GTA 6 Effect Tracker" });
    expect(mapSection()).toContainElement(h1);
    expect(within(mapSection()).getByText(/^Updated /)).toHaveClass("text-copper-new-on-dark");
  });

  it("draws every state and one focusable link per city, largest first", async () => {
    await renderHome(state);
    expect(mapSection().querySelectorAll("[data-layer=states] path")).toHaveLength(51);
    const links = dots();
    expect(links).toHaveLength(10);
    expect(links[0]).toHaveAccessibleName("New York City");
    expect(links[0]).toHaveAttribute("href", "/city/new-york");
    expect(links.map((l) => l.getAttribute("data-slug")).slice(0, 3)).toEqual(["new-york", "los-angeles", "chicago"]);
  });

  it("describes the map for screen readers", async () => {
    await renderHome(state);
    const figure = mapSection().querySelector("figure")!;
    const summary = document.getElementById(figure.getAttribute("aria-describedby")!);
    expect(summary).toHaveTextContent(/Map of US states shaded by GTA 6 search interest/);
    expect(summary).toHaveTextContent(/10 cities are shown/);
  });

  it("uses no banned terms anywhere on the page", async () => {
    const { container } = await renderHome(state);
    expect(findBanned(container.textContent ?? "")).toEqual([]);
  });

  it("opens the table view with one row per city", async () => {
    await renderHome(state);
    const toggle = screen.getByRole("button", { name: "View as table" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getByRole("button", { name: "Hide table" })).toHaveAttribute("aria-expanded", "true");
    const table = within(mapSection()).getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(11);
    expect(within(table).getByRole("link", { name: "Chicago, IL" })).toHaveAttribute("href", "/city/chicago");
  });
});

describe("headline: estimating", () => {
  it("shows the pooled effect, interval capsule, verdict, summary, agreement, and data-through", async () => {
    await renderHome("estimating");
    const h = within(headlineSection());
    expect(h.getByTestId("headline-number")).toHaveTextContent("−1.2%");
    expect(h.getByTestId("headline-number")).toHaveClass("text-display-sm", "sm:text-display", "xl2:text-display-xl");
    expect(h.getByText("Estimated change in reported crime across 8 US cities since GTA 6 launched.")).toBeInTheDocument();
    expect(h.getByText("95% interval −3.8% to +1.5% · No detectable change")).toBeInTheDocument();
    expect(h.getByText(/Reported crime across 8 US cities changed by an estimated/)).toBeInTheDocument();
    expect(h.getByText("(Auto summary)")).toBeInTheDocument();
    expect(h.getByText("Methods agree")).toBeInTheDocument();
    expect(h.getByText("Data through Jan 13, 2027")).toBeInTheDocument();
  });

  it("colors dots by verdict and greys stale cities", async () => {
    await renderHome("estimating");
    const tone = (slug: string) => mapSection().querySelector(`[data-slug="${slug}"]`)!.getAttribute("data-tone");
    expect(tone("los-angeles")).toBe("decrease");
    expect(tone("austin")).toBe("increase");
    expect(tone("chicago")).toBe("no-change");
    expect(tone("denver")).toBe("no-change"); // insufficient data
    expect(tone("philadelphia")).toBe("stale");
  });

  it("hatches states without exposure data instead of shading them as zero", async () => {
    await renderHome("estimating");
    const none = mapSection().querySelectorAll('[data-layer=states] path[data-step="none"]');
    expect([...none].map((p) => p.getAttribute("data-fips")).sort()).toEqual(["50", "56"]); // VT, WY
    expect(screen.getByText("No data")).toBeInTheDocument();
    expect(screen.getByText("Search interest (since launch)")).toBeInTheDocument();
  });

  it("shows a tooltip on focus and hover, hides it on Escape and blur", async () => {
    await renderHome("estimating");
    const austin = dots().find((d) => d.getAttribute("data-slug") === "austin")!;
    fireEvent.focus(austin);
    const tip = screen.getByRole("tooltip");
    expect(austin).toHaveAttribute("aria-describedby", tip.id);
    expect(tip).toHaveTextContent("Austin, TX");
    expect(tip).toHaveTextContent("Increase");
    expect(tip).toHaveTextContent("+5.4% (95% interval +2.1% to +8.8%)");
    expect(tip).toHaveTextContent("Data through Jan 13, 2027");
    fireEvent.keyDown(austin, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();

    const philly = dots().find((d) => d.getAttribute("data-slug") === "philadelphia")!;
    fireEvent.mouseEnter(philly);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Stale data, excluded from the national estimate");
    fireEvent.mouseLeave(philly);
    expect(screen.queryByRole("tooltip")).toBeNull();

    const ny = dots()[0];
    fireEvent.focus(ny);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Methods disagree");
    fireEvent.blur(ny);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("navigates client-side on click, but leaves modified clicks to the browser", async () => {
    await renderHome("estimating");
    const chicago = dots().find((d) => d.getAttribute("data-slug") === "chicago")!;
    fireEvent.click(chicago);
    expect(push).toHaveBeenCalledWith("/city/chicago");
    push.mockReset();
    fireEvent.click(chicago, { metaKey: true });
    expect(push).not.toHaveBeenCalled();
  });

  it("table shows verdicts, intervals, and flags", async () => {
    await renderHome("estimating");
    fireEvent.click(screen.getByRole("button", { name: "View as table" }));
    const table = within(mapSection()).getByRole("table");
    const row = (name: string) => within(table).getByRole("link", { name }).closest("tr")!;
    expect(row("Los Angeles, CA")).toHaveTextContent("Decrease");
    expect(row("Los Angeles, CA")).toHaveTextContent(/95% interval/);
    expect(row("New York City, NY")).toHaveTextContent("Methods disagree");
    expect(row("Philadelphia, PA")).toHaveTextContent("Stale data");
    expect(row("Denver, CO")).toHaveTextContent("Insufficient data");
  });
});

describe("headline: collecting", () => {
  it("shows the day counter and no verdicts", async () => {
    await renderHome("collecting");
    const h = within(headlineSection());
    expect(h.getByTestId("headline-number")).toHaveTextContent("Day 11 of 28");
    expect(h.getByText("Collecting post-launch data. Estimates appear after 28 complete days.")).toBeInTheDocument();
    expect(h.getByText("Data through Nov 29, 2026")).toBeInTheDocument();
    expect(document.querySelector("[data-verdict]")).toBeNull();
    expect(h.queryByText(/95% interval/)).toBeNull();
    for (const d of dots()) expect(d).toHaveAttribute("data-tone", "neutral");
  });

  it("tooltip says the city is not yet estimated", async () => {
    await renderHome("collecting");
    fireEvent.focus(dots()[0]);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Not yet estimated");
  });
});

describe("headline: pre_launch", () => {
  it("shows a static countdown from the bundle date and a link to GTA V", async () => {
    await renderHome("pre_launch");
    const h = within(headlineSection());
    // Bundle generated Nov 15, 2026; launch Nov 19, 2026.
    expect(h.getByTestId("headline-number")).toHaveTextContent("4 days");
    expect(h.getByText(/until GTA 6 launches on Nov 19, 2026 \(as of Nov 15, 2026\)/)).toBeInTheDocument();
    expect(h.getByRole("link", { name: /GTA V in 2013/ })).toHaveAttribute("href", "/gta-v");
    expect(document.querySelector("[data-verdict]")).toBeNull();
  });

  it("shades states by pre-launch interest and says so", async () => {
    await renderHome("pre_launch");
    expect(screen.getByText("Search interest (pre-launch window)")).toBeInTheDocument();
    expect(screen.getByText(/8 weeks before launch/)).toBeInTheDocument();
    // interest_post is null for every state before launch; only VT and WY lack pre-window data.
    const none = mapSection().querySelectorAll('[data-layer=states] path[data-step="none"]');
    expect([...none].map((p) => p.getAttribute("data-fips")).sort()).toEqual(["50", "56"]);
  });
});
