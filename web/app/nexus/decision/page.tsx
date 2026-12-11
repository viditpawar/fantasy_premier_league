import type { Metadata } from "next";
import { getWorkspace } from "@/lib/workspace";
import { getDecisionScores, getLatestBrief, type BriefPlayer, type BriefStep } from "@/lib/nexus-queries";
import { STEP_LABELS, SOURCE_LABELS, emphasisParts, points, stepTone, type LedgerSource } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { money } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Gameweek decision" };

const ORDER = ["freshness", "champion", "challengers", "decisions", "market", "news", "minutes", "verify"];
const WHAT_IF_ORDER = ["misses_week", "out_long", "rotation"] as const;
const WHAT_IF_LABELS: Record<(typeof WHAT_IF_ORDER)[number], string> = { misses_week: "Misses the week", out_long: "Out long-term", rotation: "Rotation risk" };
interface WhatIfRow { player: string; scenario: string; loss?: number; changes?: string[] }
interface StrategyWeek { gameweek: number; chosen: number; roll: number; difference: number; captain: string | null }
const STATUS_TEXT: Record<string, string> = { ready: "Ready", check: "Check first", blocked: "Blocked" };

function MoveGain({ value }: { value: { horizon_gain: number; clears_bar: boolean; unsupported: string[] } | null }) {
  if (!value) return <>-</>;
  return <><span className="nx-points">{value.horizon_gain > 0 ? "+" : ""}{points(value.horizon_gain, 2)}</span>
    {!value.clears_bar && <small className="block text-xs text-fg-muted">below the bar</small>}
    {value.unsupported.length > 0 && <small className="block text-xs text-fg-muted">would not buy {value.unsupported.join(", ")}</small>}</>;
}

function Opinion({ text }: { text: string }) {
  return <pre>{emphasisParts(text).map((part, index) => part.bold ? <strong key={index}>{part.text}</strong> : part.text)}</pre>;
}

interface ChampionStep extends BriefStep {
  action?: string;
  moves?: Array<{ player_out: string; player_in: string }>;
  horizon?: number;
  horizon_gain?: number;
  next_gameweek_gain?: number;
  bank_after?: number | null;
  free_transfers?: number | null;
  free_transfers_after?: number | null;
  formation?: string;
  starters?: BriefPlayer[];
  bench?: BriefPlayer[];
  captain?: BriefPlayer | null;
  vice_captain?: BriefPlayer | null;
  chips?: Record<string, string>;
  roll?: { transfers: number; captain: number | null };
  alternatives?: Array<{ kind: string; transfers: number; horizon_gain: number; moves: Array<{ player_out: string; player_in: string }> }>;
  model?: string;
}

interface MoveValue { horizon_gain: number; next_gameweek_gain: number; clears_bar: boolean; unsupported: string[] }
interface DecisionRow {
  source: string;
  action?: string;
  moves?: Array<{ player_out: string; player_in: string }>;
  captain?: string | null;
  its_pick?: { champion: MoveValue | null; challenger: MoveValue | null };
  champion_pick?: { champion: MoveValue | null; challenger: MoveValue | null };
  error?: string;
}

interface ChallengerRow { player: string; champion: number | null; gap: number | null; [source: string]: string | number | null }

export default async function DecisionPage() {
  const { sb, season } = await getWorkspace();
  const [data, record] = await Promise.all([getLatestBrief(sb, season).catch(() => null), getDecisionScores(sb, season).catch(() => [])]);

  if (!data) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/decision" kicker="GAMEWEEK BRIEF" title={<>No brief <em>saved yet.</em></>} description="The brief gathers the current model's recommendation and every check around it before a deadline." stats={[]} />
      <div className="card nx-empty mt-6"><strong>Run the decision pipeline</strong><code>python -m fpl_nexus.pipeline run deadline --state current-state.json</code></div>
    </main>;
  }

  const { brief, history, stale, ageHours } = data;
  const champ = (brief.steps.champion ?? { status: "error", summary: "No decision" }) as ChampionStep;
  const flagged = ORDER.filter((name) => ["warn", "fail", "error"].includes(brief.steps[name]?.status ?? ""));
  const challengers = (brief.steps.challengers?.players as ChallengerRow[] | undefined) ?? [];
  const whatIfs = ((brief.steps.sensitivity?.scenarios as WhatIfRow[] | undefined) ?? []).filter((row) => typeof row.loss === "number");
  const whatIfPlayers = [...new Set(whatIfs.map((row) => row.player))]
    .sort((a, b) => Math.max(...whatIfs.filter((r) => r.player === b).map((r) => r.loss ?? 0)) - Math.max(...whatIfs.filter((r) => r.player === a).map((r) => r.loss ?? 0)));
  const sources = ((brief.steps.challengers?.sources as string[] | undefined) ?? []);
  const decisionRows = ((brief.steps.decisions?.decisions as DecisionRow[] | undefined) ?? []).filter((row) => !row.error);
  const ownValue = decisionRows[0]?.champion_pick?.champion ?? null;
  const deadline = new Date(brief.deadline);
  const actionable = brief.status === "ready" && brief.readiness === "READY";
  const review = brief.status === "check" && brief.readiness === "CHECK FIRST";
  const lines = ["GKP", "DEF", "MID", "FWD"].map((position) => (champ.starters ?? []).filter((p) => p.position === position));
  const strategy = (brief.steps.strategy?.weeks as StrategyWeek[] | undefined) ?? [];

  if (!actionable && !review) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/decision" kicker={`GW${brief.gameweek}`}
        title={<>No actionable recommendation</>}
        description={<>Last assessment {formatWhen(brief.generated_at)}. Deadline {formatWhen(brief.deadline)}.</>}
        stats={[]} />
      {!!brief.to_check?.length && <section className="card workspace-panel mt-6">
        <ul>{brief.to_check.map((flag) => <li key={flag}>{flag}</li>)}</ul>
      </section>}
    </main>;
  }

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/decision"
      kicker={`GAMEWEEK BRIEF · GW${brief.gameweek}`}
      title={<>GW{brief.gameweek} <em>decision</em></>}
      description={<>Generated {formatWhen(brief.generated_at)}. Deadline {formatWhen(brief.deadline)}.</>}
      stats={[
        { value: <span className="nx-chip" data-tone={stepTone(actionable || review ? brief.status : "blocked")} style={{ fontSize: 13 }}>{actionable || review ? STATUS_TEXT[brief.status] : "Unverified"}</span>, label: "pipeline readiness" },
        { value: champ.moves?.length ?? 0, label: "transfers" },
        { value: flagged.length, label: "checks to look at" },
      ]}
    />

    {stale && <section className="card workspace-panel mt-6" role="status"><strong>This advice is {ageHours} hours old.</strong> News, prices and odds may have changed since. Run the deadline pipeline again before acting.</section>}

    <section className="nx-section nx-grid-2">
      <div className="card nx-call" aria-label="Recommendation">
        <div>
          <span className="section-label">{actionable ? "Verified recommendation" : review ? "Conditional recommendation" : "Saved assessment"}</span>
          <h2>{actionable || review ? brief.headline : "No actionable recommendation"}</h2>
        </div>
        {!!champ.moves?.length && <div className="nx-moves">{champ.moves.map((m) => <span className="nx-move" key={`${m.player_out}-${m.player_in}`}><span className="out">{m.player_out}</span><span aria-hidden="true">→</span><span className="in">{m.player_in}</span></span>)}</div>}
        <div className="nx-facts">
          <div className="nx-fact"><span>Gain, {champ.horizon ?? 4} GWs</span><strong>{champ.action === "roll" ? "Roll" : `+${points(champ.horizon_gain, 2)}`}</strong></div>
          <div className="nx-fact"><span>Free transfers left</span><strong>{champ.free_transfers_after ?? "?"}{brief.free_transfers_confirmed === false ? " *" : ""}</strong></div>
          <div className="nx-fact"><span>Bank after</span><strong>{champ.bank_after != null ? money(champ.bank_after) : "?"}</strong></div>
          <div className="nx-fact"><span>Captain</span><strong>{champ.captain?.player ?? "-"}</strong></div>
        </div>
        {brief.free_transfers_confirmed === false && <p className="workspace-footnote">* The free-transfer count was not confirmed in the FPL app when this brief was made. Check it before acting.</p>}
        {champ.chips && Object.keys(champ.chips).length > 0 && <p className="workspace-footnote"><strong>Chip:</strong> {Object.entries(champ.chips).map(([name, reason]) => `${name.replace("_", " ")}: ${reason}`).join(" ")}</p>}
        {champ.roll && <p className="workspace-footnote">Roll alternative keeps the current squad and saves any unused free transfers within the FPL limit.</p>}
        {review && brief.to_check?.length ? <ul className="workspace-footnote">{brief.to_check.map((flag) => <li key={flag}>{flag}</li>)}</ul> : null}
      </div>
      <div className="card nx-call" aria-label="Starting XI">
        <div><span className="section-label">STARTING XI · {champ.formation}</span></div>
        <div className="nx-xi">
          {lines.map((line, index) => <div className="nx-xi-row" key={index}>{line.map((p) => <XiPlayer key={p.player_id} player={p} role={p.player_id === champ.captain?.player_id ? "captain" : p.player_id === champ.vice_captain?.player_id ? "vice" : undefined} />)}</div>)}
          <div className="nx-xi-row nx-xi-bench" aria-label="Bench, in order">{(champ.bench ?? []).map((p, index) => <XiPlayer key={p.player_id} player={p} prefix={`${index + 1}. `} />)}</div>
        </div>
        <p className="workspace-footnote">Numbers are the current model&apos;s predicted points for GW{brief.gameweek}. (C) captain, (V) vice-captain; the faded row is the bench in substitution order.</p>
      </div>
    </section>

    {strategy.length > 0 && <section className="nx-section">
      <div className="nx-section-head"><div><h2>Squad outlook</h2><p>Published points estimates with the current fixture schedule and no further moves.</p></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Projected points by gameweek for the recommended decision and the roll alternative</caption>
        <thead><tr><th>Gameweek</th><th>Recommended squad</th><th className="num">Expected points</th><th className="num">Roll</th><th className="num">Difference</th></tr></thead>
        <tbody>{strategy.map((week) => <tr key={week.gameweek}><td>GW{week.gameweek}</td><td>{week.captain ? `Captain ${week.captain}` : "Captain unavailable"}</td><td className="num">{points(week.chosen)}</td><td className="num">{points(week.roll)}</td><td className="num">{week.difference > 0 ? "+" : ""}{points(week.difference)}</td></tr>)}</tbody>
      </table></div>
      <p className="workspace-footnote">Price changes and later decisions are outside this comparison. The private price model is still being evaluated.</p>
    </section>}

    <section className="nx-section">
      <div className="nx-section-head"><h2>Decision checks</h2></div>
      <div className="nx-steps">{ORDER.filter((name) => brief.steps[name]).map((name) => <StepCard key={name} name={name} step={brief.steps[name]} />)}</div>
    </section>

    {challengers.length > 0 && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">MODEL DISAGREEMENT</span><h2>Same players, four forecasts</h2><p>GW{brief.gameweek} predicted points from the current model and each challenger. Gaps of 1.5 points or more are flagged.</p></div></div>
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Forecasts for the recommended squad by source</caption>
          <thead><tr><th>Player</th><th className="num">Current model</th>{sources.map((source) => <th className="num" key={source}>{SOURCE_LABELS[source as LedgerSource] ?? source}</th>)}<th className="num">Gap</th></tr></thead>
          <tbody>{challengers.map((row) => <tr key={row.player}>
            <td><span className="nx-player"><strong>{row.player}</strong></span></td>
            <td className="num"><span className="nx-points">{points(row.champion)}</span></td>
            {sources.map((source) => <td className="num" key={source}>{points(row[source] as number | null)}</td>)}
            <td className="num">{row.gap == null ? "-" : <span className={Math.abs(row.gap) >= 1.5 ? (row.gap > 0 ? "nx-delta-up" : "nx-delta-down") : ""}>{row.gap > 0 ? "+" : ""}{row.gap.toFixed(1)}</span>}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="workspace-footnote mt-3">Gap is the current model minus the challengers&apos; average. A large gap is a reason to look closer, not a verdict: the current model passed the backtest and the challengers have not yet.</p>
    </section>}

    {decisionRows.length > 0 && <section className="nx-section" id="decisions">
      <div className="nx-section-head"><div><span className="section-label">DECISION BY MODEL</span><h2>Same rules, different forecasts</h2><p>Each challenger&apos;s forecasts run through the current model&apos;s own decision rules (same squad, bank, free transfers, evidence check and bar), so only the forecasts differ. Both calls are then valued under both sets of forecasts: predicted points over {champ.horizon ?? 4} gameweeks against keeping the squad, best XI plus captain.</p></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">The call each model&apos;s forecasts would make, and each call valued under both forecasts</caption>
        <thead><tr><th>Forecasts</th><th>Its call</th><th>Captain</th><th className="num">Its call, by its forecasts</th><th className="num">Its call, by the current model</th><th className="num">Current call, by its forecasts</th></tr></thead>
        <tbody>
          <tr><td><strong>{SOURCE_LABELS.learned}</strong></td><td>{champ.moves?.length ? champ.moves.map((m) => `${m.player_out} → ${m.player_in}`).join("; ") : "Roll"}</td><td>{champ.captain?.player ?? "-"}</td><td className="num"><MoveGain value={ownValue} /></td><td className="num"><MoveGain value={ownValue} /></td><td className="num"><MoveGain value={ownValue} /></td></tr>
          {decisionRows.map((row) => <tr key={row.source}>
            <td><strong>{SOURCE_LABELS[row.source as LedgerSource] ?? row.source}</strong></td>
            <td>{row.moves?.length ? row.moves.map((m) => `${m.player_out} → ${m.player_in}`).join("; ") : "Roll"}</td>
            <td>{row.captain ?? "-"}</td>
            <td className="num"><MoveGain value={row.its_pick?.challenger ?? null} /></td>
            <td className="num"><MoveGain value={row.its_pick?.champion ?? null} /></td>
            <td className="num"><MoveGain value={row.champion_pick?.challenger ?? null} /></td>
          </tr>)}
        </tbody>
      </table></div>
      <p className="workspace-footnote mt-3">{String(brief.steps.decisions?.summary ?? "")} The challengers spread their forecasts more widely, so compare a model&apos;s numbers with its own, not across models. A call every model values above zero is the robust one. &quot;Below the bar&quot; means it would not pass the advisor&apos;s 1.5 points a transfer. The challengers are in shadow: only the current model decides.</p>
    </section>}

    {(champ.alternatives?.length ?? 0) > 0 && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">ALTERNATIVES</span><h2>Other options that passed the bar</h2></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <thead><tr><th>Moves</th><th className="num">Transfers</th><th className="num">Gain, {champ.horizon ?? 4} GWs</th></tr></thead>
        <tbody>{champ.alternatives!.map((alt, index) => <tr key={index}><td>{alt.moves.map((m) => `${m.player_out} → ${m.player_in}`).join("; ")}</td><td className="num">{alt.transfers}</td><td className="num">+{points(alt.horizon_gain, 2)}</td></tr>)}</tbody>
      </table></div>
    </section>}

    {whatIfs.length > 0 && <section className="nx-section" id="what-if">
      <div className="nx-section-head"><div><span className="section-label">SENSITIVITY</span><h2>What if a starter drops out?</h2><p>Each starter put through three what-ifs, each re-running the full decision: misses GW{brief.gameweek} only, out long-term, or rotation risk (60% of normal output). The number is the predicted GW{brief.gameweek} points lost after the best response; the line under it is that response.</p></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Predicted points lost and the best response when each starter drops out</caption>
        <thead><tr><th>Starter</th>{WHAT_IF_ORDER.map((key) => <th key={key}>{WHAT_IF_LABELS[key]}</th>)}</tr></thead>
        <tbody>{whatIfPlayers.map((name) => <tr key={name}>
          <td><strong>{name}</strong></td>
          {WHAT_IF_ORDER.map((key) => {
            const row = whatIfs.find((r) => r.player === name && r.scenario === key);
            return <td key={key} style={{ minWidth: "10.5rem", whiteSpace: "normal", verticalAlign: "top" }}>{row && row.loss != null ? <><span className="nx-points">{row.loss > 0 ? "−" : row.loss < 0 ? "+" : ""}{points(Math.abs(row.loss), 1)}</span><small className="block text-xs text-fg-muted">{row.changes?.length ? row.changes.join("; ") : "no change"}</small></> : "-"}</td>;
          })}
        </tr>)}</tbody>
      </table></div>
      <p className="workspace-footnote mt-3">{String(brief.steps.sensitivity?.summary ?? "")} The responses follow the current model&apos;s own rules; a bench player stepping in often makes a transfer not worth it.</p>
    </section>}

    {brief.critique && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">SECOND OPINION · {brief.critique.model}</span><h2>A model&apos;s critique</h2><p>Opinion only. It read the brief and nothing else, and it cannot change the recommendation.</p></div></div>
      <div className="card nx-quote"><Opinion text={brief.critique.text} /></div>
    </section>}

    {brief.debate?.against && <section className="nx-section" id="debate">
      <div className="nx-section-head"><div><span className="section-label">DEBATE · {brief.debate.against.model}</span><h2>The case against, and the answer</h2><p>Two rounds on the brief&apos;s data alone: one argues against the recommendation, the other answers point by point and concedes what the data supports. Opinion only: neither side can change the recommendation.</p></div></div>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="card nx-quote"><span className="section-label">AGAINST</span><Opinion text={brief.debate.against.text} /></div>
        {brief.debate.for && <div className="card nx-quote"><span className="section-label">ANSWER</span><Opinion text={brief.debate.for.text} /></div>}
      </div>
    </section>}

    {history.length > 1 && <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">HISTORY</span><h2>Earlier briefs for GW{brief.gameweek}</h2></div></div>
      <div className="card overflow-x-auto"><table className="nx-table">
        <thead><tr><th>Generated</th><th>Status</th><th>Headline</th></tr></thead>
        <tbody>{history.map((row) => <tr key={row.generatedAt}><td>{formatWhen(row.generatedAt)}</td><td><span className="nx-chip" data-tone={stepTone(row.status)}>{STATUS_TEXT[row.status] ?? row.status}</span></td><td style={{ whiteSpace: "normal" }}>{row.headline}</td></tr>)}</tbody>
      </table></div>
    </section>}

    <section className="nx-section">
      <div className="nx-section-head"><div><span className="section-label">DECISION LEDGER</span><h2>How past briefs turned out</h2><p>Each gameweek&apos;s last valid brief before the deadline (blocked briefs are skipped), scored once the gameweek is final. Recommended: the XI&apos;s points with automatic substitutions, the armband and any Bench Boost or Triple Captain, net of transfer costs. Best possible and the regrets are hindsight; &quot;vs options&quot; compares only the choices the brief had before the deadline. Your score is net of hits.</p></div></div>
      {!record.length ? <div className="card nx-empty"><strong>The first score arrives after GW{brief.gameweek}</strong>Briefs are scored automatically by the daily monitoring run once their gameweek is final.</div> :
      <div className="card overflow-x-auto"><table className="nx-table">
        <caption className="sr-only">Decision ledger</caption>
        <thead><tr><th>Gameweek</th><th>Moves</th><th>Captain</th><th className="num">Recommended (net)</th><th className="num">Best possible</th><th className="num">Lineup regret</th><th className="num">vs options</th><th className="num">Your score (net)</th></tr></thead>
        <tbody>{record.map((row) => row.status !== "scored" ? <tr key={row.gameweek}>
          <td>GW{row.gameweek}</td>
          <td colSpan={6} style={{ whiteSpace: "normal" }}><span className="nx-chip" data-tone="warn">Not scored</span> {row.details.reason ?? "No valid brief before the deadline."}</td>
          <td className="num">{row.actualNet ?? row.actualPoints ?? "-"}</td>
        </tr> : <tr key={row.gameweek}>
          <td>GW{row.gameweek}</td>
          <td style={{ whiteSpace: "normal" }}>{row.details.moves?.length ? row.details.moves.map((m) => `${m.player_out} → ${m.player_in}`).join("; ") : "Roll"}</td>
          <td>{row.details.captain ?? "-"} ({row.details.captain_points ?? 0}){row.details.best_captain && row.details.best_captain !== row.details.captain ? <small className="block text-fg-muted">best: {row.details.best_captain} ({row.details.best_captain_points})</small> : null}</td>
          <td className="num"><span className="nx-points">{row.recommendedNet ?? row.recommendedPoints}</span>{row.recommendedHitCost ? <small className="block text-fg-muted">{row.recommendedPoints} − {row.recommendedHitCost} hit</small> : null}</td>
          <td className="num">{row.hindsightPoints ?? "-"}</td>
          <td className="num">{row.regret ?? "-"}</td>
          <td className="num">{row.transferRegret == null ? "-" : row.transferRegret}</td>
          <td className="num">{row.actualNet ?? row.actualPoints ?? "-"}</td>
        </tr>)}</tbody>
      </table></div>}
    </section>

    <p className="workspace-footnote mt-6">Advice only: nothing here changes your FPL team. {deadline > new Date() ? "Make any transfer in the FPL app before the deadline." : "This deadline has passed."}</p>
  </main>;
}

function XiPlayer({ player, role, prefix = "" }: { player: BriefPlayer; role?: "captain" | "vice"; prefix?: string }) {
  return <div className="nx-xi-player" data-role={role}>
    {prefix}{player.player}{role === "captain" ? " (C)" : role === "vice" ? " (V)" : ""}
    <small>{player.team} · {points(player.predicted)}{player.chance != null && player.chance < 100 ? ` · ${player.chance}%` : ""}</small>
  </div>;
}

function StepCard({ name, step }: { name: string; step: BriefStep }) {
  const failures = step.failures ?? [];
  const checks = ((step.checks as Array<{ check: string; status: string; detail?: string | null; age_hours?: number | null }> | undefined) ?? [])
    .filter((check) => check.status !== "ok")
    .map((check) => `${check.check}: ${check.detail ?? (check.age_hours != null ? `${check.age_hours} hours old` : check.status)}`);
  const notes = [...(step.flags ?? []), ...(step.warnings ?? []), ...checks];
  return <article className="card nx-step">
    <header><h3>{STEP_LABELS[name] ?? name}</h3><span className="nx-chip" data-tone={stepTone(step.status)}>{step.status}</span></header>
    <p>{step.summary}</p>
    {failures.length > 0 && <ul className="nx-flags" data-tone="critical">{failures.map((text) => <li key={text}>{text}</li>)}</ul>}
    {notes.length > 0 && <ul className="nx-flags">{notes.slice(0, 8).map((text) => <li key={text}>{text}</li>)}</ul>}
  </article>;
}
