import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  BluePill,
  CarbonPanel,
  FeatureTile,
  GlobalNav,
  LocalNav,
  MethodsAgreementBadge,
  NewMarker,
  OutlinedPill,
  PaleCard,
  PriceCapsule,
  VerdictBadge,
} from "@/components/design-system";
import type { Verdict } from "@/lib/generated/types";

describe("GlobalNav", () => {
  it("is a 44px Obsidian bar with the wordmark and three links", () => {
    render(<GlobalNav />);
    const nav = screen.getByRole("navigation", { name: "Global" });
    expect(nav).toHaveClass("h-44", "text-utility-nav");
    expect(nav.parentElement).toHaveClass("bg-obsidian");
    expect(screen.getByRole("link", { name: "GTA 6 Effect Tracker" })).toHaveAttribute("href", "/");
    for (const [name, href] of [["Methodology", "/methodology"], ["GTA V", "/gta-v"], ["About", "/about"]]) {
      expect(screen.getByRole("link", { name })).toHaveAttribute("href", href);
    }
  });
});

describe("LocalNav", () => {
  it("is sticky Graphite with a 20px radius, keyline, section links and a blue CTA", () => {
    render(
      <LocalNav
        label="GTA 6 Effect Tracker"
        links={[{ href: "#map", label: "Map" }, { href: "#cities", label: "Cities" }]}
        cta={{ href: "/methodology", label: "Read the methodology" }}
      />,
    );
    const nav = screen.getByRole("navigation", { name: "GTA 6 Effect Tracker sections" });
    expect(nav).toHaveClass("bg-graphite", "rounded-navigation", "shadow-subtle");
    expect(nav.parentElement).toHaveClass("sticky", "top-0");
    expect(screen.getByRole("link", { name: "Map" })).toHaveAttribute("href", "#map");
    expect(screen.getByRole("link", { name: "Read the methodology" })).toHaveClass("bg-apple-blue");
  });
});

describe("pills", () => {
  it("BluePill is an Apple Blue 170px pill link", () => {
    render(<BluePill href="/gta-v">See 2013</BluePill>);
    const link = screen.getByRole("link", { name: "See 2013" });
    expect(link).toHaveClass("bg-apple-blue", "rounded-buttons", "text-white", "text-utility-nav", "px-14", "py-7");
  });

  it("OutlinedPill renders a link or a toggle button", () => {
    const onClick = vi.fn();
    render(
      <>
        <OutlinedPill href="/about">About</OutlinedPill>
        <OutlinedPill onClick={onClick} pressed={false}>
          View as table
        </OutlinedPill>
      </>,
    );
    expect(screen.getByRole("link", { name: "About" })).toHaveClass("border-slate", "rounded-pills");
    const btn = screen.getByRole("button", { name: "View as table" });
    expect(btn).toHaveAttribute("aria-pressed", "false");
    btn.click();
    expect(onClick).toHaveBeenCalledOnce();
  });
});

describe("surfaces", () => {
  it("PriceCapsule", () => {
    render(<PriceCapsule>95% interval −3.8% to +1.5%</PriceCapsule>);
    expect(screen.getByText(/95% interval/)).toHaveClass("bg-capsule", "rounded-compact-buttons", "text-white/80");
  });

  it("FeatureTile is a labelled black 28px tile", () => {
    render(
      <FeatureTile title="Robbery" metric="+2.1%">
        95% interval −1.0% to +5.2%
      </FeatureTile>,
    );
    const tile = screen.getByRole("article", { name: "Robbery" });
    expect(tile).toHaveClass("bg-obsidian", "rounded-cards");
    expect(screen.getByText("+2.1%")).toHaveClass("text-feature-stat", "text-porcelain");
    expect(screen.getByText(/95% interval/)).toHaveClass("text-ash");
  });

  it("CarbonPanel is a labelled Carbon region with 28px corners", () => {
    render(<CarbonPanel title="Cities" description="Every included city." id="cities" />);
    const region = screen.getByRole("region", { name: "Cities" });
    expect(region).toHaveClass("bg-carbon", "rounded-cards");
    expect(region).toHaveAttribute("id", "cities");
    expect(region.className).not.toMatch(/shadow-(?!subtle)/);
  });

  it("PaleCard is white with Carbon text and Cobalt links", () => {
    render(
      <PaleCard title="What happened in 2013">
        <a href="/gta-v">See GTA V</a>
      </PaleCard>,
    );
    const card = screen.getByRole("article", { name: "What happened in 2013" });
    expect(card).toHaveClass("bg-white", "text-carbon", "rounded-cards");
    expect(card.className).toContain("[&_a]:text-cobalt-link");
  });

  it("NewMarker is text-only copper, lighter on dark surfaces", () => {
    render(
      <>
        <NewMarker>Updated Dec 14, 2026</NewMarker>
        <NewMarker surface="light">New</NewMarker>
      </>,
    );
    expect(screen.getByText("Updated Dec 14, 2026")).toHaveClass("text-copper-new-on-dark", "font-semibold");
    expect(screen.getByText("New")).toHaveClass("text-copper-new");
    expect(screen.getByText("New").className).not.toMatch(/\bbg-/);
  });
});

describe("VerdictBadge", () => {
  it.each<[Verdict, string, string]>([
    ["increase", "Increase", "text-data-increase"],
    ["decrease", "Decrease", "text-data-decrease"],
    ["no_detectable_change", "No detectable change", "text-data-no-change"],
    ["insufficient_data", "Insufficient data", "text-data-no-change"],
  ])("%s shows text, an icon, and its color token", (verdict, label, cls) => {
    const { container } = render(<VerdictBadge verdict={verdict} />);
    const badge = container.querySelector(`[data-verdict="${verdict}"]`)!;
    expect(badge).toHaveTextContent(label);
    expect(badge).toHaveClass(cls);
    expect(badge.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(badge).toHaveAttribute("title");
  });
});

describe("MethodsAgreementBadge", () => {
  it("shows disagreement prominently", () => {
    render(<MethodsAgreementBadge agree={false} />);
    expect(screen.getByText("Methods disagree")).toHaveClass("border-porcelain", "text-porcelain", "text-body-strong");
  });
  it.each<[boolean | null, string]>([
    [true, "Methods agree"],
    [null, "Methods not compared"],
  ])("agree=%s", (agree, label) => {
    render(<MethodsAgreementBadge agree={agree} />);
    expect(screen.getByText(label)).toHaveClass("text-ash");
  });
});
