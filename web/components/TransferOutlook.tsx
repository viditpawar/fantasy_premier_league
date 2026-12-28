import { getWorkspace } from "@/lib/workspace";
import { getTransferOutlook } from "@/lib/nexus-queries";
import { formatWhen } from "./NexusHeader";
import { AutoRefresh } from "./AutoRefresh";
import type { Brief } from "@/lib/nexus-queries";

export async function TransferOutlook({ brief }: { brief?: Brief }) {
  const { sb, season } = await getWorkspace();
  const result = await getTransferOutlook(sb, season, brief);
  if (!result) return null;
  const { open, comparison, stamp, useBrief, stale } = result;
  if (!comparison?.rows?.length || !stamp) {
    return <section className="card workspace-panel my-6"><h2>GW{open.id} {brief?.reviewed_plan ? "model comparison" : "transfer outlook"}</h2>
      <p className="workspace-copy">Waiting for a comparison for this deadline.</p><AutoRefresh seconds={300} /></section>;
  }
  const dates = [...new Set(comparison.rows.map(row => row.free_hit))];
  return <section className="nx-section" aria-label="Transfer timing">
    <div className="nx-section-head"><div><h2>GW{open.id} transfer outlook</h2>
      <p>{useBrief ? "Saved brief" : "Last locked squad"} · Updated {formatWhen(stamp.generated_at)} · Deadline {formatWhen(open.deadline_time)}</p>
    </div></div>
    <div className="card workspace-panel">
      <p className="workspace-copy">{comparison.summary}</p>
      <div className="overflow-x-auto mt-4"><table className="nx-table"><caption className="sr-only">Expected net points over {comparison.horizon} gameweeks</caption>
        <thead><tr><th>Free Hit timing</th><th className="num">Roll now</th><th className="num">{comparison.moves || "Transfer now"}</th></tr></thead>
        <tbody>{dates.map(date => <tr key={date ?? "open"}><th scope="row">{date ? "GW" + date : "Unpinned"}</th>
          {(["roll", "transfer"] as const).map(policy => {
            const row = comparison.rows.find(r => r.policy === policy && r.free_hit === date);
            return <td key={policy} className="num">{row ? row.expected_net.toFixed(2) :
              date === open.id && policy === "transfer" ? "No permanent move" : "Unavailable"}</td>;
          })}</tr>)}</tbody></table></div>
      <p className="workspace-footnote mt-3">Expected net points over {comparison.horizon} gameweeks, with later free transfers and current prices.
        {!useBrief && " Assumes no changes since the last locked squad. Selling prices and available transfers are estimated."}</p>
      {stale && <p role="status" className="availability-note">Awaiting a fresh forecast. Prices and team news may have changed.</p>}
      <AutoRefresh seconds={300} />
    </div>
  </section>;
}
