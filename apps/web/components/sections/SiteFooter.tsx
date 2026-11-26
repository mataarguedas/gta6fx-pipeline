import type { Manifest, Source } from "@/lib/generated/types";
import { DISCLAIMER } from "@/lib/copy";
import { formatDate, formatDateTimeUtc } from "@/lib/format";
import { REPO_URL } from "@/lib/site";

/** Footer: sources, last run, non-affiliation disclaimer, repo link (PRD §7.2 item 6). */
export function SiteFooter({ sources, manifest }: { sources: readonly Source[]; manifest: Manifest }) {
  return (
    <footer className="mt-auto border-t border-steel bg-obsidian">
      <div className="mx-auto flex max-w-[1024px] flex-col gap-16 px-16 py-32 text-utility-nav text-ash">
        <section aria-labelledby="footer-sources">
          <h2 id="footer-sources" className="mb-8 font-semibold text-porcelain/80">
            Data sources
          </h2>
          <ul className="flex flex-wrap gap-x-16 gap-y-8">
            {sources.map((s) => (
              <li key={s.url}>
                {/* py-4 + gap-y-8 keep 24px touch targets (Lighthouse target-size). */}
                <a href={s.url} className="inline-block py-4 text-electric-link hover:underline" rel="noopener noreferrer">
                  {s.name}
                </a>
              </li>
            ))}
          </ul>
        </section>
        <p>
          Last run {formatDateTimeUtc(manifest.generated_at)}. Data through{" "}
          {formatDate(manifest.data_through)}.
        </p>
        <p>{DISCLAIMER}</p>
        <p>
          <a href={REPO_URL} className="text-electric-link hover:underline" rel="noopener noreferrer">
            Source code
          </a>
        </p>
      </div>
    </footer>
  );
}
