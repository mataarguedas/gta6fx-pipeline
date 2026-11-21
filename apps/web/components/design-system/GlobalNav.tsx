import Link from "next/link";

import { PRODUCT_NAME } from "@/lib/copy";
import { GLOBAL_NAV_LINKS } from "@/lib/site";

/** 44px global utility bar on Obsidian (DESIGN.md "Global Utility Navigation"). */
export function GlobalNav() {
  return (
    <header className="bg-obsidian">
      <nav
        aria-label="Global"
        className="mx-auto flex h-44 max-w-[1024px] items-center justify-between gap-16 px-16 text-utility-nav text-porcelain/80"
      >
        <Link href="/" className="font-semibold text-utility-glyph hover:text-porcelain">
          {PRODUCT_NAME}
        </Link>
        <ul className="flex items-center gap-20">
          {GLOBAL_NAV_LINKS.map((l) => (
            <li key={l.href}>
              <Link href={l.href} className="hover:text-porcelain">
                {l.label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    </header>
  );
}
