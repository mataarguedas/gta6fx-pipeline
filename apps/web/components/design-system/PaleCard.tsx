import { useId, type ReactNode } from "react";

import { cx } from "./cx";

/** White comparison card, Carbon text, Cobalt links (DESIGN.md "Pale Comparison Card"). Use rarely. */
export function PaleCard({ title, children, className }: { title: string; children?: ReactNode; className?: string }) {
  const id = useId();
  return (
    <article
      aria-labelledby={id}
      className={cx(
        "rounded-cards bg-white p-16 text-carbon [&_a]:text-cobalt-link [&_a:hover]:underline",
        className,
      )}
    >
      <h3 id={id} className="font-display text-product-label">
        {title}
      </h3>
      {children ? <div className="mt-8 text-body">{children}</div> : null}
    </article>
  );
}
