import Link from "next/link";

import { BluePill } from "./BluePill";

export interface NavLink {
  href: string;
  label: string;
}

/**
 * Sticky local section nav: Graphite, 20px radius, 1px keyline
 * (DESIGN.md "Product Section Navigation"), with one Blue Pill CTA.
 */
export function LocalNav({
  label,
  links,
  cta,
}: {
  label: string;
  links: readonly NavLink[];
  cta?: NavLink;
}) {
  return (
    <div className="sticky top-0 z-20 px-16 pt-8">
      <nav
        aria-label={`${label} sections`}
        className="mx-auto flex max-w-[1024px] items-center gap-16 rounded-navigation bg-graphite px-20 py-10 shadow-subtle"
      >
        {/* Phones: a 14px label so label + CTA fit 390px; truncation is the last resort. */}
        <span className="min-w-0 truncate font-display text-product-label text-porcelain max-sm:text-body-strong">
          {label}
        </span>
        <ul className="flex min-w-0 flex-1 items-center gap-20 overflow-x-auto text-section-nav text-porcelain/80 max-md:hidden">
          {links.map((l) => (
            <li key={l.href} className="shrink-0">
              <Link href={l.href} className="hover:text-porcelain">
                {l.label}
              </Link>
            </li>
          ))}
        </ul>
        {cta ? (
          <BluePill href={cta.href} className="ml-auto shrink-0">
            {cta.label}
          </BluePill>
        ) : null}
      </nav>
    </div>
  );
}
