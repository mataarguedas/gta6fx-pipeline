import { FeatureTile, MethodsAgreementBadge, VerdictBadge } from "@/components/design-system";
import type { AppStatus, OffenseEffect } from "@/lib/generated/types";
import { NOT_YET_ESTIMATED, OFFENSE_ORDER, offenseLabel, verdictLabel } from "@/lib/copy";
import { formatInteger, formatInterval, formatPct } from "@/lib/format";

/**
 * One Feature Metric Tile per offense group (PRD §7.2 item 5): effect, 95% interval,
 * verdict. Before estimates exist, a baseline tile (average daily count before launch)
 * replaces them; per-offense baselines are not part of the published contract.
 */
export function OffenseGrid({
  offenses,
  status,
  baseline,
  emptyNote,
}: {
  offenses: readonly OffenseEffect[];
  status: AppStatus;
  baseline?: number | null;
  emptyNote?: string;
}) {
  if (status !== "estimating") {
    return (
      <div className="grid grid-cols-1 gap-12 sm:grid-cols-2" data-testid="offense-baseline">
        <FeatureTile
          title="Average reported incidents per day before launch"
          metric={baseline == null ? "—" : formatInteger(baseline)}
        >
          All offenses, pooled across included cities, complete days only.
        </FeatureTile>
        <FeatureTile title="Offense estimates" metric={NOT_YET_ESTIMATED}>
          {OFFENSE_ORDER.map((o) => offenseLabel(o)).join(", ")}.
        </FeatureTile>
      </div>
    );
  }

  const ordered = [...offenses].sort((a, b) => OFFENSE_ORDER.indexOf(a.offense) - OFFENSE_ORDER.indexOf(b.offense));
  if (ordered.length === 0) {
    return <p className="text-body text-ash">{emptyNote ?? "No offense groups could be estimated."}</p>;
  }
  return (
    <ul className="grid grid-cols-1 gap-12 sm:grid-cols-2 lg:grid-cols-4" aria-label="Offense groups">
      {ordered.map(({ offense, effect }) => (
        <li key={offense} data-offense={offense} className="flex">
          <FeatureTile
            className="w-full"
            title={offenseLabel(offense)}
            metric={effect.effect_pct === null ? verdictLabel(effect.verdict) : formatPct(effect.effect_pct)}
          >
            <span className="flex flex-col items-center gap-6">
              {effect.ci_low !== null && effect.ci_high !== null ? (
                <span>95% interval {formatInterval(effect.ci_low, effect.ci_high)}</span>
              ) : null}
              <VerdictBadge verdict={effect.verdict} />
              {effect.methods_agree === false ? <MethodsAgreementBadge agree={false} /> : null}
            </span>
          </FeatureTile>
        </li>
      ))}
    </ul>
  );
}
