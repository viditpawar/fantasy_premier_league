import type { Metadata } from "next";
import { getWorkspace } from "@/lib/workspace";
import { getExperimentLog, getLedgerAccuracy, getModelImportance, getMonitor } from "@/lib/nexus-queries";
import { SOURCE_LABELS, SOURCE_NOTES, matchBrier, points, scoreSources, stepTone, type LedgerSource } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";

function decisionTone(decision: string): "good" | "critical" | "muted" {
  const text = decision.toLowerCase();
  if (/^(kept|adopted|passed|preferred)/.test(text)) return "good";
  if (/^(rejected|failed)/.test(text)) return "critical";
  return "muted";
}

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Nexus accuracy" };

const TOP = 20;

export default async function AccuracyPage() {
  const { sb, season } = await getWorkspace();
  const [ledger, importance, monitor, experiments] = await Promise.all([getLedgerAccuracy(sb, season).catch(() => null), getModelImportance(sb, season).catch(() => null), getMonitor(sb, season).catch(() => null), getExperimentLog(sb).catch(() => [])]);
  const drivers = importance?.items.slice(0, 12) ?? [];
  const topDriver = drivers[0]?.mean_abs ?? 1;
  const scores = ledger ? scoreSources(ledger.predictions, TOP) : [];
  const weekly = ledger ? ledger.scoredWeeks.map((week) => ({ week, scores: scoreSources(ledger.predictions.filter((row) => row.gameweek === week), TOP) })) : [];
  const matches = ledger ? matchBrier(ledger.matches) : null;
  const nexus = scores.find((score) => score.source === "nexus");
  const learned = scores.find((score) => score.source === "learned");
  const label = (source: string) => SOURCE_LABELS[source as LedgerSource] ?? source;

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/accuracy"
      kicker="PREDICTION LEDGER"
      title={<>Every forecast, <em>scored in public.</em></>}
      description="Before each deadline the ledger stores the last forecast from every source. Once the gameweek is final, each is scored against the points players actually got. Nothing is refitted after the fact, so the scoreboard is a fair contest."
      stats={[
        { value: ledger?.scoredWeeks.length ?? 0, label: "gameweeks scored" },
        { value: nexus ? points(nexus.mae, 2) : "-", label: "Nexus average error (points)" },
        { value: nexus && learned ? `${nexus.topAverage - learned.topAverage >= 0 ? "+" : ""}${(nexus.topAverage - learned.topAverage).toFixed(2)}` : "-", label: `Nexus top ${TOP} vs current model` },
      ]}
    />

    {!scores.length ? <section className="card nx-empty mt-6"><strong>The first scores arrive after GW{ledger?.firstLedgerWeek ?? "?"}</strong>The ledger began recording at the GW{ledger?.firstLedgerWeek ?? "?"} deadline. Once that gameweek is final, this page compares Nexus, the current model and FPL&apos;s own expected points, player by player.</section> : <>
      <section className="nx-section">
        <div className="nx-section-head"><div><span className="section-label">SCOREBOARD</span><h2>All scored gameweeks</h2><p>Average error is the mean gap between forecast and actual points across every player. Top {TOP} is the average actual score of each source&apos;s {TOP} highest forecasts, which is closer to how a manager uses a forecast.</p></div></div>
        <div className="card overflow-x-auto">
          <table className="nx-table">
            <caption className="sr-only">Forecast accuracy by source</caption>
            <thead><tr><th>Source</th><th className="num">Gameweeks</th><th className="num">Average error</th><th className="num">Bias</th><th className="num">Top {TOP} scored</th></tr></thead>
            <tbody>{scores.map((score) => <tr key={score.source}>
              <td><span className="nx-player"><span><strong>{label(score.source)}</strong><small>{SOURCE_NOTES[score.source as LedgerSource] ?? ""}</small></span></span></td>
              <td className="num">{score.weeks}</td>
              <td className="num"><span className="nx-points">{points(score.mae, 2)}</span></td>
              <td className="num">{score.bias >= 0 ? "+" : ""}{points(score.bias, 2)}</td>
              <td className="num"><span className="nx-points">{points(score.topAverage, 2)}</span></td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="workspace-footnote mt-3">Lower average error is better; bias above zero means the source forecast too many points. A handful of gameweeks is noisy: differences of a few hundredths are not meaningful until many gameweeks are scored.</p>
      </section>

      <section className="nx-section">
        <div className="nx-section-head"><div><span className="section-label">GAMEWEEK BY GAMEWEEK</span><h2>Top {TOP} picks, actual points</h2></div></div>
        <div className="card overflow-x-auto">
          <table className="nx-table">
            <thead><tr><th>Gameweek</th>{scores.map((score) => <th className="num" key={score.source}>{label(score.source)}</th>)}</tr></thead>
            <tbody>{weekly.map(({ week, scores: weekScores }) => <tr key={week}><td>GW{week}</td>{scores.map((score) => <td className="num" key={score.source}>{points(weekScores.find((item) => item.source === score.source)?.topAverage, 2)}</td>)}</tr>)}</tbody>
          </table>
        </div>
      </section>
    </>}

    {drivers.length > 0 && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">WHAT DRIVES THE CURRENT MODEL</span><h2>Inputs that move its forecasts most</h2><p>Average size of each input&apos;s SHAP contribution across every player&apos;s GW{importance!.gameweek} forecast, in points ({importance!.model}, results through GW{importance!.trainedThrough}). This describes the model, not whether it is right. Open a player&apos;s page for his own breakdown.</p></div></div>
      <div className="card px-5 py-4"><ul className="nx-explain" role="list">{drivers.map((item) => <li key={item.feature}>
        <span className="nx-explain-label">{item.label}</span>
        <span className="nx-bar" aria-hidden="true"><span style={{ width: `${Math.round((item.mean_abs / topDriver) * 100)}%` }} /></span>
        <span className="nx-explain-value">{item.mean_abs.toFixed(2)}</span>
      </li>)}</ul></div>
      {drivers[0]?.feature === "minutes_last" && <p className="workspace-footnote mt-3">Minutes in the last match leads, so a missed match for any reason, including a served ban, pulls the next forecast down. The gameweek brief flags such cases when the challengers disagree.</p>}
    </section>}

    {monitor && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">SYSTEM HEALTH</span><h2>Monitoring checks</h2><p>Freshness, data quality and drift, checked daily by the training workflow; last run {formatWhen(monitor.checkedAt)}. Problems also appear as annotations on the workflow run and in the gameweek brief.</p></div>
        <span className="nx-chip" data-tone={stepTone(monitor.status)}>{monitor.status}</span></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Health checks</caption>
        <thead><tr><th>Check</th><th>Status</th><th className="num">Value</th><th>Detail</th></tr></thead>
        <tbody>{monitor.checks.map((check) => <tr key={check.check}>
          <td><span className="nx-player"><strong>{check.check}</strong></span></td>
          <td><span className="nx-chip" data-tone={stepTone(check.status)}>{check.status}</span></td>
          <td className="num">{check.value ?? "-"}</td>
          <td style={{ whiteSpace: "normal" }}>{check.detail ?? ""}</td>
        </tr>)}</tbody>
      </table></div>
    </section>}

    {experiments.length > 0 && <section className="nx-section" id="experiments">
      <div className="nx-section-head"><div><span className="section-label">EXPERIMENT LOG</span><h2>Everything tried, and what was decided</h2><p>Every test with a rule fixed before it ran, rejected ones included. The log only grows: a changed decision is a new entry.</p></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Experiments and decisions</caption>
        <thead><tr><th>Date</th><th>Experiment</th><th>Result</th><th>Decision</th></tr></thead>
        <tbody>{experiments.map((entry) => <tr key={entry.id}>
          <td>{new Date(`${entry.runOn}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}</td>
          <td style={{ whiteSpace: "normal", minWidth: "12rem" }}><strong>{entry.name}</strong>{entry.tunedOn && <small className="block text-xs text-fg-muted">Tuned on {entry.tunedOn}</small>}</td>
          <td style={{ whiteSpace: "normal", minWidth: "14rem" }}>{entry.result}</td>
          <td style={{ whiteSpace: "normal", minWidth: "9rem" }}><span className="nx-chip" data-tone={decisionTone(entry.decision)}>{entry.decision}</span></td>
        </tr>)}</tbody>
      </table></div>
    </section>}

    <section className="nx-section nx-kpis" aria-label="Match model and method">
      <div className="card nx-kpi"><span>Match model</span><strong>{matches ? points(matches.model, 3) : "-"}</strong><small>{matches ? `Brier score over ${matches.matches} matches (lower is better); a flat one-third guess scores ${points(matches.flat, 3)}.` : "Scored once a recorded gameweek is final."}</small></div>
      <div className="card nx-kpi"><span>Promotion rule</span><strong>Shadow</strong><small>Nexus replaces the current model only after it wins a deadline-by-deadline backtest and keeps winning here.</small></div>
      <div className="card nx-kpi"><span>Backtest (6 Dec)</span><strong>No switch</strong><small>Replayed 2025-26 and this season deadline by deadline. Rerun against the current model after its suspension fix: the Nexus ensemble scored 58 more replay points, but its top picks were 0.047 points lower and the rule needs them at least level, so the current model keeps advising while the live ledger decides.</small></div>
      <div className="card nx-kpi"><span>Free stack</span><strong>£0</strong><small>Supabase, GitHub Actions and Vercel free tiers; models trained with open-source Python.</small></div>
    </section>
  </main>;
}
