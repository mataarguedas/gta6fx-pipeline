import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ cacheLife: vi.fn(), cacheTag: vi.fn() }));

import { SiteFooter } from "@/components/sections/SiteFooter";
import { getBundle, getManifest } from "@/lib/data";
import HomePage from "@/app/page";

beforeEach(() => vi.stubEnv("DATA_SOURCE", "fixture"));

describe.each(["pre_launch", "collecting", "estimating"] as const)("HomePage stub (%s)", (state) => {
  beforeEach(() => vi.stubEnv("FIXTURE_STATE", state));

  it("renders the product title, local nav, and status", async () => {
    render(await HomePage());
    expect(screen.getByRole("heading", { level: 1, name: "GTA 6 Effect Tracker" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: /sections/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Read the methodology" })).toHaveAttribute("href", "/methodology");
    expect(screen.getByText(/Data through/)).toBeInTheDocument();
    expect(screen.getByText(/^Updated /)).toHaveClass("text-copper-new-on-dark");
  });
});

describe("SiteFooter", () => {
  it("lists sources, last run, the disclaimer, and the repo link", async () => {
    vi.stubEnv("FIXTURE_STATE", "estimating");
    const [bundle, manifest] = await Promise.all([getBundle(), getManifest()]);
    render(<SiteFooter sources={bundle.sources} manifest={manifest} />);
    expect(screen.getByRole("contentinfo")).toBeInTheDocument();
    for (const s of bundle.sources) expect(screen.getByRole("link", { name: s.name })).toHaveAttribute("href", s.url);
    expect(screen.getByText(/Last run Jan 20, 2027, 09:00 UTC/)).toBeInTheDocument();
    expect(screen.getByText("Not affiliated with Rockstar Games or Take-Two Interactive.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Source code" })).toBeInTheDocument();
  });
});
