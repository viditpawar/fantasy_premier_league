import type { PlayerExplanation } from "@/lib/nexus-queries";

/** SHAP rows for a tree model: the largest contributions, the rest pooled, and any rounding. */
function shapRows(item: PlayerExplanation) {
  return [
    ...item.parts.map((part) => ({ key: part.feature, label: part.label, detail: part.value == null ? "missing" : String(part.value), points: part.points })),
    ...(item.rest != null && Math.abs(item.rest) >= 0.005 ? [{ key: "rest", label: "Everything else", detail: "", points: item.rest }] : []),
    ...(item.residual != null && Math.abs(item.residual) >= 0.005 ? [{ key: "residual", label: "Rounding in the explanation", detail: "", points: item.residual }] : []),
  ];
}

/** Explanations of one forecast: the champion's SHAP contributions, Nexus's scoring parts and the ensemble's SHAP. */
export function ForecastExplanation({ items }: { items: PlayerExplanation[] }) {
  const latest = Math.max(...items.map((item) => item.gameweek));
  const current = items.filter((item) => item.gameweek === latest);
  const learned = current.find((item) => item.source === "learned");
  const nexus = current.find((item) => item.source === "nexus");
  const ensemble = current.find((item) => item.source === "ensemble");
  if (!learned && !nexus && !ensemble) return null;
  const gameweek = latest;
  return <section className="mb-6" aria-labelledby="why-forecast">
    <div className="mb-3"><h2 id="why-forecast" className="text-[15px] font-bold">Why this forecast, GW{gameweek}</h2>
      <p className="text-[11px] text-fg-muted">What moves each model&apos;s number for this player. Explanations describe the models; they do not show the models are right.</p></div>
    <div className={`grid gap-4 md:grid-cols-2 ${ensemble ? "xl:grid-cols-3" : ""}`}>
      {learned && <ExplanationCard
        title="Current model"
        note={`${learned.model ?? "learned"}: average forecast ${learned.base?.toFixed(2) ?? "-"}, plus each input's SHAP contribution`}
        total={learned.prediction}
        rows={shapRows(learned)}
      />}
      {nexus && <ExplanationCard
        title="Nexus"
        note="nexus-components-v1: expected points from each way to score, before FPL's playing chance"
        total={nexus.prediction}
        rows={nexus.parts.map((part) => ({ key: part.feature, label: part.label, detail: "", points: part.points }))}
      />}
      {ensemble && <ExplanationCard
        title="Ensemble (shadow)"
        note={`${ensemble.model ?? "nexus-ensemble-v1"}: average forecast ${ensemble.base?.toFixed(2) ?? "-"}, plus each input's SHAP contribution (the current model's inputs and Nexus's parts)`}
        total={ensemble.prediction}
        rows={shapRows(ensemble)}
      />}
    </div>
  </section>;
}

function ExplanationCard({ title, note, total, rows }: { title: string; note: string; total: number; rows: Array<{ key: string; label: string; detail: string; points: number }> }) {
  const scale = Math.max(1, ...rows.map((row) => Math.abs(row.points)));
  return <div className="card px-4 py-4">
    <div className="flex items-baseline justify-between gap-3"><h3 className="text-[13px] font-bold">{title}</h3><span className="nx-points">{total.toFixed(2)}</span></div>
    <p className="mb-3 mt-1 text-[10.5px] leading-relaxed text-fg-muted">{note}</p>
    <ul className="nx-explain" role="list">{rows.map((row) => <li key={row.key}>
      <span className="nx-explain-label">{row.label}{row.detail ? <small>{row.detail}</small> : null}</span>
      <span className="nx-explain-bar" aria-hidden="true"><span data-sign={row.points >= 0 ? "up" : "down"} style={{ width: `${Math.min(50, (Math.abs(row.points) / scale) * 50)}%` }} /></span>
      <span className="nx-explain-value">{row.points >= 0 ? "+" : ""}{row.points.toFixed(2)}</span>
    </li>)}</ul>
  </div>;
}
