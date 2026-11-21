import type { Metadata } from "next";

export const metadata: Metadata = { title: "Methodology" };

const SECTIONS = [
  { id: "model-a", title: "Model A: counterfactual time series" },
  { id: "model-b", title: "Model B: interrupted time series" },
  { id: "model-c", title: "Model C: dose-response difference-in-differences" },
  { id: "placebos", title: "Placebo launch dates" },
  { id: "pooling", title: "Pooling and multiple comparisons" },
  { id: "verdicts", title: "Verdict rule" },
  { id: "limitations", title: "Limitations" },
] as const;

/** Methodology stub: the full write-up lands in Prompt 19. */
export default function MethodologyPage() {
  return (
    <main id="main" className="mx-auto flex w-full max-w-[1024px] flex-1 flex-col gap-24 px-16 py-48">
      <h1 className="font-display text-hero-product-name text-porcelain">Methodology</h1>
      <nav aria-label="On this page">
        <ul className="flex flex-col gap-4 text-body">
          {SECTIONS.map((s) => (
            <li key={s.id}>
              <a href={`#${s.id}`} className="text-electric-link hover:underline">
                {s.title}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      {SECTIONS.map((s) => (
        <section key={s.id} id={s.id} aria-labelledby={`${s.id}-h`}>
          <h2 id={`${s.id}-h`} className="font-display text-product-label text-porcelain">
            {s.title}
          </h2>
          <p className="mt-8 text-body text-ash">Coming with the full methodology page.</p>
        </section>
      ))}
    </main>
  );
}
