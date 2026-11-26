import { LocalNav } from "@/components/design-system";
import { UsMap } from "@/components/map/UsMap";
import { Headline } from "@/components/sections/Headline";
import { PRODUCT_NAME } from "@/lib/copy";
import { getBundle } from "@/lib/data";
import { HOME_SECTIONS, ROUTES } from "@/lib/site";

/**
 * Home, top to bottom (PRD §7.2): local nav → hero map → headline number, all on Obsidian.
 * The Carbon panels under the headline land in Prompt 19.
 */
export default async function HomePage() {
  const bundle = await getBundle();
  return (
    <>
      <LocalNav
        label={PRODUCT_NAME}
        links={HOME_SECTIONS}
        cta={{ href: ROUTES.methodology, label: "Read the methodology" }}
      />
      <main id="main" className="flex w-full flex-1 flex-col bg-obsidian">
        <UsMap bundle={bundle} />
        <Headline bundle={bundle} />
      </main>
    </>
  );
}
