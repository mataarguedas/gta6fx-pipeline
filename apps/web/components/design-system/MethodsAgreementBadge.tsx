import { methodsAgreementLabel } from "@/lib/copy";

import { cx } from "./cx";

/**
 * Models A and B agreement (PRD §5.6). "Methods disagree" is shown prominently:
 * an outlined pill with a warning glyph and bright text.
 */
export function MethodsAgreementBadge({ agree, className }: { agree: boolean | null; className?: string }) {
  const label = methodsAgreementLabel(agree);
  if (agree === false) {
    return (
      <span
        data-agree="false"
        className={cx(
          "inline-flex items-center gap-6 rounded-pills border border-porcelain px-10 py-4 text-body-strong text-porcelain",
          className,
        )}
      >
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden focusable={false}>
          <path d="M6 1 L11 11 H1 Z" fill="none" stroke="currentColor" strokeWidth="1.3" />
          <rect x="5.4" y="4.5" width="1.2" height="3.5" fill="currentColor" />
          <rect x="5.4" y="8.8" width="1.2" height="1.2" fill="currentColor" />
        </svg>
        {label}
      </span>
    );
  }
  return (
    <span
      data-agree={agree === null ? "null" : "true"}
      className={cx("inline-flex items-center gap-6 text-body text-ash", className)}
    >
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden focusable={false}>
        {agree ? (
          <path d="M2 6.5 L5 9.5 L10 3" fill="none" stroke="currentColor" strokeWidth="1.5" />
        ) : (
          <rect x="2" y="5.25" width="8" height="1.5" fill="currentColor" />
        )}
      </svg>
      {label}
    </span>
  );
}
