import Link from "next/link";
import type { ReactNode } from "react";

import { cx } from "./cx";

export const BLUE_PILL_CLASSES =
  "inline-flex items-center justify-center rounded-buttons bg-apple-blue px-14 py-7 text-utility-nav text-white hover:bg-apple-blue/90";

/** Filled primary CTA: Apple Blue, 170px radius, 12px label (DESIGN.md "Blue Purchase Pill"). */
export function BluePill({ href, children, className }: { href: string; children: ReactNode; className?: string }) {
  return (
    <Link href={href} className={cx(BLUE_PILL_CLASSES, className)}>
      {children}
    </Link>
  );
}
