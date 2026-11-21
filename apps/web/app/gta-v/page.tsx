import type { Metadata } from "next";

import { MethodsAgreementBadge, PriceCapsule } from "@/components/design-system";
import { dataThroughText, estimateText, intervalCapsuleText } from "@/lib/copy";
import { getGtavBundle } from "@/lib/data";

export const metadata: Metadata = { title: "GTA V (2013)" };

/** GTA V stub: the same layout as home, fed by the GTA V bundle, lands in Prompt 19. */
export default async function GtavPage() {
  const bundle = await getGtavBundle();
  const h = bundle.headline;
  return (
    <main id="main" className="mx-auto flex w-full max-w-[1024px] flex-1 flex-col gap-12 px-16 py-48">
      <h1 className="font-display text-hero-product-name text-porcelain">What happened after GTA V (2013)</h1>
      {h ? (
        <>
          <p className="text-body text-porcelain">{estimateText(h)}</p>
          <PriceCapsule className="self-start">{intervalCapsuleText(h)}</PriceCapsule>
          <MethodsAgreementBadge agree={h.methods_agree} />
          <p className="max-w-[640px] text-body text-ash">{h.summary.text}</p>
        </>
      ) : null}
      <p className="text-body text-ash">{dataThroughText(bundle.data_through)}</p>
    </main>
  );
}
