import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getMatchOdds, type MatchOdds } from "@/lib/nexus-queries";
import { oddsPercents, percent } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Nexus match odds" };

export default async function MatchOddsPage(props: PageProps<"/nexus/matches">) {
  const params = await props.searchParams;
  const { sb, season } = await getWorkspace();
  const data = await getMatchOdds(sb, season).catch(() => null);
  const weeks = data ? [...data.weeks.keys()].sort((a, b) => a - b) : [];
  const asked = Number(params.gw);
  const gameweek = weeks.includes(asked) ? asked : weeks[0];
  const matches = (gameweek != null && data?.weeks.get(gameweek)) || [];

  const sides = matches.flatMap((m) => [
    { club: m.home, opponent: m.away.short, home: true, cleanSheet: m.homeCleanSheet, goals: m.homeGoals },
    { club: m.away, opponent: m.home.short, home: false, cleanSheet: m.awayCleanSheet, goals: m.awayGoals },
  ]);
  const defences = [...sides].sort((a, b) => b.cleanSheet - a.cleanSheet).slice(0, 6);
  const attacks = [...sides].sort((a, b) => b.goals - a.goals).slice(0, 6);
  const tightest = [...matches].sort((a, b) => Math.abs(a.pHome - a.pAway) - Math.abs(b.pHome - b.pAway))[0];

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/matches"
      kicker={data ? `MATCH MODEL · ${data.model}` : "MATCH MODEL"}
      title={<>Who scores, who keeps <em>a clean sheet.</em></>}
      description={<>A Poisson model of each club&apos;s attack and defence, fitted on recent matches (three-quarters expected goals, one quarter actual goals). It gives every fixture&apos;s expected goals, result chances and clean-sheet chances.{data ? <> Forecast before the GW{data.deadlineGw} deadline, {formatWhen(data.generatedAt)}.</> : null}</>}
      stats={[
        { value: matches.length || "-", label: `fixtures in GW${gameweek ?? "?"}` },
        { value: defences[0] ? percent(defences[0].cleanSheet) : "-", label: defences[0] ? `best clean sheet: ${defences[0].club.short}` : "best clean sheet" },
        { value: attacks[0] ? attacks[0].goals.toFixed(2) : "-", label: attacks[0] ? `most expected goals: ${attacks[0].club.short}` : "most expected goals" },
      ]}
    />

    {!data || !matches.length ? <div className="card nx-empty mt-6"><strong>No match forecasts yet</strong>The training workflow records them before every deadline (<code>python -m fpl_nexus.models.match predict --save</code>).</div> : <>
      <div className="nx-section nx-section-head">
        <div><span className="section-label">FIXTURES</span><h2>Gameweek {gameweek}</h2></div>
        <nav className="nx-tabs" aria-label="Gameweek">{weeks.map((week) => <Link key={week} href={week === weeks[0] ? "/nexus/matches" : `/nexus/matches?gw=${week}`} aria-current={week === gameweek ? "page" : undefined}>GW{week}</Link>)}</nav>
      </div>
      <div className="nx-grid-2">
        <section className="card" aria-label={`Gameweek ${gameweek} match odds`}>
          <div className="panel-heading" style={{ paddingBottom: 14 }}>
            <div><h2>Result chances and expected goals</h2><p className="panel-subtitle">Bars show the chance of a home win, a draw and an away win.</p></div>
            <div className="nx-legend" aria-label="Legend"><span><i className="nx-swatch-home" />Home win</span><span><i className="nx-swatch-draw" />Draw</span><span><i className="nx-swatch-away" />Away win</span></div>
          </div>
          {matches.map((match) => <MatchRow key={match.fixtureId} match={match} />)}
        </section>
        <aside className="flex min-w-0 flex-col gap-5">
          <Ranking title="Clean-sheet chances" note="Defenders and keepers of these clubs" rows={defences.map((side) => ({ key: `${side.club.id}-${side.opponent}`, code: side.club.code, name: side.club.name, detail: `${side.home ? "v" : "at"} ${side.opponent}`, value: percent(side.cleanSheet), share: side.cleanSheet }))} />
          <Ranking title="Expected goals" note="Attackers of these clubs" rows={attacks.map((side) => ({ key: `${side.club.id}-${side.opponent}`, code: side.club.code, name: side.club.name, detail: `${side.home ? "v" : "at"} ${side.opponent}`, value: side.goals.toFixed(2), share: Math.min(side.goals / 3, 1) }))} />
          {tightest && <section className="card insight-card"><span className="section-label">TIGHTEST MATCH</span><h2>{tightest.home.short} v {tightest.away.short}</h2><p className="insight-copy">The model gives the home side {percent(tightest.pHome)} and the away side {percent(tightest.pAway)}, with a draw at {percent(tightest.pDraw)}. Fixtures this close are where stacking players from one match is riskiest.</p></section>}
        </aside>
      </div>
    </>}
  </main>;
}

function MatchRow({ match }: { match: MatchOdds }) {
  const [home, draw, away] = oddsPercents(match.pHome, match.pDraw, match.pAway);
  const kickoff = match.kickoff ? new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }).format(new Date(match.kickoff)) + " UTC" : "Date to be confirmed";
  return <div className="nx-match">
    <div className="nx-club"><PlayerKit code={match.home.code} className="h-9 w-9 shrink-0" /><span>{match.home.name}<small>Clean sheet {percent(match.homeCleanSheet)}</small></span></div>
    <div className="nx-score" title="Expected goals">{match.homeGoals.toFixed(1)} - {match.awayGoals.toFixed(1)}<small>{match.score ? `FULL TIME ${match.score.home}-${match.score.away}` : kickoff}</small></div>
    <div className="nx-club away"><span>{match.away.name}<small>Clean sheet {percent(match.awayCleanSheet)}</small></span><PlayerKit code={match.away.code} className="h-9 w-9 shrink-0" /></div>
    <div className="nx-odds" role="img" aria-label={`${match.home.name} win ${home}%, draw ${draw}%, ${match.away.name} win ${away}%`}>
      <span className="home" style={{ width: `${home}%` }} title={`${match.home.name} win: ${home}%`} />
      <span className="draw" style={{ width: `${draw}%` }} title={`Draw: ${draw}%`} />
      <span className="away" style={{ width: `${away}%` }} title={`${match.away.name} win: ${away}%`} />
    </div>
    <div className="nx-odds-legend"><span>{match.home.short} {home}%</span><span>Draw {draw}%</span><span>{match.away.short} {away}%</span></div>
  </div>;
}

function Ranking({ title, note, rows }: { title: string; note: string; rows: Array<{ key: string; code: number; name: string; detail: string; value: string; share: number }> }) {
  return <section className="card">
    <div className="panel-heading"><div><h2>{title}</h2><p className="panel-subtitle">{note}</p></div></div>
    <ol className="px-5 pb-4 pt-2">{rows.map((row) => <li key={row.key} className="flex items-center gap-3 border-b border-border py-3 last:border-0">
      <PlayerKit code={row.code} className="h-7 w-7 shrink-0" />
      <span className="min-w-0 flex-1"><strong className="block truncate text-[13px] font-semibold">{row.name}</strong><span className="mt-1 block text-[10px] text-fg-muted">{row.detail}</span><span className="nx-bar mt-2"><span style={{ width: `${Math.round(row.share * 100)}%` }} /></span></span>
      <span className="nx-points">{row.value}</span>
    </li>)}</ol>
  </section>;
}
