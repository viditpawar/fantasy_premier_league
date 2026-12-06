import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getLatestGameweek, getSquadCodes } from "@/lib/queries";
import { getClubRotation, getStartChances, type StartChance } from "@/lib/nexus-queries";
import { POSITIONS, coachNote, percent, startBand } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Minutes and rotation" };

const VIEWS = {
  risk: { label: "Rotation risks", note: "Regular players whose place is in doubt: start chance 30-70% with real minutes this season." },
  nailed: { label: "Most nailed", note: "Highest chance to start." },
  mine: { label: "My squad", note: "Your 15, by start chance." },
  all: { label: "Everyone", note: "Every player with a forecast, by start chance." },
} as const;
type View = keyof typeof VIEWS;
const SHOWN = 60;

function href(params: Record<string, string | undefined>) {
  const search = new URLSearchParams(Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]));
  const text = search.toString();
  return text ? `/nexus/minutes?${text}` : "/nexus/minutes";
}

export default async function MinutesPage(props: PageProps<"/nexus/minutes">) {
  const params = await props.searchParams;
  const view: View = typeof params.view === "string" && params.view in VIEWS ? params.view as View : "risk";
  const position = typeof params.pos === "string" && (POSITIONS as readonly string[]).includes(params.pos) ? params.pos : undefined;

  const { sb, season, teamId } = await getWorkspace();
  const gameweek = await getLatestGameweek(sb, teamId, season).catch(() => null);
  const squadCodes = gameweek ? await getSquadCodes(sb, teamId, season, gameweek).catch(() => new Set<number>()) : new Set<number>();
  const [data, rotation] = await Promise.all([
    getStartChances(sb, season, squadCodes).catch(() => null),
    getClubRotation(sb, season).catch(() => []),
  ]);

  if (!data || !data.rows.length) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/minutes" kicker="START MODEL" title={<>Start chances are <em>on their way.</em></>} description="The start model publishes before every deadline from the daily training workflow." stats={[]} />
      <div className="card nx-empty mt-6"><strong>No start chances yet</strong><code>python -m fpl_nexus.models.starts publish</code></div>
    </main>;
  }

  const regular = (row: StartChance) => row.player.minutes >= 270;
  const pool = data.rows.filter((row) => !position || row.player.position === position);
  const selected = view === "risk" ? pool.filter((row) => regular(row) && row.pStart >= 0.3 && row.pStart <= 0.7).sort((a, b) => b.player.totalPoints - a.player.totalPoints)
    : view === "mine" ? pool.filter((row) => row.player.inSquad).sort((a, b) => b.pStart - a.pStart)
    : view === "nailed" ? pool.filter(regular).sort((a, b) => b.pStart - a.pStart || b.player.minutes - a.player.minutes)
    : [...pool].sort((a, b) => b.pStart - a.pStart);
  const rows = selected.slice(0, SHOWN);
  const mine = data.rows.filter((row) => row.player.inSquad);
  const risky = data.rows.filter((row) => regular(row) && row.pStart >= 0.3 && row.pStart <= 0.7).length;
  const flagged = data.rows.filter((row) => row.player.chanceOfPlaying != null && row.player.chanceOfPlaying < 100 && row.pStart >= 0.3).length;

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/minutes"
      kicker={`START MODEL · GW${data.gameweek}`}
      title={<>Who starts, who sits, <em>who rotates.</em></>}
      description={<>For every player, the chance to start, to come off the bench and to miss out, and the minutes to expect, from the start model ({data.model}). It reads recent starts, minutes and substitutions. It does not read team news: FPL&apos;s own playing chance is shown beside it. Calibrated within 1 percentage point on held-out seasons. Published {formatWhen(data.generatedAt)}.</>}
      stats={[
        { value: data.rows.length, label: "players forecast" },
        { value: risky, label: "regulars at 30-70%" },
        { value: mine.length ? percent(mine.filter((row) => row.pStart >= 0.6).length / mine.length) : "-", label: "your squad likely to start" },
      ]}
    />

    <section className="nx-section">
      <div className="nx-section-head">
        <div><span className="section-label">{VIEWS[view].label.toUpperCase()}</span><h2>{VIEWS[view].label}</h2><p>{VIEWS[view].note}</p></div>
        <div className="nx-legend" aria-label="Legend"><span><i className="nx-swatch-home" />Starts</span><span><i className="nx-swatch-sub" />From the bench</span><span><i className="nx-swatch-none" />No appearance</span></div>
      </div>
      <div className="nx-filters mb-4">
        {(Object.keys(VIEWS) as View[]).map((key) => <Link key={key} href={href({ view: key === "risk" ? undefined : key, pos: position })} aria-current={key === view ? "page" : undefined}>{VIEWS[key].label}</Link>)}
        <span aria-hidden="true" style={{ width: 8 }} />
        {[undefined, ...POSITIONS].map((pos) => <Link key={pos ?? "all"} href={href({ view: view === "risk" ? undefined : view, pos })} aria-current={pos === position ? "page" : undefined}>{pos ?? "All positions"}</Link>)}
      </div>
      {!rows.length ? <div className="card nx-empty"><strong>Nobody here</strong>No player matches this view.</div> :
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Start, bench and no-appearance chances for GW{data.gameweek}</caption>
          <thead><tr><th>Player</th><th>Outlook</th><th className="num">Start</th><th className="num nx-hide-sm">Bench</th><th className="num nx-hide-sm">Miss</th><th>Split</th><th className="num">Minutes</th><th className="num nx-hide-sm">FPL chance</th></tr></thead>
          <tbody>{rows.map((row) => {
            const band = startBand(row.pStart);
            return <tr key={row.player.playerCode}>
              <td><span className="nx-player"><PlayerKit code={row.player.teamCode} className="h-7 w-7 shrink-0" /><span><strong>{row.player.player}{row.player.inSquad ? " ★" : ""}</strong><small>{row.player.team} · {row.player.position} · {row.player.minutes} mins this season</small></span></span></td>
              <td><span className="nx-chip" data-tone={band.tone}>{band.label}</span></td>
              <td className="num"><span className="nx-points">{percent(row.pStart)}</span></td>
              <td className="num nx-hide-sm">{percent(row.pSub)}</td>
              <td className="num nx-hide-sm">{percent(row.pNone)}</td>
              <td><span className="nx-stack" role="img" aria-label={`Start ${percent(row.pStart)}, bench ${percent(row.pSub)}, no appearance ${percent(row.pNone)}`}>
                <span className="start" style={{ width: `${row.pStart * 100}%` }} /><span className="sub" style={{ width: `${row.pSub * 100}%` }} /><span className="none" style={{ width: `${row.pNone * 100}%` }} />
              </span></td>
              <td className="num">{Math.round(row.expectedMinutes)}</td>
              <td className="num nx-hide-sm">{row.player.chanceOfPlaying == null ? "-" : `${row.player.chanceOfPlaying}%`}</td>
            </tr>;
          })}</tbody>
        </table>
      </div>}
      <p className="workspace-footnote mt-3">★ in your squad. Minutes are expected minutes across all three outcomes. {flagged} player{flagged === 1 ? "" : "s"} with a start chance of 30% or more carr{flagged === 1 ? "ies" : "y"} an FPL fitness flag: check the news before relying on the start chance.</p>
    </section>

    {rotation.length > 0 && <section className="nx-section" id="clubs">
      <div className="nx-section-head">
        <div><span className="section-label">CLUB ROTATION</span><h2>How each coach rotates</h2><p>Changes to the starting XI from the club&apos;s previous league match, and substitution habits, from every finished league match this season. Descriptive only: the start model does not read this table.</p></div>
      </div>
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Starting XI changes and substitutions per club this season</caption>
          <thead><tr><th>Club</th><th className="num">Matches</th><th className="num">XI changes</th><th className="num">Last 5</th><th className="num nx-hide-sm">Players started</th><th className="num nx-hide-sm">Off before 70&apos;</th><th className="num nx-hide-sm">Subs used</th></tr></thead>
          <tbody>{rotation.map((club) => <tr key={club.team}>
            <td><span className="nx-player"><PlayerKit code={club.teamCode} className="h-7 w-7 shrink-0" /><span><strong>{club.team}</strong>{club.coach && <small>{club.coach}{club.regime ? ` · new, ${coachNote(club.regime, formatWhen(club.regime.by))}` : ""}</small>}</span></span></td>
            <td className="num">{club.matches}</td>
            <td className="num"><span className="nx-points">{club.changesPerMatch?.toFixed(1) ?? "-"}</span></td>
            <td className="num">{club.changesRecent?.toFixed(1) ?? "-"}</td>
            <td className="num nx-hide-sm">{club.playersStarted ?? "-"}</td>
            <td className="num nx-hide-sm">{club.earlyOffShare == null ? "-" : percent(club.earlyOffShare)}</td>
            <td className="num nx-hide-sm">{club.subsPerMatch?.toFixed(1) ?? "-"}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="workspace-footnote mt-3">XI changes: starters who did not start the club&apos;s previous league match, averaged over the season and over the last 5. Cup matches are not in FPL&apos;s data, so a cup game in between does not count. Off before 70&apos;: the share of starters substituted before 70 minutes. Coaches as football-data.org names them, recorded from 6 Dec 2026; a change before then is not recorded, so a club&apos;s season figures can mix coaches. A coach marked new arrived between two records; his own figures count only matches after he was first recorded. Updated {formatWhen(rotation[0].computedAt)}.</p>
    </section>}
  </main>;
}
