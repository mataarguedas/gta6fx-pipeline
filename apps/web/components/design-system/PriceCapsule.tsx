import type { ReactNode } from "react";

import { cx } from "./cx";

/**
 * Dark Pricing Capsule: translucent graphite fill, 80% white text, 36px radius.
 * Here it carries the interval and verdict next to the headline number.
 */
export function PriceCapsule({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p
      className={cx(
        "inline-flex items-center rounded-compact-buttons bg-capsule px-16 py-8 text-body text-white/80",
        className,
      )}
    >
      {children}
    </p>
  );
}
