import type { ReactNode } from "react";
import { SOURCE_LABELS, captainForm, emphasisParts, percent, points, type CaptainPlayer, type CaptaincyStep } from "@/lib/nexus";
import { CaptainFormChart } from "./charts/CaptainFormChart";

const SOURCES = ["learned", "nexus", "ensemble", "fpl-ep"] as const;
const COLORS = ["var(--series-home)", "var(--series-away)"];

export function CaptainLegend({ players }: { players: CaptainPlayer[] }) {
  return <div className="nx-legend">{players.slice(0, 2).map((p, i) => <span key={p.player}><i style={{ background: COLORS[i] }} />{p.player} {i === 0 ? "(C)" : "(V)"}</span>)}</div>;
}

/** One row per model: where it puts the captain and the vice-captain on a shared points scale. */
export function CaptainForecasts({ players }: { players: CaptainPlayer[] }) {
  const pair = players.slice(0, 2);
  const rows = SOURCES.filter((source) => pair.every((p) => p.models[source] != null));
  const scale = Math.max(...rows.flatMap((source) => pair.map((p) => p.models[source] ?? 0)), 1) * 1.08;
  const left = (value: number) => `${(value / scale) * 100}%`;
  return <div className="nx-dots">{rows.map((source) => {
    const [first, second] = pair.map((p) => p.models[source] as number);
    return <div className="nx-dots-row" key={source} title={`${SOURCE_LABELS[source]}: ${pair[0].player} ${points(first, 2)}, ${pair[1].player} ${points(second, 2)}`}>
      <span>{SOURCE_LABELS[source]}</span>
      <div className="nx-dots-track" aria-hidden="true">
        <i className="nx-dots-link" style={{ left: left(Math.min(first, second)), width: left(Math.abs(first - second)) }} />
        <i className="nx-dots-mark" style={{ left: left(first), background: COLORS[0] }} />
        <i className="nx-dots-mark" style={{ left: left(second), background: COLORS[1] }} />
      </div>
      <span className="nx-dots-values">{[first, second].map((value, i) => <span key={i}><i style={{ background: COLORS[i] }} /><b data-best={value === Math.max(first, second)}>{points(value)}</b></span>)}</span>
    </div>;
  })}</div>;
}

export function CaptainComparison({ step, gameweek }: { step?: CaptaincyStep; gameweek: number }) {
  const players = step?.players ?? [];
  if (!step || players.length < 2) return null;
  const [captain, vice] = players;
  const facts: Array<[string, (p: CaptainPlayer) => ReactNode]> = [
    ["Fixture", (p) => p.fixture ?? "-"],
    ["Chance of starting", (p) => percent(p.p_start)],
    ["Bookmakers' goals for the club", (p) => points(p.club_goals, 2)],
    ["Simulated middle result", (p) => points(p.range?.p50, 0)],
    ["Simulated range (8 in 10)", (p) => p.range ? `${points(p.range.p10, 0)} to ${points(p.range.p90, 0)}` : "-"],
    ["Blank: 2 points or fewer", (p) => percent(p.range?.blank)],
    ["Haul: 10 points or more", (p) => percent(p.range?.haul)],
    ["Season points per match", (p) => points(p.season?.average)],
    ["Matches with 5+ points", (p) => p.season ? `${p.season.returns} of ${p.season.matches}` : "-"],
    ["Matches with 2 or fewer", (p) => p.season ? `${p.season.blanks} of ${p.season.matches}` : "-"],
    ["Expected goals + assists per 90", (p) => points(p.season?.xgi90, 2)],
  ];
  return <section className="nx-section" id="captain">
    <div className="nx-section-head"><div><span className="section-label">CAPTAIN CHECK</span><h2>{captain.player} or {vice.player}?</h2>
      <p>{step.summary} {step.note}</p></div></div>
    <div className="nx-grid-even">
      <div className="card workspace-panel">
        <div className="nx-panel-head"><h3>GW{gameweek} forecasts</h3><CaptainLegend players={players} /></div>
        <CaptainForecasts players={players} />
        <p className="workspace-footnote mt-4">Predicted points before the armband doubles them, adjusted for availability. Bold is the higher of the two.</p>
        <div className="nx-panel-head mt-6"><h3>Points by gameweek</h3></div>
        <CaptainFormChart first={captain.player} second={vice.player} data={captainForm(captain, vice)} />
      </div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Captain options compared</caption>
        <thead><tr><th>Evidence</th>{players.map((p) => <th className="num" key={p.player}>{p.player}</th>)}</tr></thead>
        <tbody>{facts.map(([label, value]) => <tr key={label}><td style={{ whiteSpace: "normal" }}>{label}</td>{players.map((p) => <td className="num" key={p.player}><strong className="text-fg">{value(p)}</strong></td>)}</tr>)}</tbody>
      </table></div>
    </div>
    <p className="workspace-footnote mt-3">If the captain does not play at all, the vice-captain&apos;s points are doubled instead. A short substitute appearance keeps the armband on the captain.</p>
    {step.opinion && <div className="card nx-quote mt-4"><span className="section-label">INDEPENDENT OPINION</span><pre>{emphasisParts(step.opinion).map((part, i) => part.bold ? <strong key={i}>{part.text}</strong> : part.text)}</pre></div>}
  </section>;
}
