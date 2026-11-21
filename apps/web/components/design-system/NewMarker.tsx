import type { ReactNode } from "react";

/**
 * Text-only Copper status label, 12px/600, never in a badge container
 * (DESIGN.md "New Release Marker"). On dark surfaces it uses the lighter copper token,
 * because Copper New on black is below WCAG AA.
 */
export function NewMarker({ children, surface = "dark" }: { children: ReactNode; surface?: "dark" | "light" }) {
  return (
    <span
      className={`text-utility-nav font-semibold ${surface === "dark" ? "text-copper-new-on-dark" : "text-copper-new"}`}
    >
      {children}
    </span>
  );
}
