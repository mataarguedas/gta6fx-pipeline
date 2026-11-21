import { useId, type ReactNode } from "react";

import { cx } from "./cx";

/** Black 28px tile with a centered metric and Ash support copy (DESIGN.md "Feature Metric Tile"). */
export function FeatureTile({
  title,
  metric,
  children,
  className,
}: {
  title: string;
  metric: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  const id = useId();
  return (
    <article
      aria-labelledby={id}
      className={cx(
        "flex flex-col items-center gap-8 rounded-cards bg-obsidian p-16 text-center",
        className,
      )}
    >
      <h3 id={id} className="text-body text-ash">
        {title}
      </h3>
      <div className="font-display text-feature-stat text-porcelain">{metric}</div>
      {children ? <div className="text-body text-ash">{children}</div> : null}
    </article>
  );
}
