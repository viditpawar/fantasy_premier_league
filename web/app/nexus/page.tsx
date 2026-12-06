import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getLatestGameweek, getSquadCodes } from "@/lib/queries";
import { getNexusProjections, type NexusProjection } from "@/lib/nexus-queries";
import { POSITIONS, percent, points, rangeGeometry } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";
import { money } from "@/lib/format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Nexus projections" };

const SORTS = {
  xp: { label: "Expected points", value: (row: NexusProjection) => row.nexus ?? -1 },
  haul: { label: "Haul chance", value: (row: NexusProjection) => row.outlook?.haul ?? -1 },
  six: { label: "Next six gameweeks", value: (row: NexusProjection) => row.nexusHorizon ?? -1 },
  value: { label: "Points per £m", value: (row: NexusProjection) => (row.nexus ?? 0) / Math.max(row.player.price, 3.5) },
} as const;
type SortKey = keyof typeof SORTS;
const SHOWN = 60;

function query(params: Record<string, string | undefined>) {
  const search = new URLSearchParams(Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]));
  const text = search.toString();
  return text ? `/nexus?${text}` : "/nexus";
}

export default async function NexusPage(props: PageProps<"/nexus">) {
  const params = await props.searchParams;
  const position = typeof params.pos === "string" && (POSITIONS as readonly string[]).includes(params.pos) ? params.pos : undefined;
  const sort: SortKey = typeof params.sort === "string" && params.sort in SORTS ? params.sort as SortKey : "xp";
  const mine = params.mine === "1";

  const { sb, season, teamId } = await getWorkspace();
  const gameweek = await getLatestGameweek(sb, teamId, season).catch(() => null);
  const squadCodes = gameweek ? await getSquadCodes(sb, teamId, season, gameweek).catch(() => new Set<number>()) : new Set<number>();
  const data = await getNexusProjections(sb, season, squadCodes).catch(() => null);

  if (!data) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus" kicker="FPL NEXUS" title={<>Projections are <em>on their way.</em></>} description="The ledger has no Nexus forecast for this season yet. The daily training workflow records one before every deadline." stats={[]} />
      <div className="card nx-empty mt-6"><strong>No forecasts yet</strong>Run <code>python -m fpl_nexus.models.nexus predict --save</code> or wait for the next scheduled run.</div>
    </main>;
  }

  const all = data.rows;
  const filtered = all.filter((row) => (!position || row.player.position === position) && (!mine || row.player.inSquad));
  const rows = [...filtered].sort((a, b) => SORTS[sort].value(b) - SORTS[sort].value(a) || a.player.player.localeCompare(b.player.player)).slice(0, SHOWN);
  const scale = Math.max(15, ...rows.map((row) => row.outlook?.p90 ?? 0));
  const nexusRun = data.runs.find((run) => run.source === "nexus");
  const byXp = [...all].sort((a, b) => (b.nexus ?? -1) - (a.nexus ?? -1));
  const byHaul = [...all].sort((a, b) => (b.outlook?.haul ?? -1) - (a.outlook?.haul ?? -1));
  const byValue = all.filter((row) => (row.nexus ?? 0) >= 3).sort((a, b) => SORTS.value.value(b) - SORTS.value.value(a));
  const split = all.filter((row) => row.nexus != null && row.learned != null && (row.nexus ?? 0) + (row.learned ?? 0) >= 6)
    .sort((a, b) => Math.abs((b.nexus ?? 0) - (b.learned ?? 0)) - Math.abs((a.nexus ?? 0) - (a.learned ?? 0)))[0];
  const squadXp = all.filter((row) => row.player.inSquad).map((row) => row.nexus ?? 0).sort((a, b) => b - a).slice(0, 11).reduce((sum, value) => sum + value, 0);

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus"
      kicker={`FPL NEXUS · GW${data.gameweek} DEADLINE`}
      title={<>Every player, <em>simulated 10,000 times.</em></>}
      description={<>Expected points from the Nexus component model (minutes, goals, assists, clean sheets, defensive actions, saves and bonus), with ranges and haul chances from simulated gameweeks. Results through GW{nexusRun?.trainedThrough ?? "?"}; recorded {formatWhen(nexusRun?.generatedAt)}.</>}
      stats={[
        { value: all.length, label: "players forecast" },
        { value: data.horizon.length, label: "gameweeks ahead" },
        { value: squadCodes.size ? points(squadXp) : "-", label: "your best XI, expected" },
      ]}
    />

    <section className="nx-section nx-kpis" aria-label="Highlights">
      <Highlight label="Top projection" row={byXp[0]} value={points(byXp[0]?.nexus)} hint="expected points this gameweek" />
      <Highlight label="Best haul chance" row={byHaul[0]} value={percent(byHaul[0]?.outlook?.haul)} hint="chance of 10 points or more" />
      <Highlight label="Best value" row={byValue[0]} value={byValue[0] ? `${(SORTS.value.value(byValue[0])).toFixed(2)}` : "-"} hint="expected points per £m" />
      <Highlight label="Biggest disagreement" row={split} value={split ? `${(split.nexus! - split.learned!) >= 0 ? "+" : ""}${(split.nexus! - split.learned!).toFixed(1)}` : "-"} hint="Nexus minus the current model" />
    </section>

    <section className="nx-section">
      <div className="nx-section-head">
        <div><span className="section-label">GAMEWEEK {data.gameweek} PROJECTIONS</span><h2>{mine ? "Your squad" : position ? `${position} by ${SORTS[sort].label.toLowerCase()}` : `Top ${SHOWN} by ${SORTS[sort].label.toLowerCase()}`}</h2></div>
        <div className="flex flex-wrap items-center gap-2">
          <nav className="nx-tabs" aria-label="Position">{[undefined, ...POSITIONS].map((value) => <Link key={value ?? "all"} href={query({ pos: value, sort: sort === "xp" ? undefined : sort, mine: mine ? "1" : undefined })} aria-current={value === position ? "page" : undefined}>{value ?? "All"}</Link>)}</nav>
          <nav className="nx-tabs" aria-label="Sort">{(Object.keys(SORTS) as SortKey[]).map((key) => <Link key={key} href={query({ pos: position, sort: key === "xp" ? undefined : key, mine: mine ? "1" : undefined })} aria-current={key === sort ? "page" : undefined}>{SORTS[key].label}</Link>)}</nav>
          {squadCodes.size > 0 && <Link className="button-secondary" href={query({ pos: position, sort: sort === "xp" ? undefined : sort, mine: mine ? undefined : "1" })} aria-pressed={mine}>{mine ? "Show everyone" : "My squad only"}</Link>}
        </div>
      </div>
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Nexus projections for gameweek {data.gameweek}</caption>
          <thead><tr>
            <th>#</th><th>Player</th><th>Fixture</th><th className="num">Nexus xP</th><th className="nx-hide-sm">Simulated range (10-90%)</th>
            <th className="num">Haul</th><th className="num nx-hide-sm">Blank</th><th className="num nx-hide-sm">Next {data.horizon.length}</th>
            <th className="num nx-hide-sm">Current model</th><th className="num nx-hide-sm">FPL xP</th>
          </tr></thead>
          <tbody>{rows.map((row, i) => {
            const outlook = row.outlook;
            const bar = outlook ? rangeGeometry(outlook.p10, outlook.mean, outlook.p90, scale) : null;
            return <tr key={row.player.playerCode}>
              <td><span className="nx-rank" data-top={i < 3}>{i + 1}</span></td>
              <td><Link href={`/players/${row.player.playerCode}`} className="nx-player"><PlayerKit code={row.player.teamCode} goalkeeper={row.player.position === "GKP"} className="h-8 w-8 shrink-0" /><span><strong>{row.player.player} {row.player.inSquad && <span className="nx-chip" data-tone="accent">Yours</span>}</strong><small>{row.player.team} · {row.player.position} · {money(row.player.nowCost)}{row.player.chanceOfPlaying != null && row.player.chanceOfPlaying < 100 ? ` · ${row.player.chanceOfPlaying}% to play` : ""}</small></span></Link></td>
              <td>{outlook?.fixture ?? "-"}</td>
              <td className="num"><span className="nx-points">{points(row.nexus)}</span></td>
              <td className="nx-hide-sm">{outlook && bar ? <span className="nx-range" title={`10th-90th percentile ${outlook.p10.toFixed(0)}-${outlook.p90.toFixed(0)} points; simulated mean ${outlook.mean.toFixed(2)}`}>
                <span className="nx-range-track"><span className="nx-range-band" style={{ left: `${bar.left}%`, width: `${bar.width}%` }} /><span className="nx-range-mark" style={{ left: `${bar.marker}%` }} /></span>
                <span className="nx-range-text">{outlook.p10.toFixed(0)}-{outlook.p90.toFixed(0)}</span></span> : "-"}</td>
              <td className="num">{percent(outlook?.haul)}</td>
              <td className="num nx-hide-sm">{percent(outlook?.blank)}</td>
              <td className="num nx-hide-sm">{points(row.nexusHorizon)}</td>
              <td className="num nx-hide-sm">{points(row.learned)}</td>
              <td className="num nx-hide-sm">{points(row.fplEp)}</td>
            </tr>;
          })}
          {!rows.length && <tr><td colSpan={10}><div className="nx-empty"><strong>No players match</strong>Try another position or show everyone.</div></td></tr>}
          </tbody>
        </table>
      </div>
      <p className="workspace-footnote mt-3">Expected points include FPL&apos;s playing chance. The range, haul (10+ points) and blank (2 or fewer) chances come from {data.outlookGameweek === data.gameweek ? "" : "the latest "}simulated gameweeks{data.outlookGeneratedAt ? `, run ${formatWhen(data.outlookGeneratedAt)}` : ""}; the tick marks the simulated average, which can differ from the component model&apos;s by a few tenths. &ldquo;Current model&rdquo; is learned-hgb-v3, which still drives the advice; FPL xP is the game&apos;s own forecast.</p>
    </section>
  </main>;
}

function Highlight({ label, row, value, hint }: { label: string; row: NexusProjection | undefined; value: string; hint: string }) {
  return <div className="card nx-kpi">
    <span>{label}</span>
    <strong>{value}</strong>
    <small>{row ? <Link className="text-link" href={`/players/${row.player.playerCode}`}>{row.player.player} · {row.player.team}</Link> : "-"}<br />{hint}</small>
  </div>;
}
