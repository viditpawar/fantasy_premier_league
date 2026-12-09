import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getSupabase } from "@/lib/supabase";
import {
  getCurrentSeason,
  getLeagueRivals,
  getLeagueStandings,
  getManagerLeagues,
  getTeamId,
} from "@/lib/queries";
import { LeagueStandingsTable } from "@/components/LeagueStandingsTable";
import { SectionHeader } from "@/components/ui/SectionHeader";
import { Hero } from "@/components/ui/Hero";
import { EmptyState } from "@/components/ui/EmptyState";
import { IconArrowLeft, IconTrophy } from "@/components/icons";
import { getRivalSwings } from "@/lib/nexus-queries";

export const dynamic = "force-dynamic";

export async function generateMetadata(props: PageProps<"/leagues/[id]">): Promise<Metadata> {
  const { id } = await props.params;
  const sb = await getSupabase();
  const season = await getCurrentSeason(sb).catch(() => null);
  if (!season) return { title: "League" };
  const teamId = await getTeamId(sb).catch(() => null);
  if (!teamId) return { title: "League" };
  const leagues = await getManagerLeagues(sb, teamId, season).catch(() => []);
  return { title: leagues.find((l) => l.leagueId === Number(id))?.leagueName ?? "League" };
}

const MEDAL = ["#f5c542", "#c7cad1", "#d99358"];

export default async function LeagueDetailPage(props: PageProps<"/leagues/[id]">) {
  const { id } = await props.params;
  const leagueId = Number(id);
  if (!Number.isFinite(leagueId)) notFound();

  const sb = await getSupabase();
  const season = await getCurrentSeason(sb);
  const teamId = await getTeamId(sb);
  const [leagues, standings] = await Promise.all([
    getManagerLeagues(sb, teamId, season),
    getLeagueStandings(sb, leagueId, season),
  ]);

  const league = leagues.find((l) => l.leagueId === leagueId);
  if (!league) notFound();

  const [rivals, swings] = await Promise.all([
    getLeagueRivals(sb, leagueId, season, teamId, league.leagueName).catch(() => null),
    getRivalSwings(sb, season, leagueId, teamId).catch(() => null),
  ]);
  const byNet = swings ? [...swings.rows].filter((r) => Math.abs(r.net) >= 0.1).sort((a, b) => b.net - a.net) : [];
  const swingRows = [...byNet.filter((r) => r.net > 0).slice(0, 6), ...byNet.filter((r) => r.net < 0).slice(-6)];
  const captains = swings ? [...swings.rows].filter((r) => r.captained > 0).sort((a, b) => b.captained - a.captained).slice(0, 4) : [];

  return (
    <main className="animate-fade-in mx-auto w-full max-w-3xl px-4 py-6">
      <Link
        href="/leagues"
        className="mb-3 inline-flex items-center gap-1 text-sm text-fg-muted transition-colors hover:text-fg"
      >
        <IconArrowLeft className="h-4 w-4" /> Leagues &amp; Cups
      </Link>
      <Hero
        icon={<IconTrophy className="h-4 w-4" />}
        eyebrow={`${season} · ${league.leagueType === "classic" ? "Classic league" : "Head-to-head"}`}
        title={league.leagueName}
        stats={
          rivals?.me
            ? [
                { label: "Your rank", value: `#${rivals.me.rank}`, accent: true },
                { label: "Total points", value: rivals.me.total },
                ...(rivals.gapToFirst
                  ? [{ label: "Behind 1st", value: rivals.gapToFirst }]
                  : []),
              ]
            : undefined
        }
      />

      {standings.length === 0 ? (
        <EmptyState title="No standings snapshot yet">
          They&apos;ll show up after the next ingest run.
        </EmptyState>
      ) : (
        <>
          {rivals && rivals.podium.length > 0 && (
            <div className="mb-5 grid grid-cols-3 items-end gap-2.5">
              {rivals.podium.map((p, i) => (
                <div
                  key={p.entryTeamId}
                  className={`card card-hover relative overflow-hidden px-3 text-center ${
                    i === 0 ? "py-4" : "py-3"
                  } ${p.isMe ? "ring-2 ring-accent" : ""}`}
                  style={{ order: [1, 0, 2][i] ?? i }}
                >
                  <div
                    className="pointer-events-none absolute inset-x-0 top-0 h-1"
                    style={{ background: MEDAL[i] }}
                  />
                  <div
                    className="mx-auto mb-1.5 flex items-center justify-center rounded-full text-sm font-extrabold text-white shadow-sm"
                    style={{
                      background: `linear-gradient(135deg, ${MEDAL[i]}, color-mix(in oklab, ${MEDAL[i]} 60%, black))`,
                      width: i === 0 ? "2.25rem" : "2rem",
                      height: i === 0 ? "2.25rem" : "2rem",
                    }}
                  >
                    {i + 1}
                  </div>
                  <div className="truncate text-sm font-bold text-fg">{p.entryName}</div>
                  <div className="truncate text-[11px] text-fg-subtle">{p.playerName}</div>
                  <div className="mt-1 text-lg font-extrabold tabular-nums text-fg">{p.total}</div>
                </div>
              ))}
            </div>
          )}

          {rivals?.me && (
            <div className="card card-hover mb-5 flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
              <div className="flex items-center gap-3">
                <span
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-sm font-extrabold text-white"
                  style={{ background: "linear-gradient(135deg, var(--accent), var(--brand-purple-bright))" }}
                >
                  #{rivals.me.rank}
                </span>
                <div>
                  <span className="section-label">Your position</span>
                  <div className="text-xl font-extrabold text-fg">{rivals.me.total} pts</div>
                </div>
              </div>
              <div className="text-right text-xs text-fg-muted">
                {rivals.gapToFirst != null && rivals.gapToFirst > 0 && (
                  <div>{rivals.gapToFirst} pts behind 1st</div>
                )}
                {rivals.gapToPodium != null && rivals.gapToPodium > 0 && (
                  <div>{rivals.gapToPodium} pts off the podium</div>
                )}
                {rivals.gapToNextRank != null && rivals.gapToNextRank > 0 && (
                  <div>{rivals.gapToNextRank} pts to the place above</div>
                )}
                {!rivals.gapToFirst && !rivals.gapToPodium && !rivals.gapToNextRank && (
                  <div className="font-bold text-accent">Leading! 🏆</div>
                )}
              </div>
            </div>
          )}

          {swings && swingRows.length > 0 && (
            <section className="mb-6">
              <SectionHeader title={`Rival swings, GW${swings.gameweek}`} hint={`${swings.rivals} rivals`} />
              <div className="card px-4 py-3">
                <p className="mb-2 text-xs text-fg-muted">
                  Your picks against your rivals&apos; for GW{swings.gameweek}, taken from their public teams after the deadline.
                  Swing is your multiplier minus their average (effective ownership): at +1 you gain a point on the
                  league for every point he scores; at −1 you lose one. The six largest each way.
                  {captains.length > 0 && <> Their captains: {captains.map((c) => `${c.player.player} ${Math.round(c.captained)}%`).join(", ")}.</>}
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-sm">
                    <caption className="sr-only">Players whose points move you most against this league</caption>
                    <thead>
                      <tr className="border-b border-border text-[10px] uppercase tracking-wide text-fg-subtle">
                        <th className="px-2 py-2 text-left">Player</th>
                        <th className="px-2 py-2 text-right">Rivals&apos; EO</th>
                        <th className="px-2 py-2 text-right">You</th>
                        <th className="px-2 py-2 text-right">Swing</th>
                      </tr>
                    </thead>
                    <tbody>
                      {swingRows.map((r) => (
                        <tr key={r.player.playerCode} className="border-b border-border/60">
                          <td className="px-2 py-1.5 text-left"><Link href={`/players/${r.player.playerCode}`} className="font-medium hover:underline">{r.player.player}</Link> <span className="text-xs text-fg-subtle">{r.player.team}</span></td>
                          <td className="px-2 py-1.5 text-right tabular-nums">{Math.round(r.eo)}%</td>
                          <td className="px-2 py-1.5 text-right tabular-nums">{r.benched ? "Bench" : r.mine === 0 ? "-" : r.mine === 1 ? "XI" : r.mine === 2 ? "C" : "TC"}</td>
                          <td className={`px-2 py-1.5 text-right font-semibold tabular-nums ${r.net > 0 ? "text-good" : "text-critical"}`}>{r.net > 0 ? "+" : "−"}{Math.abs(r.net).toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          )}

          <SectionHeader title="Standings" hint="Tap a column to sort" />
          <LeagueStandingsTable rows={standings} teamId={teamId} />
        </>
      )}
    </main>
  );
}
