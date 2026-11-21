import Link from "next/link";
import type { ReactNode } from "react";

import { cx } from "./cx";

export const OUTLINED_PILL_CLASSES =
  "inline-flex items-center justify-center rounded-pills border border-slate bg-transparent px-14 py-7 text-utility-nav text-porcelain hover:border-porcelain";

/** Secondary control: transparent, 1px Slate outline (DESIGN.md "Outlined Explore Pill"). */
export function OutlinedPill(
  props:
    | { href: string; children: ReactNode; className?: string }
    | { onClick: () => void; children: ReactNode; className?: string; pressed?: boolean },
) {
  if ("href" in props) {
    return (
      <Link href={props.href} className={cx(OUTLINED_PILL_CLASSES, props.className)}>
        {props.children}
      </Link>
    );
  }
  return (
    <button
      type="button"
      onClick={props.onClick}
      aria-pressed={props.pressed}
      className={cx(OUTLINED_PILL_CLASSES, props.className)}
    >
      {props.children}
    </button>
  );
}
