import type { Metadata } from "next";
import Link from "next/link";
import { getWorkspace } from "@/lib/workspace";
import { getLatestGameweek, getSquadCodes } from "@/lib/queries";
import { getNews, type PlayerNews } from "@/lib/nexus-queries";
import { percent } from "@/lib/nexus";
import { NexusHeader, formatWhen } from "@/components/NexusHeader";
import { PlayerKit } from "@/components/PlayerKit";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Team news" };

const SOURCES: Record<string, string> = {
  fpl: "FPL", bbc: "BBC Sport", sky: "Sky Sports", espn: "ESPN", ffscout: "Fantasy Football Scout", "football-london": "football.london",
};
const STATUS_TONE: Record<string, "good" | "warning" | "critical" | "muted"> = { out: "critical", doubt: "warning", returning: "good", available: "good" };
const DAYS = [2, 4, 7] as const;

export default async function NewsPage(props: PageProps<"/nexus/news">) {
  const params = await props.searchParams;
  const days = DAYS.find((value) => String(value) === params.days) ?? 4;
  const filter = params.show === "mine" ? "mine" : params.show === "media" ? "media" : "all";

  const { sb, season, teamId } = await getWorkspace();
  const gameweek = await getLatestGameweek(sb, teamId, season).catch(() => null);
  const squadCodes = gameweek ? await getSquadCodes(sb, teamId, season, gameweek).catch(() => new Set<number>()) : new Set<number>();
  const news = await getNews(sb, season, squadCodes, days).catch(() => null);

  if (!news) {
    return <main className="page-container animate-fade-in">
      <NexusHeader active="/nexus/news" kicker="TEAM NEWS" title={<>News is <em>on its way.</em></>} description="Headlines and FPL status changes are collected daily." stats={[]} />
      <div className="card nx-empty mt-6"><strong>No news stored yet</strong><code>python -m fpl_nexus.news collect</code></div>
    </main>;
  }

  const ranked = [...news.signals].sort((a, b) =>
    Number(b.player.inSquad) - Number(a.player.inSquad) || Number(b.verdict.official) - Number(a.verdict.official) || b.verdict.confidence - a.verdict.confidence);
  const signals = ranked.filter((s) => filter === "mine" ? s.player.inSquad : filter === "media" ? s.verdict.sources.some((source) => source !== "fpl") : true);
  const squadAlerts = ranked.filter((s) => s.player.inSquad && ["out", "doubt"].includes(s.verdict.status));
  const contradictions = ranked.filter((s) => s.verdict.contradiction);
  const link = (next: Record<string, string | undefined>) => {
    const search = new URLSearchParams(Object.entries({ days: days === 4 ? undefined : String(days), show: filter === "all" ? undefined : filter, ...next })
      .filter((entry): entry is [string, string] => !!entry[1]));
    return search.toString() ? `/nexus/news?${search}` : "/nexus/news";
  };

  return <main className="page-container animate-fade-in">
    <NexusHeader
      active="/nexus/news"
      kicker={`TEAM NEWS · LAST ${days} DAYS`}
      title={<>What the news says, <em>and how sure it is.</em></>}
      description={<>Headlines from five outlets and FPL&apos;s own status changes, read by a local model. A claim is kept only with a word-for-word quote that supports it. Claims are then combined per player: independent sources count, a syndicated headline counts once, FPL&apos;s own status decides, and contradictions are flagged. News is shown beside the forecasts and does not change them until its effect is measured. Last collected {formatWhen(news.collectedAt)}.</>}
      stats={[
        { value: news.items, label: "items stored" },
        { value: news.signals.length, label: "player signals" },
        { value: squadAlerts.length, label: "out or doubt in your squad" },
      ]}
    />

    <div className="nx-filters mt-6">
      {(["all", "mine", "media"] as const).map((key) => <Link key={key} href={link({ show: key === "all" ? undefined : key })} aria-current={filter === key ? "page" : undefined}>{key === "all" ? "Every player" : key === "mine" ? "My squad" : "Media reports"}</Link>)}
      <span aria-hidden="true" style={{ width: 8 }} />
      {DAYS.map((value) => <Link key={value} href={link({ days: value === 4 ? undefined : String(value) })} aria-current={days === value ? "page" : undefined}>{value} days</Link>)}
    </div>

    {contradictions.length > 0 && <section className="nx-section"><div className="card nx-step">
      <header><h3>Sources disagree</h3><span className="nx-chip" data-tone="warning">{contradictions.length}</span></header>
      <ul className="nx-flags">{contradictions.map((s) => <li key={`${s.player.playerCode}-${s.kind}`}>{s.player.player} ({s.kind}): {s.verdict.sources.map((source) => SOURCES[source] ?? source).join(", ")}. Read both before acting.</li>)}</ul>
    </div></section>}

    <section className="nx-section nx-grid-2">
      <div className="card">
        <div className="panel-heading"><div><h2>Availability signals</h2><p className="panel-subtitle">Combined per player and topic; ★ in your squad.</p></div></div>
        {!signals.length ? <div className="nx-empty"><strong>Nothing here</strong>No signals match this filter.</div> :
        <div className="overflow-x-auto"><table className="nx-table">
          <caption className="sr-only">Availability signals</caption>
          <thead><tr><th>Player</th><th>Status</th><th className="num">Confidence</th><th>Evidence</th></tr></thead>
          <tbody>{signals.slice(0, 80).map((s) => <SignalRow key={`${s.player.playerCode}-${s.kind}`} signal={s} />)}</tbody>
        </table></div>}
      </div>
      <aside className="card">
        <div className="panel-heading"><div><h2>Latest headlines</h2><p className="panel-subtitle">Excerpts only; open the link for the full story.</p></div></div>
        {!news.headlines.length ? <div className="nx-empty"><strong>No headlines</strong>None in this window.</div> :
        <ul className="nx-news">{news.headlines.slice(0, 40).map((item) => <li key={item.id}>
          <time dateTime={item.publishedAt ?? undefined}>{item.publishedAt ? formatWhen(item.publishedAt).replace(" UTC", "") : "-"}</time>
          <span><a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a><small>{SOURCES[item.source] ?? item.source}{item.players.length ? ` · ${item.players.slice(0, 4).map((p) => p.player + (p.inSquad ? " ★" : "")).join(", ")}` : ""}</small></span>
        </li>)}</ul>}
      </aside>
    </section>
    <p className="workspace-footnote mt-3">Confidence is 1 minus the chance that every independent source is wrong, using each outlet&apos;s prior reliability (FPL 1.0, BBC 0.85, Sky 0.8, ESPN 0.75, Fantasy Football Scout 0.7, football.london 0.6); unconfirmed reports count at 60%. It measures agreement between sources, not certainty about the player.</p>
  </main>;
}

function SignalRow({ signal }: { signal: PlayerNews }) {
  const { player, verdict, kind } = signal;
  const evidence = verdict.evidence[0];
  return <tr>
    <td><span className="nx-player"><PlayerKit code={player.teamCode} className="h-7 w-7 shrink-0" /><span><strong>{player.player}{player.inSquad ? " ★" : ""}</strong><small>{player.team} · {kind.replace("_", " ")}</small></span></span></td>
    <td><span className="nx-chip" data-tone={STATUS_TONE[verdict.status] ?? "muted"}>{verdict.status}{verdict.expectedReturn ? `, back ${verdict.expectedReturn}` : ""}</span></td>
    <td className="num">{percent(verdict.confidence)}</td>
    <td style={{ whiteSpace: "normal", minWidth: 220 }}>
      <span className="text-[11.5px] text-fg">&ldquo;{evidence.quote}&rdquo;</span>
      <small className="mt-1 block text-[10px] text-fg-muted">{verdict.sources.map((source) => SOURCES[source] ?? source).join(", ")}{evidence.source !== "fpl" ? <> · <a href={evidence.url} target="_blank" rel="noopener noreferrer" className="underline">source</a></> : null}</small>
    </td>
  </tr>;
}
