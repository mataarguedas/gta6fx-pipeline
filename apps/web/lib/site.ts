/** Site-wide constants: routes, repository link, navigation. */

export const REPO_URL = process.env.REPO_URL || "https://example.invalid/gta6-effect-tracker";

export const ROUTES = {
  home: "/",
  methodology: "/methodology",
  gtav: "/gta-v",
  about: "/about",
  city: (slug: string) => `/city/${slug}`,
} as const;

export const GLOBAL_NAV_LINKS = [
  { href: ROUTES.methodology, label: "Methodology" },
  { href: ROUTES.gtav, label: "GTA V" },
  { href: ROUTES.about, label: "About" },
] as const;

/** Home-page section anchors for the local nav (PRD §7.2 item 2). */
export const HOME_SECTIONS = [
  { href: "#map", label: "Map" },
  { href: "#headline", label: "Headline" },
  { href: "#cities", label: "Cities" },
  { href: "#offenses", label: "Offenses" },
  { href: "#methods", label: "Methods" },
] as const;
