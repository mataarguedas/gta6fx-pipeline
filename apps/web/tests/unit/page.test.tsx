import { render, screen } from "@testing-library/react";

// Home page tests live in home.test.tsx.
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ cacheLife: vi.fn(), cacheTag: vi.fn() }));

import { SiteFooter } from "@/components/sections/SiteFooter";
import { getBundle, getManifest } from "@/lib/data";

beforeEach(() => vi.stubEnv("DATA_SOURCE", "fixture"));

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
