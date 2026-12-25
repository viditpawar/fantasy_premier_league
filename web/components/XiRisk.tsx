import { matchExposure, percent, points, rangeGeometry } from "@/lib/nexus";
import type { BriefPlayer, XiOutlook } from "@/lib/nexus-queries";

/** How wide each starter's simulated week is, and how much of the XI rests on each match. */
export function XiRisk({ starters, outlook, captain, gameweek }: { starters: BriefPlayer[]; outlook: XiOutlook[]; captain?: number | null; gameweek: number }) {
  const byCode = new Map(outlook.map((row) => [row.playerCode, row]));
  const rows = starters.flatMap((player) => {
    const range = player.player_code == null ? undefined : byCode.get(player.player_code);
    return range ? [{ player, range }] : [];
  }).sort((a, b) => b.range.mean - a.range.mean);
  if (!rows.length) return null;
  const scale = Math.max(...rows.map(({ range }) => range.p90), 1);
  const matches = matchExposure(rows.map(({ player, range }) => ({
    name: player.player, team: player.team, fixture: range.fixture, predicted: player.predicted, captain: player.player_code === captain,
  })));
  const top = Math.max(...matches.map((m) => m.share), 0.01);
  return <section className="nx-section" id="risk">
    <div className="nx-section-head"><div><span className="section-label">RISK IN THE XI</span><h2>Range and concentration</h2>
      <p>Each starter&apos;s week simulated 10,000 times, and the share of the XI&apos;s projected points that depends on each match.</p></div></div>
    <div className="nx-grid-even">
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Simulated GW{gameweek} points for each starter</caption>
        <thead><tr><th>Starter</th><th>Range, 8 in 10 weeks</th><th className="num">Blank</th><th className="num">Haul</th></tr></thead>
        <tbody>{rows.map(({ player, range }) => {
          const shape = rangeGeometry(range.p10, range.mean, range.p90, scale);
          return <tr key={player.player_id}>
            <td><span className="nx-player"><span><strong>{player.player}{player.player_code === captain ? " (C)" : ""}</strong><small>{range.fixture ?? "No match"}</small></span></span></td>
            <td><div className="nx-range nx-range-tight" title={`${player.player}: ${range.p10} to ${range.p90} points, average ${points(range.mean)}`}><div className="nx-range-track" aria-hidden="true"><span className="nx-range-band" style={{ left: `${shape.left}%`, width: `${shape.width}%` }} /><span className="nx-range-mark" style={{ left: `${shape.marker}%` }} /></div><span className="nx-range-text">{points(range.p10, 0)}–{points(range.p90, 0)}</span></div></td>
            <td className="num">{percent(range.blank)}</td><td className="num">{percent(range.haul)}</td>
          </tr>;
        })}</tbody>
      </table></div>
      <div className="card workspace-panel">
        <div className="nx-panel-head"><h3>Points by match</h3></div>
        <ul className="nx-exposure">{matches.map((m) => <li key={m.match}>
          <div><strong>{m.match}</strong><b>{percent(m.share)}</b></div>
          <span className="nx-bar" aria-hidden="true"><span style={{ width: `${(m.share / top) * 100}%` }} /></span>
          <small>{m.players.join(", ")}</small>
        </li>)}</ul>
        <p className="workspace-footnote mt-4">The captain counts twice. The more points rest on one match, the more one surprise result can hurt.</p>
      </div>
    </div>
    <p className="workspace-footnote mt-3">In the ranges, the vertical line is the average. Single weeks are noisy: a blank (2 points or fewer) is the most common result for many good picks. Ranges come from the Nexus simulation, which does not decide the advice.</p>
  </section>;
}
