import Link from "next/link";
import type { Brief } from "@/lib/nexus-queries";
import { formatWhen } from "./NexusHeader";

export function ReviewedAdvice({ brief, stale, full = false }: {
  brief?: Brief; stale?: boolean; full?: boolean;
}) {
  const plan = brief?.reviewed_plan;
  if (!brief || !plan || brief.status === "blocked") return null;
  return <section id="reviewed-plan" className="nx-section" aria-label="Reviewed gameweek plan">
    <div className="card workspace-panel">
      <div className="nx-section-head"><div>
        <span className="section-label">GW{brief.gameweek} · {stale ? "Earlier review" : "Reviewed plan"} · {formatWhen(brief.deadline)} deadline</span>
        <h2>{plan.title}</h2>
        <p>{plan.summary}</p>
      </div></div>
      <div className="nx-facts">{plan.facts.map(([label, value]) =>
        <div className="nx-fact" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
      {stale && <p role="status" className="availability-note">This review is over six hours old. Check current prices and team news before acting.</p>}
      {full ? <>
        {plan.tables.map(({ title, columns, rows }) => <div key={title} className="mt-6">
          <h3 className="mb-2 font-semibold">{title}</h3>
          <div className="overflow-x-auto"><table className="nx-table" aria-label={title}>
            <thead><tr>{columns.map((column, i) => <th scope="col" key={column} className={i ? "num" : ""}>{column}</th>)}</tr></thead>
            <tbody>{rows.map(([name, ...cells]) => <tr key={name}><th scope="row">{name}</th>
              {cells.map((cell, i) => <td key={columns[i + 1]} className="num">{cell}</td>)}</tr>)}</tbody>
          </table></div>
        </div>)}
        {plan.notes.map(note => <p key={note} className="workspace-copy mt-4">{note}</p>)}
        <div className="mt-5 flex flex-wrap gap-5">{plan.sources.map(([label, url]) =>
          <a key={label} className="text-link" href={url} target="_blank" rel="noreferrer">{label} ↗</a>)}</div>
      </> : <Link className="text-link mt-5" href="/nexus/decision#reviewed-plan">See the XI, bench and match forecasts →</Link>}
    </div>
  </section>;
}
