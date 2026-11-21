import type { Verdict } from "@/lib/generated/types";
import { verdictDescription, verdictLabel } from "@/lib/copy";

import { cx } from "./cx";

/** Data-color token class per verdict (decrease blue, no change / insufficient ash, increase yellow). */
export const VERDICT_TEXT_CLASS: Record<Verdict, string> = {
  increase: "text-data-increase",
  decrease: "text-data-decrease",
  no_detectable_change: "text-data-no-change",
  insufficient_data: "text-data-no-change",
};

function VerdictIcon({ verdict }: { verdict: Verdict }) {
  const common = { width: 12, height: 12, viewBox: "0 0 12 12", "aria-hidden": true, focusable: false } as const;
  switch (verdict) {
    case "increase":
      return (
        <svg {...common}>
          <path d="M6 1 L11 10 H1 Z" fill="currentColor" />
        </svg>
      );
    case "decrease":
      return (
        <svg {...common}>
          <path d="M6 11 L1 2 H11 Z" fill="currentColor" />
        </svg>
      );
    case "no_detectable_change":
      return (
        <svg {...common}>
          <rect x="1" y="5" width="10" height="2" fill="currentColor" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2 2" />
        </svg>
      );
  }
}

/** Verdict as text + icon + color: never color alone (PRD §7.2, §7.3). */
export function VerdictBadge({ verdict, className }: { verdict: Verdict; className?: string }) {
  return (
    <span
      data-verdict={verdict}
      title={verdictDescription(verdict)}
      className={cx("inline-flex items-center gap-6 text-body-strong", VERDICT_TEXT_CLASS[verdict], className)}
    >
      <VerdictIcon verdict={verdict} />
      <span>{verdictLabel(verdict)}</span>
    </span>
  );
}
