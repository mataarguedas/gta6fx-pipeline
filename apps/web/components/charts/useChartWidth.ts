"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";

/**
 * Applied to every chart <svg>: until the first measurement (server render, slow hydration)
 * the default-width drawing scales down to the container instead of overflowing it.
 */
export const FIT: CSSProperties = { maxWidth: "100%", height: "auto" };

/**
 * Width of the chart's container, tracked with ResizeObserver so text and marks keep their
 * real pixel size at every breakpoint (a scaled viewBox shrinks 12px labels to ~5px on a
 * phone). Server render and first paint use `initial`; the height is fixed, so the resize
 * after hydration causes no layout shift.
 */
export function useChartWidth<T extends HTMLElement>(initial = 720) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const w = Math.round(entries[0]?.contentRect.width ?? 0);
      if (w > 0) setWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}
