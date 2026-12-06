import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getLatestGameweek, getSquadCodes } from "@/lib/queries";
import { getPriceOutlook, type PriceChance } from "@/lib/nexus-queries";
import { POSITIONS, percent } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Price changes" };

const VIEWS = {
  rise: { label: "Likely risers", note: "Highest chance of a price rise in the week after the deadline." },
  fall: { label: "Likely fallers", note: "Highest chance of a price fall in the week after the deadline." },
  mine: { label: "My squad", note: "Your 15: a fall lowers your selling price, a rise raises it by half." },
  all: { label: "Everyone", note: "Every player, by the larger of the two chances." },
} as const;
type View = keyof typeof VIEWS;
const SHOWN = 40;

function href(params: Record<string, string | undefined>) {
  const search = new URLSearchParams(Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]));
  const text = search.toString();
  return text ? `/nexus/prices?${text}` : "/nexus/prices";
}

const net = (value: number | null) => value == null ? "-" : `${value > 0 ? "+" : ""}${value.toLocaleString("en-GB")}`;

export default async function PricesPage(props: PageProps<"/nexus/prices">) {
  const params = await props.searchParams;
  const view: View = typeof params.view === "string" && params.view in VIEWS ? params.view as View : "rise";
  const position = typeof params.pos === "string" && (POSITIONS as readonly string[]).includes(params.pos) ? params.pos : undefined;

  const { sb, season, teamId } = await getWorkspace();
  const gameweek = await getLatestGameweek(sb, teamId, season).catch(() => null);
  const squadCodes = gameweek ? await getSquadCodes(sb, teamId, season, gameweek).catch(() => new Set<number>()) : new Set<number>();
  const data = await getPriceOutlook(sb, season, squadCodes).catch(() => null);

  if (!data || !data.rows.length) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/prices" kicker="PRICE MODEL" title={<>Price chances are <em>on their way.</em></>} description="The weekly price model publishes from the daily training workflow." stats={[]} />
      <div className="card nx-empty mt-6"><strong>No price chances yet</strong><code>python -m fpl_nexus.models.prices publish</code></div>
    </main>;
  }

  const pool = data.rows.filter((row) => !position || row.player.position === position);
  const order: Record<View, (a: PriceChance, b: PriceChance) => number> = {
    rise: (a, b) => b.pRise - a.pRise,
    fall: (a, b) => b.pFall - a.pFall,
    mine: (a, b) => Math.max(b.pRise, b.pFall) - Math.max(a.pRise, a.pFall),
    all: (a, b) => Math.max(b.pRise, b.pFall) - Math.max(a.pRise, a.pFall),
  };
  const rows = (view === "mine" ? pool.filter((row) => row.player.inSquad) : pool).sort(order[view]).slice(0, SHOWN);
  const likelyRise = data.rows.filter((row) => row.pRise >= 0.5).length;
  const likelyFall = data.rows.filter((row) => row.pFall >= 0.5).length;
  const mineAtRisk = data.rows.filter((row) => row.player.inSquad && row.pFall >= 0.2).length;

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/prices"
      kicker={`PRICE MODEL · AFTER THE GW${data.gameweek} DEADLINE`}
      title={<>Who rises, who falls, <em>next week.</em></>}
      description={<>For every player, the chance that his price rises, falls or stays in the week after the GW{data.gameweek} deadline, from the weekly price model ({data.model}). It reads this window&apos;s transfers so far, ownership, recent price moves and last week&apos;s points. On 2024-25 and 2025-26, held out, its log loss was 0.187 and 0.181 against 0.280 and 0.275 for a transfer-threshold rule, with chances calibrated within half a percentage point. Information only: it does not change the advice. Published {formatWhen(data.computedAt)}.</>}
      stats={[
        { value: likelyRise, label: "players at 50%+ to rise" },
        { value: likelyFall, label: "players at 50%+ to fall" },
        { value: mineAtRisk, label: "of your squad at 20%+ to fall" },
      ]}
    />

    <section className="nx-section">
      <div className="nx-section-head">
        <div><span className="section-label">{VIEWS[view].label.toUpperCase()}</span><h2>{VIEWS[view].label}</h2><p>{VIEWS[view].note}</p></div>
        <div className="nx-legend" aria-label="Legend"><span><i className="nx-swatch-home" />Rise</span><span><i className="nx-swatch-none" />No change</span><span><i className="nx-swatch-sub" />Fall</span></div>
      </div>
      <div className="nx-filters mb-4">
        {(Object.keys(VIEWS) as View[]).map((key) => <Link key={key} href={href({ view: key === "rise" ? undefined : key, pos: position })} aria-current={key === view ? "page" : undefined}>{VIEWS[key].label}</Link>)}
        <span aria-hidden="true" style={{ width: 8 }} />
        {[undefined, ...POSITIONS].map((pos) => <Link key={pos ?? "all"} href={href({ view: view === "rise" ? undefined : view, pos })} aria-current={pos === position ? "page" : undefined}>{pos ?? "All positions"}</Link>)}
      </div>
      {!rows.length ? <div className="card nx-empty"><strong>Nobody here</strong>No player matches this view.</div> :
      <div className="card overflow-x-auto">
        <table className="nx-table">
          <caption className="sr-only">Chances of a price rise, no change and a fall in the week after the GW{data.gameweek} deadline</caption>
          <thead><tr><th>Player</th><th className="num">Rise</th><th className="num">Fall</th><th>Split</th><th className="num">Net transfers</th><th className="num nx-hide-sm">Owned</th></tr></thead>
          <tbody>{rows.map((row) => <tr key={row.player.playerCode}>
            <td><span className="nx-player"><PlayerKit code={row.player.teamCode} className="h-7 w-7 shrink-0" /><span><strong>{row.player.player}{row.player.inSquad ? " ★" : ""}</strong><small>{row.player.team} · {row.player.position} · £{row.player.price.toFixed(1)}m</small></span></span></td>
            <td className="num"><span className="nx-points">{percent(row.pRise)}</span></td>
            <td className="num">{percent(row.pFall)}</td>
            <td><span className="nx-stack" role="img" aria-label={`Rise ${percent(row.pRise)}, no change ${percent(row.pNone)}, fall ${percent(row.pFall)}`}>
              <span className="start" style={{ width: `${row.pRise * 100}%` }} /><span className="none" style={{ width: `${row.pNone * 100}%` }} /><span className="sub" style={{ width: `${row.pFall * 100}%` }} />
            </span></td>
            <td className="num">{net(row.netTransfers)}</td>
            <td className="num nx-hide-sm">{row.player.ownership == null ? "-" : `${row.player.ownership.toFixed(1)}%`}</td>
          </tr>)}</tbody>
        </table>
      </div>}
      <p className="workspace-footnote mt-3">★ in your squad. Net transfers: this window so far (since the last deadline), so before the deadline the window is incomplete and the chances firm up as it nears. The chance covers the week after the deadline, not tonight: whether a price moves overnight needs hourly transfer data, which has been collected only since 6 December. FPL&apos;s price rules are not published; this model learns them from five seasons of weekly prices.</p>
    </section>
  </main>;
}
