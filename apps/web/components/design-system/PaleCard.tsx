import { useId, type ReactNode } from "react";

import { cx } from "./cx";

/** White comparison card, Carbon text, Cobalt links (DESIGN.md "Pale Comparison Card"). Use rarely. */
export function PaleCard({
  title,
  children,
  className,
  headingLevel = 3,
}: {
  title: string;
  children?: ReactNode;
  className?: string;
  headingLevel?: 2 | 3;
}) {
  const id = useId();
  const Heading = headingLevel === 2 ? "h2" : "h3";
  return (
    <article
      aria-labelledby={id}
      className={cx(
        "rounded-cards bg-white p-16 text-carbon [&_a]:text-cobalt-link [&_a:hover]:underline",
        className,
      )}
    >
      <Heading id={id} className="font-display text-product-label">
        {title}
      </Heading>
      {children ? <div className="mt-8 text-body">{children}</div> : null}
    </article>
  );
}
