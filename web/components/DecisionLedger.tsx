import type { DecisionScore } from "@/lib/nexus-queries";

function finalConditional({ status, details }: DecisionScore) {
  const final = details.revisions?.[0];
  const saved = details.last_technically_valid;
  // A later blocked revision can leave an earlier score in this field.
  if (status !== "unavailable" || details.reason !== "final brief: conditional"
      || final?.status !== "conditional" || !final.generated_at
      || saved?.generated_at !== final.generated_at || saved.score?.status !== "scored") return null;
  return saved.score;
}

function DecisionRows({ row }: { row: DecisionScore }) {
  const scored = row.status === "scored";
  const result = scored ? row.details : finalConditional(row);
  const roll = result?.options_before_deadline?.find(o => o.kind === "roll");
  const played = row.details.actual_lineup?.status === "scored" ? row.details.actual_lineup : null;
  const net = scored ? row.recommendedNet : result?.recommended_net_points;
  const model = net ?? (scored && row.recommendedPoints != null ? `${row.recommendedPoints} gross` : "—");
  return <tbody>
    <tr>
      <td><strong>GW{row.gameweek}</strong>{row.details.final === false && <small className="block">Provisional</small>}</td>
      <td className="num"><span className="nx-points">{row.actualNet ?? (row.actualPoints != null ? `${row.actualPoints} gross` : "—")}</span>
        {played?.armband && <small className="block">{played.armband} (C)</small>}</td>
      <td className="num">{model}
        {result?.captain && <small className="block">{result.captain} (C)</small>}
        {scored && !!row.recommendedHitCost && <small className="block">{row.recommendedPoints} − {row.recommendedHitCost} hit</small>}</td>
      <td className="num">{roll?.net ?? "—"}</td>
      <td><span className="nx-chip" data-tone={scored ? "good" : "warning"}>
        {scored ? "Scored" : result ? "Conditional · not scored" : "Not scored"}
      </span></td>
    </tr>
    <tr><td colSpan={5} style={{ whiteSpace: "normal" }}>
      {result ? <>
        <p><strong>{scored ? "Model pick" : "Conditional replay"}</strong>
          {" · "}{result.moves?.length ? result.moves.map(m => `${m.player_out} → ${m.player_in}`).join(" · ") : "Roll"}</p>
        {played?.armband && result.net_with_actual_captain != null && roll?.net_with_actual_captain != null &&
          <p>With your captain {played.armband} in both lineups, the model pick scores {result.net_with_actual_captain} net and rolling scores {roll.net_with_actual_captain} net.</p>}
        {scored && <p>Best possible with the model&apos;s squad in hindsight {row.hindsightPoints ?? "—"} gross
          {result.best_captain && <> with {result.best_captain} as captain</>}.
          {" "}Points missed through lineup and captain choices {row.regret ?? "—"}.
          {" "}Points behind the best saved option {row.transferRegret ?? "—"}.</p>}
      </> : <p>{row.details.reason ?? "No actionable final brief."}</p>}
      {Object.entries(row.details.transfer_policy?.paths ?? {}).map(([policy, scores]) =>
        <p key={policy}><strong>{policy === "roll" ? "Roll" : "Transfer"} plan</strong>
          {" / "}First week {scores.first_week ?? "pending"} / Four weeks {scores.four_weeks ?? "pending"}
          {row.details.transfer_policy?.confirmed === false && " (conditional squad inputs)"}</p>)}
      {played?.hindsight_points != null && <p>
        In hindsight, your squad could score {played.hindsight_points} gross
        {!!played.hindsight_in?.length && !!played.hindsight_out?.length &&
          <> by starting {played.hindsight_in.join(", ")} in place of {played.hindsight_out.join(", ")}</>}
        {played.hindsight_armband && <> with {played.hindsight_armband} as captain</>}.
      </p>}
    </td></tr>
  </tbody>;
}

export function DecisionLedger({ record }: { record: DecisionScore[] }) {
  return <section className="nx-section" id="decision-ledger">
    <div className="nx-section-head"><div><span className="section-label">DECISION LEDGER</span>
      <h2>How past briefs turned out</h2>
      <p>Only an actionable final brief before the deadline counts toward the model&apos;s record.
        Conditional replays are shown separately for review. Scores include substitutions, captain points and chips.
        Net scores deduct transfer hits. Roll uses the saved lineup without transfers.</p>
    </div></div>
    {!record.length ? <div className="card nx-empty">No results saved yet.</div> :
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Actual points compared with the final model pick and rolling transfers</caption>
        <thead><tr><th>Gameweek</th><th className="num">You (net)</th><th className="num">Model (net)</th>
          <th className="num">Roll (net)</th><th>Final brief</th></tr></thead>
        {record.map(row => <DecisionRows key={row.gameweek} row={row} />)}
      </table></div>}
  </section>;
}
