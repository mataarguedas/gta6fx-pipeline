import { useId, type ReactNode } from "react";

import { cx } from "./cx";

/** Carbon content band with 28px corners and no shadow (DESIGN.md "Upgrade Comparison Panel"). */
export function CarbonPanel({
  title,
  description,
  children,
  id,
  className,
}: {
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  id?: string;
  className?: string;
}) {
  const headingId = useId();
  return (
    <section
      id={id}
      aria-labelledby={headingId}
      className={cx("scroll-mt-80 rounded-cards bg-carbon p-24 md:p-48", className)}
    >
      <h2 id={headingId} className="font-display text-section-title text-porcelain max-md:text-hero-product-name">
        {title}
      </h2>
      {description ? <p className="mt-8 max-w-[680px] text-body text-ash">{description}</p> : null}
      {children ? <div className="mt-24">{children}</div> : null}
    </section>
  );
}
