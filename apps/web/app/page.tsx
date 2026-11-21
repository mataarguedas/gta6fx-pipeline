import { LocalNav, NewMarker } from "@/components/design-system";
import { PRODUCT_NAME, dataThroughText, statusLabel, updatedText } from "@/lib/copy";
import { getBundle } from "@/lib/data";
import { HOME_SECTIONS, ROUTES } from "@/lib/site";

/** Home stub. The map hero and headline land in Prompt 18, the panels in Prompt 19. */
export default async function HomePage() {
  const bundle = await getBundle();
  return (
    <>
      <LocalNav
        label={PRODUCT_NAME}
        links={HOME_SECTIONS}
        cta={{ href: ROUTES.methodology, label: "Read the methodology" }}
      />
      <main id="main" className="mx-auto flex w-full max-w-[1024px] flex-1 flex-col gap-12 px-16 py-48">
        <NewMarker>{updatedText(bundle.generated_at)}</NewMarker>
        <h1 className="font-display text-hero-product-name text-porcelain">{PRODUCT_NAME}</h1>
        <p className="max-w-[640px] text-body text-ash">
          Estimating whether reported crime in the United States changed after the launch of GTA 6:
          up, down, or no detectable change.
        </p>
        <p className="text-body text-ash">
          {statusLabel(bundle.status)} · {dataThroughText(bundle.data_through)}
        </p>
      </main>
    </>
  );
}
