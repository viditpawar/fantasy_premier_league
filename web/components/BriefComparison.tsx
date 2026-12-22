import type { ChampionStep } from "@/lib/nexus-queries";

interface ComparisonProps { champion: ChampionStep; gameweek: number }

function signed(value?: number) {
  return value == null ? "—" : `${value > 0 ? "+" : ""}${value.toFixed(2)}`;
}

function horizonLabel({ champion, gameweek }: ComparisonProps) {
  // Older Free Hit briefs stored the default planning window even though
  // that squad lasts one week. Its ordinary transfer alternatives still use it.
  const weeks = champion.horizon && Math.min(champion.horizon, 39 - gameweek);
  return weeks ? `${weeks} GW${weeks === 1 ? "" : "s"}` : "the planning window";
}

export function BriefGains(props: ComparisonProps) {
  const { champion, gameweek } = props;
  if (!champion.moves?.length) {
    const original = champion.model_pick;
    if (!original?.moves?.length) return null;
    return <p className="workspace-footnote mt-2">Original model pick <strong>
      {original.moves.map(m => m.player_out + " to " + m.player_in).join(", ")}</strong>
      {" "}({signed(original.next_gameweek_gain)} in GW{gameweek}, {signed(original.horizon_gain)} over {horizonLabel(props)}).
      {champion.decision_reason && <> Reviewed hold: {champion.decision_reason}</>}</p>;
  }
  const single = champion.action === "free_hit" || champion.horizon === 1 || gameweek === 38;
  return <p className="workspace-footnote mt-2">
    Compared with keeping your squad, the model projects
    {" "}<strong>{signed(champion.next_gameweek_gain ?? (single ? champion.horizon_gain : undefined))} points in GW{gameweek}</strong>
    {!single && <> and <strong>{signed(champion.horizon_gain)} points in total over {horizonLabel(props)}</strong></>}.
    {" "}It picks the captain each week and assumes no further transfers for either squad.
  </p>;
}

export function TransferOptions(props: ComparisonProps) {
  const { champion, gameweek } = props;
  if (!champion.roll && !champion.alternatives?.length) return null;
  const single = champion.horizon === 1 || gameweek === 38;
  const options = [
    ...(champion.moves?.length ? [{ ...champion, moves: champion.moves, transfers: champion.moves.length }] : []),
    ...(champion.alternatives ?? []),
  ];
  return <section className="nx-section" id="alternatives">
    <div className="nx-section-head"><div>
      <span className="section-label">ALTERNATIVES</span>
      <h2>Compare with rolling</h2>
      <p>Estimated point differences from keeping the original squad. The model picks the XI and captain each week. Neither squad makes later transfers.</p>
    </div></div>
    <div className="card overflow-x-auto"><table className="nx-table">
      <thead><tr><th>Moves</th><th className="num">Transfers</th><th className="num">GW{gameweek}</th>
        {!single && <th className="num">Total over {horizonLabel(props)}</th>}
      </tr></thead>
      <tbody>
        <tr><td>Roll</td><td className="num">0</td><td className="num">0.00</td>{!single && <td className="num">0.00</td>}</tr>
        {options.map((alt, index) => <tr key={index}>
          <td>{index === 0 && !!champion.moves?.length && <strong>Published pick</strong>}
            {alt.moves.map(m => <div key={m.player_out}>{m.player_out} → {m.player_in}</div>)}</td>
          <td className="num">{alt.transfers}</td>
          <td className="num">{signed(alt.next_gameweek_gain ?? (single ? alt.horizon_gain : undefined))}</td>
          {!single && <td className="num">{index === 0 && champion.action === "free_hit" ? "One week only" : signed(alt.horizon_gain)}</td>}
        </tr>)}
      </tbody>
    </table></div>
  </section>;
}

export function LineupNotes({ champion }: { champion: ChampionStep }) {
  return <>
    {champion.captain_note && <p className="workspace-footnote">{champion.captain_note}</p>}
    {!!champion.close_calls?.length && <div className="workspace-footnote">
      <strong>Close lineup calls</strong>
      <p>Each swap keeps a legal formation. The gap is the starter&apos;s forecast minus the reserve&apos;s.</p>
      <ul>{champion.close_calls.map(({ starter, reserve, gap }) => <li key={`${starter}-${reserve}`}>
        {starter} vs {reserve} <strong>{signed(gap)} pts</strong>
      </li>)}</ul>
    </div>}
  </>;
}
