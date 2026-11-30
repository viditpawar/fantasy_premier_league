import type { TransferPlan } from "@/lib/types";
import { SectionHeader } from "@/components/ui/SectionHeader";

const money = (tenths: number) => `£${(tenths / 10).toFixed(1)}m`;

/** A complete plan: every move is made together before the deadline. */
export function TransferPlanCard({ plan }: { plan: TransferPlan }) {
  const wildcard = plan.kind === "wildcard";
  const freeHit = plan.kind === "free_hit";
  return (
    <section>
      <SectionHeader
        title={wildcard ? "Play your Wildcard" : freeHit ? "Your Free Hit squad" : `Make ${plan.moves.length === 1 ? "this move" : `all ${plan.moves.length} moves`}`}
        hint={wildcard ? "Unlimited free changes this gameweek. Make every move below, then play the chip." : freeHit ? "For this gameweek only: your squad returns at the next deadline." : "These moves work together: one can fund or complete the other."}
      />
      <div className="card p-6">
        <ol className="space-y-2">
          {plan.moves.map((move, index) => (
            <li key={index} className="flex items-center justify-between gap-3 border-b border-border pb-2 text-[12px] last:border-0 last:pb-0">
              <span className="text-[9px] uppercase tracking-widest text-fg-subtle">{move.position}</span>
              <span className="flex-1 text-fg-muted line-through">{move.player_out}</span>
              <span aria-hidden="true" className="text-fg-subtle">→</span>
              <span className="flex-1 text-right font-medium">{move.player_in}</span>
            </li>
          ))}
        </ol>
        <dl className="mt-5 grid grid-cols-3 gap-3 border-t border-border pt-4 text-[11px]">
          <div><dt className="text-fg-subtle">Bank after</dt><dd className="font-medium">{money(plan.bankAfter)}</dd></div>
          <div><dt className="text-fg-subtle">This gameweek</dt><dd className="font-medium">+{plan.nextGameweekGain.toFixed(1)}</dd></div>
          {!freeHit && <div><dt className="text-fg-subtle">Next four</dt><dd className="font-medium">+{plan.horizonGain.toFixed(1)}</dd></div>}
        </dl>
        <p className="mt-4 text-[11px] leading-6 text-fg-muted">{plan.reasoning}</p>
        <p className="mt-2 text-[10px] leading-5 text-fg-subtle">Gains are predicted points against keeping your squad, not guaranteed returns.</p>
      </div>
    </section>
  );
}
