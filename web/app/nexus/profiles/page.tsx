import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getLatestGameweek, getSquadCodes } from "@/lib/queries";
import { getProfiles, type AnalysisCheck, type PlayerProfile } from "@/lib/nexus-queries";
import { POSITIONS } from "@/lib/nexus";
import { money } from "@/lib/format";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Player profiles" };

const GROUP_SHOWN = 14;

const signed = (value: number) => `${value > 0 ? "+" : ""}${value.toFixed(1)}`;
const chance = (tail: number | null) => tail == null ? "-" : tail < 0.001 ? "<0.1%" : `${(tail * 100).toFixed(tail < 0.1 ? 1 : 0)}%`;

function href(params: Record<string, string | undefined>, hash = "") {
  const search = new URLSearchParams(Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]));
  const text = search.toString();
  return `/nexus/profiles${text ? `?${text}` : ""}${hash}`;
}

/** The smallest and largest of one number across the check seasons, e.g. "1.07-1.35". */
function spread(check: AnalysisCheck | undefined, key: "stat_gap" | "price_gap"): string | null {
  const seasons = Object.values((check?.detail ?? {}) as Record<string, { similar?: Record<string, number> }>);
  const values = seasons.map((season) => season.similar?.[key]).filter((value): value is number => typeof value === "number");
  return values.length ? `${Math.min(...values).toFixed(2)}-${Math.max(...values).toFixed(2)}` : null;
}

function PlayerCell({ profile }: { profile: PlayerProfile }) {
  const player = profile.player;
  return <span className="nx-player"><PlayerKit code={player.teamCode} className="h-7 w-7 shrink-0" />
    <span><Link href={`/players/${player.playerCode}`}><strong>{player.player}{player.inSquad ? " ★" : ""}</strong></Link><small>{player.team} · {player.position} · {money(player.nowCost)}</small></span></span>;
}

export default async function ProfilesPage(props: PageProps<"/nexus/profiles">) {
  const params = await props.searchParams;
  const position = typeof params.pos === "string" && (POSITIONS as readonly string[]).includes(params.pos) ? params.pos : "MID";
  const chosen = typeof params.player === "string" ? Number(params.player) : null;

  const { sb, season, teamId } = await getWorkspace();
  const gameweek = await getLatestGameweek(sb, teamId, season).catch(() => null);
  const squadCodes = gameweek ? await getSquadCodes(sb, teamId, season, gameweek).catch(() => new Set<number>()) : new Set<number>();
  const data = await getProfiles(sb, season, squadCodes).catch(() => null);

  if (!data || !data.profiles.length) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/profiles" kicker="PLAYER PROFILES" title={<>Profiles are <em>on their way.</em></>} description="Similar players and unusual finishing are published daily by the training workflow." stats={[]} />
      <div className="card nx-empty mt-6"><strong>No profiles yet</strong><code>python -m fpl_nexus.models.profiles publish</code></div>
    </main>;
  }

  const { profiles, clubs, checks } = data;
  const flagged = profiles.filter((p) => p.goalsFlag || p.assistsFlag)
    .sort((a, b) => Math.min(a.goalsTail ?? 1, a.assistsTail ?? 1) - Math.min(b.goalsTail ?? 1, b.assistsTail ?? 1));
  const withXg = profiles.filter((p) => p.expectedGoals != null && p.player.minutes >= 450);
  const byGap = [...withXg].sort((a, b) => (b.goals - (b.expectedGoals ?? 0)) - (a.goals - (a.expectedGoals ?? 0)));
  const gaps = [...byGap.slice(0, 6), ...byGap.slice(-6).reverse()];
  const clubRows = [...clubs].sort((a, b) => ((b.goalsFor - b.xgFor) - (b.goalsAgainst - b.xgAgainst)) - ((a.goalsFor - a.xgFor) - (a.goalsAgainst - a.xgAgainst)));
  const clubFlags = clubs.filter((c) => c.forFlag || c.againstFlag).length;

  const grouped = profiles.filter((p) => p.groupId != null && p.player.position === position);
  const groups = [...new Set(grouped.map((p) => p.groupId as number))].map((id) => {
    const members = grouped.filter((p) => p.groupId === id).sort((a, b) => b.player.minutes - a.player.minutes);
    return { id, label: members[0]?.groupLabel ?? "Group", members };
  }).sort((a, b) => b.members.length - a.members.length);
  const selected = chosen == null ? null : profiles.find((p) => p.player.playerCode === chosen && p.similar.length) ?? null;

  const similarCheck = checks.similar_players;
  const cooling = checks.finishing_cooling;
  const statGap = spread(similarCheck, "stat_gap");
  const priceGap = spread(similarCheck, "price_gap");

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/profiles"
      kicker="PLAYER PROFILES · ANALYSIS"
      title={<>Who plays alike, <em>who runs hot.</em></>}
      description={<>Two of the blueprint&apos;s analyses. Similar players groups everyone with 450+ minutes by per-90 numbers that fit their position (expected goals and assists, threat, creativity, defensive work, saves, bonus points), leaving points out. Unusual finishing compares goals with expected goals, and FPL assists with expected assists. Reports only: no model reads them. Updated {data.computedAt ? formatWhen(data.computedAt) : "-"}.</>}
      stats={[
        { value: grouped.length ? profiles.filter((p) => p.groupId != null).length : "-", label: "players profiled" },
        { value: flagged.length, label: "unusual finishers" },
        { value: clubFlags, label: "clubs flagged" },
      ]}
    />

    <section className="nx-section" id="finishing">
      <div className="nx-section-head">
        <div><span className="section-label">ANOMALIES</span><h2>Unusual finishing</h2><p>Flagged when the gap to expected is at least 2 and a gap that large would happen less than 1% of the time to a player finishing at his expected rate.</p></div>
      </div>
      {!flagged.length ? <div className="card nx-empty"><strong>No unusual finishers</strong>No player crosses the bar this season.</div> :
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Players whose goals or assists are far from expected</caption>
          <thead><tr><th>Player</th><th>What</th><th className="num">Actual</th><th className="num">Expected</th><th className="num">Gap</th><th className="num nx-hide-sm">Chance</th></tr></thead>
          <tbody>{flagged.flatMap((p) => [
            ...(p.goalsFlag ? [{ what: "Goals", actual: p.goals, expected: p.expectedGoals ?? 0, tail: p.goalsTail, flag: p.goalsFlag }] : []),
            ...(p.assistsFlag ? [{ what: "Assists", actual: p.assists, expected: p.expectedAssists ?? 0, tail: p.assistsTail, flag: p.assistsFlag }] : []),
          ].map((row) => <tr key={`${p.player.playerCode}-${row.what}`}>
            <td><PlayerCell profile={p} /></td>
            <td><span className="nx-chip" data-tone={row.flag === "above" ? "good" : "critical"}>{row.what} {row.flag} expected</span></td>
            <td className="num"><span className="nx-points">{row.actual}</span></td>
            <td className="num">{row.expected.toFixed(1)}</td>
            <td className="num">{signed(row.actual - row.expected)}</td>
            <td className="num nx-hide-sm">{chance(row.tail)}</td>
          </tr>))}</tbody>
        </table>
      </div>}
      <p className="workspace-footnote mt-3">Expected assists are scaled to FPL&apos;s definition: FPL also credits rebounds, deflections and won penalties, so across 2023-24 to 2025-26 it gave about 1.39 assists per expected assist. {cooling?.passed ? "In the historical check, flagged finishers moved most of the way back to expected in the second half of the season." : "Whether gaps like these close later is untested: at the half-season of 2023-24 to 2025-26 the bar caught too few players to check, so no flag says “expect cooling”. Adding a finishing-skill term made our goal forecasts worse, so the models treat finishing gaps as noise."}</p>
    </section>

    <section className="nx-section">
      <div className="nx-section-head">
        <div><span className="section-label">GOALS AGAINST xG</span><h2>The largest goal gaps</h2><p>The six players furthest above expected goals and the six furthest below, among those with 450+ minutes. Most are within normal luck.</p></div>
      </div>
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Goals minus expected goals, largest gaps</caption>
          <thead><tr><th>Player</th><th className="num">Goals</th><th className="num">xG</th><th className="num">Gap</th><th className="num nx-hide-sm">Chance</th></tr></thead>
          <tbody>{gaps.map((p) => <tr key={p.player.playerCode}>
            <td><PlayerCell profile={p} /></td>
            <td className="num"><span className="nx-points">{p.goals}</span></td>
            <td className="num">{(p.expectedGoals ?? 0).toFixed(1)}</td>
            <td className="num">{signed(p.goals - (p.expectedGoals ?? 0))}</td>
            <td className="num nx-hide-sm">{chance(p.goalsTail)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="workspace-footnote mt-3">Chance: how often a gap at least this large happens to a player who finishes exactly at his expected rate (Poisson).</p>
    </section>

    {clubRows.length > 0 && <section className="nx-section" id="clubs">
      <div className="nx-section-head">
        <div><span className="section-label">CLUBS</span><h2>Club goals against expected</h2><p>Goals scored and conceded against the expected goals of each match, this season. Net: scored above expected plus conceded below expected.</p></div>
      </div>
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Club goals scored and conceded against expected goals</caption>
          <thead><tr><th>Club</th><th className="num">Scored</th><th className="num nx-hide-sm">xG</th><th className="num">Conceded</th><th className="num nx-hide-sm">xG against</th><th className="num">Net</th></tr></thead>
          <tbody>{clubRows.map((club) => <tr key={club.team}>
            <td><span className="nx-player"><PlayerKit code={club.teamCode} className="h-7 w-7 shrink-0" /><strong>{club.team}</strong>{(club.forFlag || club.againstFlag) && <span className="nx-chip" data-tone="warning">Unusual</span>}</span></td>
            <td className="num">{club.goalsFor}</td>
            <td className="num nx-hide-sm">{club.xgFor.toFixed(1)}</td>
            <td className="num">{club.goalsAgainst}</td>
            <td className="num nx-hide-sm">{club.xgAgainst.toFixed(1)}</td>
            <td className="num"><span className="nx-points">{signed((club.goalsFor - club.xgFor) - (club.goalsAgainst - club.xgAgainst))}</span></td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="workspace-footnote mt-3">A club is marked unusual by the same bar as players. Expected goals per match are the sum of the players&apos; expected goals.</p>
    </section>}

    <section className="nx-section" id="similar">
      <div className="nx-section-head">
        <div><span className="section-label">CLUSTERS</span><h2>Similar players</h2><p>Groups from k-means within each position; pick a player to see the five most like him.</p></div>
      </div>
      <div className="nx-filters mb-4">
        {POSITIONS.map((pos) => <Link key={pos} href={href({ pos }, "#similar")} aria-current={pos === position ? "page" : undefined}>{pos}</Link>)}
      </div>
      {selected && <div className="card mb-4 p-4">
        <p className="mb-3 text-sm text-fg-muted">Most like <strong className="text-fg">{selected.player.player}</strong> ({selected.groupLabel?.toLowerCase()}, {money(selected.player.nowCost)}, {selected.player.totalPoints} points):</p>
        <div className="overflow-x-auto">
          <table className="nx-table">
            <caption className="sr-only">The five players most similar to {selected.player.player}</caption>
            <thead><tr><th>Player</th><th className="num">Price</th><th className="num">Points</th><th className="num nx-hide-sm">Minutes</th><th className="num">Per 90</th></tr></thead>
            <tbody>{[selected.player, ...selected.similar].map((player, index) => <tr key={player.playerCode}>
              <td><span className="nx-player"><PlayerKit code={player.teamCode} className="h-7 w-7 shrink-0" /><span><Link href={`/players/${player.playerCode}`}><strong>{player.player}{player.inSquad ? " ★" : ""}</strong></Link><small>{index === 0 ? "selected" : `${player.team} · ${player.position}`}</small></span></span></td>
              <td className="num">{money(player.nowCost)}</td>
              <td className="num"><span className="nx-points">{player.totalPoints}</span></td>
              <td className="num nx-hide-sm">{player.minutes}</td>
              <td className="num">{player.minutes ? (player.totalPoints * 90 / player.minutes).toFixed(1) : "-"}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </div>}
      <div className="grid gap-3 md:grid-cols-2">
        {groups.map((group) => <div className="card p-4" key={group.id}>
          <h3 className="mb-1 text-base font-semibold">{group.label}</h3>
          <p className="mb-3 text-xs text-fg-muted">{group.members.length} {position} players{group.members.length > GROUP_SHOWN ? `; the ${GROUP_SHOWN} with most minutes` : ""}</p>
          <div className="nx-filters">
            {group.members.slice(0, GROUP_SHOWN).map((p) => <Link key={p.player.playerCode} href={href({ pos: position, player: String(p.player.playerCode) }, "#similar")} aria-current={p.player.playerCode === chosen ? "page" : undefined}>{p.player.player}{p.player.inSquad ? " ★" : ""}</Link>)}
          </div>
        </div>)}
      </div>
      <p className="workspace-footnote mt-3">{similarCheck?.passed
        ? <>Checked on 2023-24 to 2025-26: players were described by their first 19 gameweeks, and their second-half points per 90 were closer to their five statistical neighbours&apos; ({statGap} points apart) than to the five players nearest in price ({priceGap}). The edge is small: similar style, not a points forecast.</>
        : <>These groups describe playing style. In the historical check they did not predict similar points better than price did.</>} ★ in your squad.</p>
    </section>
  </main>;
}
