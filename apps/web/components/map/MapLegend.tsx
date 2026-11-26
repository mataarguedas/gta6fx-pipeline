import type { AppStatus, Verdict } from "@/lib/generated/types";
import { NO_EXPOSURE_DATA, NOT_YET_ESTIMATED, STALE_DATA, verdictLabel } from "@/lib/copy";
import { EXPOSURE_STEPS, dotStyle, exposureFill, type ExposureWindow } from "@/lib/map";

/** CSS-only hatch matching the map's "no data" SVG pattern, built from tokens. */
const HATCH_STYLE = {
  backgroundImage:
    "repeating-linear-gradient(45deg, var(--color-slate) 0 1.5px, var(--color-graphite) 1.5px 5px)",
};

function Dot({ className }: { className: string }) {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true" focusable="false">
      <circle cx="7" cy="7" r="5.5" className={className} strokeWidth="1.5" />
    </svg>
  );
}

const VERDICT_KEYS: { verdict: Verdict; label: string }[] = [
  { verdict: "decrease", label: verdictLabel("decrease") },
  { verdict: "no_detectable_change", label: `${verdictLabel("no_detectable_change")} / ${verdictLabel("insufficient_data").toLowerCase()}` },
  { verdict: "increase", label: verdictLabel("increase") },
];

/** Legends for both encodings: state shading (exposure) and city dots (verdict, size). */
export function MapLegend({ window, status }: { window: ExposureWindow; status: AppStatus }) {
  return (
    <div className="flex flex-col gap-16 text-body text-ash md:flex-row md:justify-between md:gap-32">
      <div>
        <p className="mb-6 text-porcelain/80">
          Search interest {window === "pre" ? "(pre-launch window)" : "(since launch)"}
        </p>
        <ul className="flex flex-wrap items-center gap-x-8 gap-y-6" aria-label="State shading scale">
          {EXPOSURE_STEPS.map((s, i) => (
            <li key={s.low} className="flex flex-col items-center gap-4">
              <span className="block h-10 w-44 rounded-[2px]" style={{ backgroundColor: exposureFill(i) }} aria-hidden="true" />
              <span>
                {s.low}–{s.high}
              </span>
            </li>
          ))}
          <li className="ml-8 flex flex-col items-center gap-4">
            <span className="block h-10 w-44 rounded-[2px]" style={HATCH_STYLE} aria-hidden="true" />
            <span>{NO_EXPOSURE_DATA}</span>
          </li>
        </ul>
      </div>
      <div>
        <p className="mb-6 text-porcelain/80">Cities (dot area scales with population)</p>
        <ul className="flex flex-wrap items-center gap-x-16 gap-y-6" aria-label="City dot key">
          {status === "estimating" ? (
            <>
              {VERDICT_KEYS.map((k) => (
                <li key={k.verdict} className="flex items-center gap-6">
                  <Dot className={dotStyle({ status, verdict: k.verdict, stale: false }).className} />
                  {k.label}
                </li>
              ))}
              <li className="flex items-center gap-6">
                <Dot className={dotStyle({ status, verdict: null, stale: true }).className} />
                {STALE_DATA}
              </li>
            </>
          ) : (
            <li className="flex items-center gap-6">
              <Dot className={dotStyle({ status, verdict: null, stale: false }).className} />
              City ({NOT_YET_ESTIMATED.toLowerCase()})
            </li>
          )}
        </ul>
      </div>
    </div>
  );
}
