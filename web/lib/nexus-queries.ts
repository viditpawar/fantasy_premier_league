import type { SupabaseClient } from "@supabase/supabase-js";
import { getPlayers } from "./queries";
import type { PlayerSeasonRow } from "./types";
import { afterAvailability, briefForDeadline, combineClaims, currentBrief, type CaptaincyStep, type LedgerSource, type NewsClaim, type NewsVerdict, type OutlookRow, type ScoredPrediction } from "./nexus";

/** Supabase returns NUMERIC columns as numbers or strings depending on size; read both. */
const num = (value: unknown): number | null => (value == null || value === "" ? null : Number(value));

/** Every row of a query, page by page (the API returns at most 1,000 at a time). */
async function allRows<T>(fetch: (from: number, to: number) => PromiseLike<{ data: T[] | null; error: unknown }>, page = 1000): Promise<T[]> {
  const rows: T[] = [];
  for (let from = 0; ; from += page) {
    const { data, error } = await fetch(from, from + page - 1);
    if (error) throw error;
    rows.push(...(data ?? []));
    if (!data || data.length < page) return rows;
  }
}

export interface LedgerRun {
  source: LedgerSource;
  modelVersion: string | null;
  trainedThrough: number | null;
  generatedAt: string;
  deadlineTime: string;
}

export interface NexusProjection {
  player: PlayerSeasonRow;
  outlook: OutlookRow | null;
  /** Forecasts for the open gameweek after the playing chance. */
  nexus: number | null;
  learned: number | null;
  fplEp: number | null;
  /** Nexus over the next six gameweeks (or fewer near the end of the season). */
  nexusHorizon: number | null;
}

export interface NexusProjections {
  gameweek: number;
  horizon: number[];
  runs: LedgerRun[];
  outlookGameweek: number | null;
  outlookTrainedThrough: number | null;
  outlookGeneratedAt: string | null;
  rows: NexusProjection[];
}

/** The open deadline's ledger forecasts from every source, with the simulated outlook. */
export async function getNexusProjections(sb: SupabaseClient, season: string, squadCodes: Set<number>): Promise<NexusProjections | null> {
  const { data: runs, error } = await sb.from("ledger_runs")
    .select("deadline_gw, source, model_version, trained_through, generated_at, deadline_time")
    .eq("season", season).order("deadline_gw", { ascending: false }).limit(12);
  if (error || !runs?.length) return null;
  const gameweek = runs[0].deadline_gw as number;
  const current = runs.filter((run) => run.deadline_gw === gameweek);
  const horizon = Array.from({ length: Math.min(6, 39 - gameweek) }, (_, i) => gameweek + i);
  const sources = new Set(current.map((run) => run.source as string));

  const ledger = (source: string, week: number) => sources.has(source)
    ? allRows<{ player_code: number; predicted_points: unknown; availability: unknown }>((from, to) => sb.from("ledger_predictions")
      .select("player_code, predicted_points, availability")
      .eq("season", season).eq("deadline_gw", gameweek).eq("source", source).eq("gameweek", week)
      .order("player_code").range(from, to))
    : Promise.resolve([]);
  const [players, outlook, learned, fplEp, ...nexusWeeks] = await Promise.all([
    getPlayers(sb, season, squadCodes),
    allRows<Record<string, unknown>>((from, to) => sb.from("nexus_outlook")
      .select("player_code, gameweek, trained_through, generated_at, mean, p10, p50, p90, blank, haul, availability, fixture")
      .eq("season", season).order("player_code").range(from, to)).catch(() => []),
    ledger("learned", gameweek),
    ledger("fpl-ep", gameweek),
    ...horizon.map((week) => ledger("nexus", week)),
  ]);

  const forecast = (rows: { player_code: number; predicted_points: unknown; availability: unknown }[]) =>
    new Map(rows.map((row) => [row.player_code, afterAvailability(num(row.predicted_points), num(row.availability))]));
  const learnedBy = forecast(learned), fplBy = forecast(fplEp);
  const nexusBy = nexusWeeks.map(forecast);
  const outlookBy = new Map<number, OutlookRow>(outlook.map((row) => [row.player_code as number, {
    playerCode: row.player_code as number, gameweek: row.gameweek as number,
    mean: num(row.mean) ?? 0, p10: num(row.p10) ?? 0, p50: num(row.p50) ?? 0, p90: num(row.p90) ?? 0,
    blank: num(row.blank) ?? 0, haul: num(row.haul) ?? 0, availability: num(row.availability), fixture: (row.fixture as string) ?? null,
  }]));
  const first = outlook[0];

  const rows = players.map((player) => {
    const weeks = nexusBy.map((byCode) => byCode.get(player.playerCode));
    const known = weeks.filter((value): value is number => value != null);
    return {
      player,
      outlook: outlookBy.get(player.playerCode) ?? null,
      nexus: weeks[0] ?? null,
      learned: learnedBy.get(player.playerCode) ?? null,
      fplEp: fplBy.get(player.playerCode) ?? null,
      nexusHorizon: known.length ? known.reduce((sum, value) => sum + value, 0) : null,
    };
  }).filter((row) => row.nexus != null || row.outlook != null);

  return {
    gameweek, horizon, rows,
    runs: current.map((run) => ({
      source: run.source as LedgerSource, modelVersion: run.model_version, trainedThrough: run.trained_through,
      generatedAt: run.generated_at, deadlineTime: run.deadline_time,
    })),
    outlookGameweek: (first?.gameweek as number) ?? null,
    outlookTrainedThrough: (first?.trained_through as number) ?? null,
    outlookGeneratedAt: (first?.generated_at as string) ?? null,
  };
}

export interface MatchOdds {
  fixtureId: number;
  oddsSnapshotId: number | null;
  gameweek: number;
  kickoff: string | null;
  home: { id: number; name: string; short: string; code: number };
  away: { id: number; name: string; short: string; code: number };
  homeGoals: number;
  awayGoals: number;
  pHome: number;
  pDraw: number;
  pAway: number;
  homeCleanSheet: number;
  awayCleanSheet: number;
  score: { home: number; away: number } | null;
}

/** The match model's latest forecasts, grouped by gameweek. */
export async function getMatchOdds(sb: SupabaseClient, season: string): Promise<{ deadlineGw: number; model: string; generatedAt: string; weeks: Map<number, MatchOdds[]> } | null> {
  const { data: latest } = await sb.from("match_forecasts").select("deadline_gw, model, generated_at")
    .eq("season", season).order("deadline_gw", { ascending: false }).order("generated_at", { ascending: false }).limit(1).maybeSingle();
  if (!latest) return null;
  const [{ data: forecasts }, { data: teams }] = await Promise.all([
    sb.from("match_forecasts").select("fixture_id, odds_snapshot_id, gameweek, home_goals, away_goals, p_home, p_draw, p_away, home_clean_sheet, away_clean_sheet")
      .eq("season", season).eq("deadline_gw", latest.deadline_gw).eq("model", latest.model).order("gameweek"),
    sb.from("teams").select("id, name, short_name, code").eq("season", season),
  ]);
  const ids = (forecasts ?? []).map((row) => row.fixture_id);
  const { data: fixtures } = ids.length
    ? await sb.from("fixtures").select("id, team_h, team_a, kickoff_time, finished, team_h_score, team_a_score").eq("season", season).in("id", ids)
    : { data: [] };
  const teamBy = new Map((teams ?? []).map((team) => [team.id, { id: team.id, name: team.name, short: team.short_name, code: team.code ?? 0 }]));
  const fixtureBy = new Map((fixtures ?? []).map((fixture) => [fixture.id, fixture]));
  const weeks = new Map<number, MatchOdds[]>();
  for (const row of forecasts ?? []) {
    const fixture = fixtureBy.get(row.fixture_id);
    const home = fixture && teamBy.get(fixture.team_h), away = fixture && teamBy.get(fixture.team_a);
    if (!fixture || !home || !away) continue;
    const odds: MatchOdds = {
      fixtureId: row.fixture_id, oddsSnapshotId: num(row.odds_snapshot_id), gameweek: row.gameweek, kickoff: fixture.kickoff_time, home, away,
      homeGoals: num(row.home_goals) ?? 0, awayGoals: num(row.away_goals) ?? 0,
      pHome: num(row.p_home) ?? 0, pDraw: num(row.p_draw) ?? 0, pAway: num(row.p_away) ?? 0,
      homeCleanSheet: num(row.home_clean_sheet) ?? 0, awayCleanSheet: num(row.away_clean_sheet) ?? 0,
      score: fixture.finished && fixture.team_h_score != null && fixture.team_a_score != null ? { home: fixture.team_h_score, away: fixture.team_a_score } : null,
    };
    weeks.set(row.gameweek, [...(weeks.get(row.gameweek) ?? []), odds]);
  }
  for (const list of weeks.values()) list.sort((a, b) => (a.kickoff ?? "").localeCompare(b.kickoff ?? "") || a.fixtureId - b.fixtureId);
  return { deadlineGw: latest.deadline_gw, model: latest.model, generatedAt: latest.generated_at, weeks };
}

export interface LedgerAccuracy {
  scoredWeeks: number[];
  predictions: ScoredPrediction[];
  matches: Array<{ gameweek: number; pHome: number; pDraw: number; pAway: number; homeGoals: number; awayGoals: number; result: "H" | "D" | "A" }>;
  firstLedgerWeek: number | null;
}

/**
 * Each finished gameweek's last forecast before its deadline, from every
 * source, against the points scored. Only gameweeks recorded in the ledger
 * count, so nothing here was fitted after the fact.
 */
export async function getLedgerAccuracy(sb: SupabaseClient, season: string): Promise<LedgerAccuracy> {
  const [{ data: runs }, { data: finished }] = await Promise.all([
    sb.from("ledger_runs").select("deadline_gw, source").eq("season", season),
    sb.from("gameweeks").select("id").eq("season", season).eq("finished", true),
  ]);
  const done = new Set((finished ?? []).map((row) => row.id as number));
  const recorded = [...new Set((runs ?? []).map((run) => run.deadline_gw as number))].sort((a, b) => a - b);
  const scoredWeeks = recorded.filter((week) => done.has(week));
  const predictions: ScoredPrediction[] = [];
  const matches: LedgerAccuracy["matches"] = [];
  for (const week of scoredWeeks) {
    const sources = (runs ?? []).filter((run) => run.deadline_gw === week).map((run) => run.source as string);
    const [actualRows, fixtureRows, forecastRows, ...ledgers] = await Promise.all([
      allRows<{ player_code: number; total_points: number }>((from, to) => sb.from("player_gameweek_stats")
        .select("player_code, total_points").eq("season", season).eq("gameweek", week).order("player_code").range(from, to)),
      sb.from("fixtures").select("id, team_h_score, team_a_score, finished").eq("season", season).eq("gameweek", week),
      sb.from("match_forecasts").select("fixture_id, p_home, p_draw, p_away, home_goals, away_goals").eq("season", season).eq("deadline_gw", week).eq("gameweek", week),
      ...sources.map((source) => allRows<{ player_code: number; predicted_points: unknown; availability: unknown }>((from, to) => sb.from("ledger_predictions")
        .select("player_code, predicted_points, availability").eq("season", season).eq("deadline_gw", week).eq("source", source).eq("gameweek", week)
        .order("player_code").range(from, to))),
    ]);
    const actual = new Map<number, number>();
    for (const row of actualRows) actual.set(row.player_code, (actual.get(row.player_code) ?? 0) + (row.total_points ?? 0));
    sources.forEach((source, i) => {
      for (const row of ledgers[i]) {
        const predicted = afterAvailability(num(row.predicted_points), num(row.availability));
        if (predicted == null) continue;
        predictions.push({ source, gameweek: week, playerCode: row.player_code, predicted, actual: actual.get(row.player_code) ?? 0 });
      }
    });
    const results = new Map((fixtureRows.data ?? []).filter((f) => f.finished && f.team_h_score != null).map((f) => [f.id, f]));
    for (const row of forecastRows.data ?? []) {
      const fixture = results.get(row.fixture_id);
      if (!fixture) continue;
      const result = fixture.team_h_score > fixture.team_a_score ? "H" : fixture.team_h_score < fixture.team_a_score ? "A" : "D";
      matches.push({ gameweek: week, pHome: num(row.p_home) ?? 0, pDraw: num(row.p_draw) ?? 0, pAway: num(row.p_away) ?? 0,
        homeGoals: num(row.home_goals) ?? 0, awayGoals: num(row.away_goals) ?? 0, result });
    }
  }
  return { scoredWeeks, predictions, matches, firstLedgerWeek: recorded[0] ?? null };
}

/** The simulated outlook's best few players, for the overview page. */
export async function getNexusTopPicks(sb: SupabaseClient, season: string, limit = 4) {
  const { data: outlook } = await sb.from("nexus_outlook").select("player_code, gameweek, mean, haul")
    .eq("season", season).order("mean", { ascending: false }).limit(limit);
  if (!outlook?.length) return null;
  const { data: players } = await sb.from("v_player_season").select("player_code, web_name, team_short_name")
    .eq("season", season).in("player_code", outlook.map((row) => row.player_code));
  const names = new Map((players ?? []).map((player) => [player.player_code, player]));
  return {
    gameweek: outlook[0].gameweek as number,
    picks: outlook.map((row) => ({
      playerCode: row.player_code as number, mean: num(row.mean) ?? 0, haul: num(row.haul) ?? 0,
      name: names.get(row.player_code)?.web_name ?? "Player", team: names.get(row.player_code)?.team_short_name ?? "",
    })),
  };
}

export interface XiOutlook { playerCode: number; mean: number; p10: number; p90: number; blank: number; haul: number; fixture: string | null }

/** Simulated ranges for a brief's starters; empty when the simulation is for another gameweek. */
export async function getXiOutlook(sb: SupabaseClient, season: string, gameweek: number, codes: number[]): Promise<XiOutlook[]> {
  if (!codes.length) return [];
  const { data } = await sb.from("nexus_outlook").select("player_code, mean, p10, p90, blank, haul, fixture")
    .eq("season", season).eq("gameweek", gameweek).in("player_code", codes);
  return (data ?? []).map((row) => ({
    playerCode: row.player_code as number, mean: num(row.mean) ?? 0, p10: num(row.p10) ?? 0, p90: num(row.p90) ?? 0,
    blank: num(row.blank) ?? 0, haul: num(row.haul) ?? 0, fixture: (row.fixture as string) ?? null,
  }));
}

// --- Gameweek brief ----------------------------------------------------------------------------------------

export interface BriefPlayer {
  player_id: number;
  player_code: number | null;
  player: string;
  team: string | null;
  position: string | null;
  predicted: number | null;
  status: string | null;
  chance: number | null;
}

export interface BriefStep {
  status: string;
  summary: string;
  flags?: string[];
  failures?: string[];
  warnings?: string[];
  [key: string]: unknown;
}

interface BriefMove { player_out: string; player_in: string }
interface BriefOption {
  kind: string;
  transfers: number;
  horizon_gain?: number;
  next_gameweek_gain?: number;
  moves: BriefMove[];
}

export interface ChampionStep extends BriefStep {
  model_pick?: BriefOption;
  decision_reason?: string | null;
  action?: string;
  moves?: BriefMove[];
  horizon?: number;
  horizon_gain?: number;
  next_gameweek_gain?: number;
  bank_after?: number | null;
  free_transfers_after?: number | null;
  formation?: string;
  starters?: BriefPlayer[];
  bench?: BriefPlayer[];
  captain?: BriefPlayer | null;
  vice_captain?: BriefPlayer | null;
  captain_note?: string;
  close_calls?: Array<{ starter: string; reserve: string; gap: number }>;
  chips?: Record<string, string>;
  roll?: BriefOption | null;
  alternatives?: BriefOption[];
}

export interface ReviewedPlan {
  title: string;
  summary: string;
  facts: [string, string][];
  notes: string[];
  tables: { title: string; columns: string[]; rows: string[][] }[];
  sources: [string, string][];
}

export interface Brief {
  reviewed_plan?: ReviewedPlan;
  generated_at: string;
  status: string;
  season: string;
  gameweek: number;
  deadline: string;
  headline: string;
  readiness?: "READY" | "CHECK FIRST" | "NOT READY";
  state_verified: boolean;
  free_transfers_confirmed: boolean | null;
  strategy?: string;
  to_check?: string[];
  steps: Record<string, BriefStep> & { champion?: ChampionStep; captaincy?: BriefStep & CaptaincyStep };
  critique?: { model: string; text: string } | null;
  debate?: { against: { model: string; text: string } | null; for: { model: string; text: string } | null } | null;
}

/** The latest saved gameweek brief, with earlier briefs for the same gameweek. */
export async function getLatestBrief(sb: SupabaseClient, season: string): Promise<{ brief: Brief; stale: boolean; ageHours: number; championModel: string | null; history: Array<{ generatedAt: string; status: string; headline: string }> } | null> {
  const now = new Date();
  const { data: open, error: deadlineError } = await sb.from("gameweeks").select("id, deadline_time")
    .eq("season", season).gt("deadline_time", now.toISOString()).order("deadline_time").limit(1).maybeSingle();
  if (deadlineError || !open) return null;
  const { data: latest, error } = await sb.from("gameweek_briefs").select("gameweek, generated_at, status, champion_model, headline, brief")
    .eq("season", season).eq("gameweek", open.id).lte("generated_at", now.toISOString())
    .order("recorded_at", { ascending: false, nullsFirst: false })
    .order("generated_at", { ascending: false }).limit(1).maybeSingle();
  if (error || !latest) return null;
  const brief = latest.brief as Brief;
  if (!briefForDeadline(brief, open.deadline_time, now.getTime())) return null;
  const stale = !currentBrief(brief, open.deadline_time, now.getTime());
  const { data: history } = await sb.from("gameweek_briefs").select("generated_at, status, headline")
    .eq("season", season).eq("gameweek", latest.gameweek).order("generated_at", { ascending: false }).limit(12);
  return {
    brief,
    stale,
    ageHours: Math.floor((now.getTime() - Date.parse(brief.generated_at)) / 3_600_000),
    championModel: latest.champion_model,
    history: (history ?? []).map((row) => ({ generatedAt: row.generated_at, status: row.status, headline: row.headline })),
  };
}

type Scenario = { free_hit: number | null; policy: "roll" | "transfer"; expected_net: number; solver_status: string };
type Comparison = {
  rows: Scenario[]; moves: string; horizon: number; confirmed: boolean; free_transfers: number;
  missing: unknown[]; summary: string;
};

export async function getTransferOutlook(sb: SupabaseClient, season: string, brief?: Brief) {
  const now = Date.now();
  const { data: open } = await sb.from("gameweeks").select("id, deadline_time").eq("season", season)
    .gt("deadline_time", new Date(now).toISOString()).order("deadline_time").limit(1).maybeSingle();
  if (!open) return null;
  const { data } = await sb.from("web_transfer_previews").select("comparison, deadline, generated_at")
    .eq("season", season).eq("gameweek", open.id).maybeSingle();
  const preview = data && briefForDeadline(data, open.deadline_time, now) ? data : null;
  const reviewed = brief?.steps.transfer_policy as Comparison | undefined;
  const useBrief = brief && reviewed?.rows?.length && brief.status !== "blocked" &&
    briefForDeadline(brief, open.deadline_time, now) &&
    (!preview || currentBrief(brief, open.deadline_time, now) || Date.parse(brief.generated_at) >= Date.parse(preview.generated_at));
  const comparison: Comparison | undefined = useBrief ? reviewed : preview?.comparison;
  const stamp = useBrief ? brief : preview;
  return { open, comparison, stamp, useBrief, stale: stamp ? !currentBrief(stamp, open.deadline_time, now) : true };
}

// --- Start chances -----------------------------------------------------------------------------------------

export interface StartChance {
  player: PlayerSeasonRow;
  pStart: number;
  pSub: number;
  pNone: number;
  p60Start: number;
  minutesStart: number;
  expectedMinutes: number;
}

/** The start model's chances for the open gameweek. */
export async function getStartChances(sb: SupabaseClient, season: string, squadCodes: Set<number>): Promise<{ gameweek: number; model: string; generatedAt: string; rows: StartChance[] } | null> {
  const { data: latest } = await sb.from("nexus_minutes").select("gameweek, model, generated_at")
    .eq("season", season).order("gameweek", { ascending: false }).order("generated_at", { ascending: false }).limit(1).maybeSingle();
  if (!latest) return null;
  const [rows, players] = await Promise.all([
    allRows<Record<string, unknown>>((from, to) => sb.from("nexus_minutes")
      .select("player_code, p_start, p_sub, p_none, p60_start, minutes_start, expected_minutes")
      .eq("season", season).eq("gameweek", latest.gameweek).order("player_code").range(from, to)),
    getPlayers(sb, season, squadCodes),
  ]);
  const byCode = new Map(players.map((player) => [player.playerCode, player]));
  return {
    gameweek: latest.gameweek, model: latest.model, generatedAt: latest.generated_at,
    rows: rows.flatMap((row) => {
      const player = byCode.get(row.player_code as number);
      return player ? [{
        player, pStart: num(row.p_start) ?? 0, pSub: num(row.p_sub) ?? 0, pNone: num(row.p_none) ?? 0,
        p60Start: num(row.p60_start) ?? 0, minutesStart: num(row.minutes_start) ?? 0, expectedMinutes: num(row.expected_minutes) ?? 0,
      }] : [];
    }),
  };
}

// --- Price changes -------------------------------------------------------------------------------------------

export interface PriceChance {
  player: PlayerSeasonRow;
  pRise: number;
  pFall: number;
  pNone: number;
  netTransfers: number | null;
}

/** The weekly price model's chances for the week after the open deadline (information only). */
export async function getPriceOutlook(sb: SupabaseClient, season: string, squadCodes: Set<number>): Promise<{ gameweek: number; model: string; computedAt: string; rows: PriceChance[] } | null> {
  const { data: latest } = await sb.from("price_outlook").select("gameweek, model, computed_at")
    .eq("season", season).order("gameweek", { ascending: false }).order("computed_at", { ascending: false }).limit(1).maybeSingle();
  if (!latest) return null;
  const [rows, players] = await Promise.all([
    allRows<Record<string, unknown>>((from, to) => sb.from("price_outlook")
      .select("player_code, p_rise, p_fall, p_none, net_transfers")
      .eq("season", season).eq("gameweek", latest.gameweek).order("player_code").range(from, to)),
    getPlayers(sb, season, squadCodes),
  ]);
  const byCode = new Map(players.map((player) => [player.playerCode, player]));
  return {
    gameweek: latest.gameweek, model: latest.model, computedAt: latest.computed_at,
    rows: rows.flatMap((row) => {
      const player = byCode.get(row.player_code as number);
      return player ? [{ player, pRise: num(row.p_rise) ?? 0, pFall: num(row.p_fall) ?? 0, pNone: num(row.p_none) ?? 0, netTransfers: num(row.net_transfers) }] : [];
    }),
  };
}

// --- Club rotation -------------------------------------------------------------------------------------------

export interface ClubRotation {
  team: string;
  teamCode: number;
  matches: number;
  changesPerMatch: number | null;
  changesRecent: number | null;
  playersStarted: number | null;
  earlyOffShare: number | null;
  subsPerMatch: number | null;
  computedAt: string;
  /** The current coach as football-data.org names him (recorded from 6 Dec 2026); null before the first record. */
  coach: string | null;
  /** When a different coach was recorded before him: the window his arrival lies in, and his figures since. */
  regime: { after: string; by: string; matches: number; changesPerMatch: number | null; earlyOffShare: number | null; subsPerMatch: number | null; ambiguous: number } | null;
}

/** Each club's line-up changes and substitution habits this season (descriptive, from finished league matches). */
export async function getClubRotation(sb: SupabaseClient, season: string): Promise<ClubRotation[]> {
  const [{ data: rows }, { data: teams }] = await Promise.all([
    sb.from("club_rotation").select("team_id, matches, changes_per_match, changes_recent, players_started, early_off_share, subs_per_match, computed_at, coach, coach_change_after, coach_change_by, regime_matches, regime_changes_per_match, regime_early_off_share, regime_subs_per_match, ambiguous_matches").eq("season", season),
    sb.from("teams").select("id, short_name, code").eq("season", season),
  ]);
  const byId = new Map((teams ?? []).map((team) => [team.id as number, team]));
  return (rows ?? []).flatMap((row) => {
    const team = byId.get(row.team_id as number);
    return team ? [{
      team: team.short_name as string, teamCode: team.code as number, matches: row.matches as number,
      changesPerMatch: num(row.changes_per_match), changesRecent: num(row.changes_recent), playersStarted: num(row.players_started),
      earlyOffShare: num(row.early_off_share), subsPerMatch: num(row.subs_per_match), computedAt: row.computed_at as string,
      coach: (row.coach as string | null) ?? null,
      regime: row.coach_change_by ? {
        after: row.coach_change_after as string, by: row.coach_change_by as string, matches: (row.regime_matches as number | null) ?? 0,
        changesPerMatch: num(row.regime_changes_per_match), earlyOffShare: num(row.regime_early_off_share),
        subsPerMatch: num(row.regime_subs_per_match), ambiguous: (row.ambiguous_matches as number | null) ?? 0,
      } : null,
    }] : [];
  }).sort((a, b) => (b.changesPerMatch ?? 0) - (a.changesPerMatch ?? 0));
}

// --- Player profiles: similar players and unusual finishing ----------------------------------------------------

export interface PlayerProfile {
  player: PlayerSeasonRow;
  groupId: number | null;
  groupLabel: string | null;
  similar: PlayerSeasonRow[];
  goals: number;
  expectedGoals: number | null;
  goalsTail: number | null;
  goalsFlag: "above" | "below" | null;
  assists: number;
  expectedAssists: number | null;
  assistsTail: number | null;
  assistsFlag: "above" | "below" | null;
}

export interface ClubFinishing {
  team: string;
  teamCode: number;
  matches: number;
  goalsFor: number;
  xgFor: number;
  forTail: number | null;
  forFlag: "above" | "below" | null;
  goalsAgainst: number;
  xgAgainst: number;
  againstTail: number | null;
  againstFlag: "above" | "below" | null;
}

export interface AnalysisCheck { passed: boolean; detail: Record<string, unknown> | null; computedAt: string }

const flagOf = (value: unknown) => (value === "above" || value === "below" ? value : null);

function toProfile(row: Record<string, unknown>, byCode: Map<number, PlayerSeasonRow>): PlayerProfile | null {
  const player = byCode.get(row.player_code as number);
  if (!player) return null;
  const similar = ((row.similar_codes as number[] | null) ?? []).flatMap((code) => byCode.get(code) ?? []);
  return {
    player, groupId: (row.group_id as number | null) ?? null, groupLabel: (row.group_label as string | null) ?? null, similar,
    goals: Number(row.goals ?? 0), expectedGoals: num(row.expected_goals), goalsTail: num(row.goals_tail), goalsFlag: flagOf(row.goals_flag),
    assists: Number(row.assists ?? 0), expectedAssists: num(row.expected_assists), assistsTail: num(row.assists_tail), assistsFlag: flagOf(row.assists_flag),
  };
}

const PROFILE_COLUMNS = "player_code, group_id, group_label, similar_codes, goals, expected_goals, goals_tail, goals_flag, assists, expected_assists, assists_tail, assists_flag, computed_at";

/** Every profiled player, every club's finishing and the verdicts of the fixed historical checks. */
export async function getProfiles(sb: SupabaseClient, season: string, squadCodes: Set<number>): Promise<{
  profiles: PlayerProfile[]; clubs: ClubFinishing[]; checks: Record<string, AnalysisCheck>; computedAt: string | null;
}> {
  const [rows, players, { data: clubs }, { data: teams }, { data: checks }] = await Promise.all([
    allRows<Record<string, unknown>>((from, to) => sb.from("player_profiles").select(PROFILE_COLUMNS).eq("season", season).order("player_code").range(from, to)),
    getPlayers(sb, season, squadCodes),
    sb.from("club_finishing").select("team_id, matches, goals_for, xg_for, for_tail, for_flag, goals_against, xg_against, against_tail, against_flag").eq("season", season),
    sb.from("teams").select("id, short_name, code").eq("season", season),
    sb.from("analysis_checks").select("name, passed, detail, computed_at"),
  ]);
  const byCode = new Map(players.map((player) => [player.playerCode, player]));
  const byTeam = new Map((teams ?? []).map((team) => [team.id as number, team]));
  return {
    profiles: rows.flatMap((row) => toProfile(row, byCode) ?? []),
    clubs: (clubs ?? []).flatMap((row) => {
      const team = byTeam.get(row.team_id as number);
      return team ? [{
        team: team.short_name as string, teamCode: team.code as number, matches: row.matches as number,
        goalsFor: Number(row.goals_for ?? 0), xgFor: num(row.xg_for) ?? 0, forTail: num(row.for_tail), forFlag: flagOf(row.for_flag),
        goalsAgainst: Number(row.goals_against ?? 0), xgAgainst: num(row.xg_against) ?? 0, againstTail: num(row.against_tail), againstFlag: flagOf(row.against_flag),
      }] : [];
    }),
    checks: Object.fromEntries((checks ?? []).map((row) => [row.name as string, { passed: Boolean(row.passed), detail: (row.detail as Record<string, unknown> | null) ?? null, computedAt: row.computed_at as string }])),
    computedAt: (rows[0]?.computed_at as string | undefined) ?? null,
  };
}

/** One player's profile (similar players resolved), or null when he has none. */
export async function getPlayerProfile(sb: SupabaseClient, season: string, playerCode: number): Promise<PlayerProfile | null> {
  const [{ data: row }, players] = await Promise.all([
    sb.from("player_profiles").select(PROFILE_COLUMNS).eq("season", season).eq("player_code", playerCode).maybeSingle(),
    getPlayers(sb, season),
  ]);
  return row ? toProfile(row as Record<string, unknown>, new Map(players.map((player) => [player.playerCode, player]))) : null;
}

// --- Mini-league rivals ------------------------------------------------------------------------------------------

export interface RivalSwing {
  player: PlayerSeasonRow;
  eo: number;
  owned: number;
  captained: number;
  mine: number;
  /** In your 15 but on the bench (multiplier 0). */
  benched: boolean;
  /** Your multiplier minus the rivals' average, in points per point he scores. */
  net: number;
}

/** Rivals' effective ownership in one league for the latest stored gameweek, against your own picks. */
export async function getRivalSwings(sb: SupabaseClient, season: string, leagueId: number, teamId: number): Promise<{
  gameweek: number; rivals: number; rows: RivalSwing[]; computedAt: string;
} | null> {
  const { data: latest } = await sb.from("league_rival_eo").select("gameweek, rivals, computed_at")
    .eq("season", season).eq("league_id", leagueId).order("gameweek", { ascending: false }).limit(1).maybeSingle();
  if (!latest) return null;
  const [{ data: rows }, { data: picks }, players] = await Promise.all([
    sb.from("league_rival_eo").select("player_code, eo, owned, captained").eq("season", season).eq("league_id", leagueId).eq("gameweek", latest.gameweek),
    // manager_picks keys players by FPL id (its player_code column is not filled).
    sb.from("manager_picks").select("player_id, multiplier").eq("team_id", teamId).eq("season", season).eq("gameweek", latest.gameweek),
    getPlayers(sb, season),
  ]);
  const byCode = new Map(players.map((player) => [player.playerCode, player]));
  const codeById = new Map(players.map((player) => [player.playerId, player.playerCode]));
  const mine = new Map((picks ?? []).flatMap((pick) => {
    const code = codeById.get(pick.player_id as number);
    return code == null ? [] : [[code, Number(pick.multiplier ?? 0)] as [number, number]];
  }));
  const codes = new Set([...(rows ?? []).map((row) => row.player_code as number), ...mine.keys()]);
  const eoByCode = new Map((rows ?? []).map((row) => [row.player_code as number, row]));
  return {
    gameweek: latest.gameweek, rivals: latest.rivals, computedAt: latest.computed_at,
    rows: [...codes].flatMap((code) => {
      const player = byCode.get(code);
      if (!player) return [];
      const row = eoByCode.get(code);
      const eo = num(row?.eo) ?? 0;
      const own = mine.get(code) ?? 0;
      return [{ player, eo, owned: num(row?.owned) ?? 0, captained: num(row?.captained) ?? 0, mine: own,
        benched: mine.has(code) && own === 0, net: own - eo / 100 }];
    }),
  };
}

// --- Experiment log ---------------------------------------------------------------------------------------------

export interface ExperimentEntry { id: number; runOn: string; name: string; tunedOn: string | null; result: string; decision: string; commit: string | null }

/** The append-only experiment log, newest first. */
export async function getExperimentLog(sb: SupabaseClient, limit = 60): Promise<ExperimentEntry[]> {
  const { data } = await sb.from("experiment_log").select("id, run_on, name, tuned_on, result, decision, commit_sha")
    .order("run_on", { ascending: false }).order("id", { ascending: false }).limit(limit);
  return (data ?? []).map((row) => ({
    id: row.id as number, runOn: row.run_on as string, name: row.name as string, tunedOn: (row.tuned_on as string | null) ?? null,
    result: row.result as string, decision: row.decision as string, commit: (row.commit_sha as string | null) ?? null,
  }));
}

// --- News ----------------------------------------------------------------------------------------------------

export interface NewsHeadline {
  id: number;
  source: string;
  title: string;
  url: string;
  publishedAt: string | null;
  players: PlayerSeasonRow[];
}

export interface PlayerNews {
  player: PlayerSeasonRow;
  kind: string;
  verdict: NewsVerdict;
}

/** Stored headlines and combined availability signals from the last `days` days. */
export async function getNews(sb: SupabaseClient, season: string, squadCodes: Set<number>, days = 4): Promise<{ headlines: NewsHeadline[]; signals: PlayerNews[]; collectedAt: string | null; items: number }> {
  const since = new Date(Date.now() - days * 86_400_000).toISOString();
  const [items, players, { data: last }] = await Promise.all([
    allRows<Record<string, unknown>>((from, to) => sb.from("news_items")
      .select("id, source, credibility, url, title, title_key, published_at, retrieved_at, player_codes")
      .eq("season", season).or(`published_at.gte.${since},and(published_at.is.null,retrieved_at.gte.${since})`)
      .order("id").range(from, to)),
    getPlayers(sb, season, squadCodes),
    sb.from("news_items").select("retrieved_at").eq("season", season).order("retrieved_at", { ascending: false }).limit(1).maybeSingle(),
  ]);
  const byCode = new Map(players.map((player) => [player.playerCode, player]));
  const itemBy = new Map(items.map((item) => [item.id as number, item]));
  const ids = [...itemBy.keys()];
  const signalRows: Record<string, unknown>[] = [];
  for (let start = 0; start < ids.length; start += 150) {
    const { data } = await sb.from("news_signals").select("item_id, player_code, kind, status, expected_return, confirmed, quote")
      .eq("season", season).in("item_id", ids.slice(start, start + 150));
    signalRows.push(...(data ?? []));
  }
  const groups = new Map<string, { code: number; kind: string; claims: NewsClaim[] }>();
  for (const row of signalRows) {
    const item = itemBy.get(row.item_id as number);
    if (!item) continue;
    const key = `${row.player_code}|${row.kind}`;
    const group = groups.get(key) ?? { code: row.player_code as number, kind: row.kind as string, claims: [] };
    group.claims.push({
      source: item.source as string, status: row.status as string, credibility: num(item.credibility) ?? 0.5,
      confirmed: Boolean(row.confirmed), titleKey: item.title_key as string,
      publishedAt: (item.published_at as string) ?? (item.retrieved_at as string) ?? null,
      expectedReturn: (row.expected_return as string) ?? null, url: item.url as string, quote: row.quote as string, title: item.title as string,
    });
    groups.set(key, group);
  }
  const signals = [...groups.values()].flatMap((group) => {
    const player = byCode.get(group.code);
    const verdict = combineClaims(group.claims);
    return player && verdict ? [{ player, kind: group.kind, verdict }] : [];
  });
  const headlines = items.filter((item) => item.source !== "fpl")
    .sort((a, b) => String(b.published_at ?? b.retrieved_at).localeCompare(String(a.published_at ?? a.retrieved_at)))
    .map((item) => ({
      id: item.id as number, source: item.source as string, title: item.title as string, url: item.url as string,
      publishedAt: (item.published_at as string) ?? null,
      players: ((item.player_codes as number[]) ?? []).flatMap((code) => byCode.get(code) ?? []),
    }));
  return { headlines, signals, collectedAt: last?.retrieved_at ?? null, items: items.length };
}

// --- Bookmaker odds ------------------------------------------------------------------------------------------

export interface MarketOdds {
  pHome: number;
  pDraw: number;
  pAway: number;
  pOver: number;
  homeGoals: number;
  awayGoals: number;
  collectedAt: string;
}

/** Bookmaker probabilities from the exact observations used in these forecasts. */
export async function getMarketOdds(sb: SupabaseClient, season: string, snapshotIds: number[]): Promise<Map<number, MarketOdds>> {
  if (!snapshotIds.length) return new Map();
  const { data } = await sb.from("odds_snapshots").select("fixture_id, p_home, p_draw, p_away, p_over_2_5, home_goals, away_goals, retrieved_at")
    .eq("season", season).in("snapshot_id", snapshotIds).eq("time_basis", "observed");
  return new Map((data ?? []).map((row) => [row.fixture_id as number, {
    pHome: num(row.p_home) ?? 0, pDraw: num(row.p_draw) ?? 0, pAway: num(row.p_away) ?? 0, pOver: num(row.p_over_2_5) ?? 0,
    homeGoals: num(row.home_goals) ?? 0, awayGoals: num(row.away_goals) ?? 0, collectedAt: row.retrieved_at as string,
  }]));
}

// --- Forecast explanations -------------------------------------------------------------------------------

export interface ExplanationPart { feature: string; label: string; value?: string | number | null; points: number }
export interface PlayerExplanation {
  source: "learned" | "nexus" | "ensemble";
  model: string | null;
  gameweek: number;
  base: number | null;
  prediction: number;
  parts: ExplanationPart[];
  rest: number | null;
  residual: number | null;
}

/** Why the champion and Nexus forecast what they do for one player in the open gameweek. */
export async function getPlayerExplanations(sb: SupabaseClient, season: string, playerCode: number): Promise<PlayerExplanation[]> {
  const { data } = await sb.from("player_explanations").select("gameweek, source, model, base, prediction, parts")
    .eq("season", season).eq("player_code", playerCode).order("gameweek", { ascending: false }).limit(3);
  return (data ?? []).map((row) => ({
    source: row.source, model: row.model, gameweek: row.gameweek, base: num(row.base), prediction: num(row.prediction) ?? 0,
    parts: (row.parts?.parts ?? []) as ExplanationPart[], rest: num(row.parts?.rest), residual: num(row.parts?.residual),
  }));
}

/** The champion's global importance: mean absolute SHAP contribution per input. */
export async function getModelImportance(sb: SupabaseClient, season: string): Promise<{ gameweek: number; model: string | null; trainedThrough: number | null; items: Array<{ feature: string; label: string; mean_abs: number }> } | null> {
  const { data } = await sb.from("model_importance").select("gameweek, model, trained_through, importance")
    .eq("season", season).eq("source", "learned").order("gameweek", { ascending: false }).limit(1).maybeSingle();
  return data ? { gameweek: data.gameweek, model: data.model, trainedThrough: data.trained_through, items: data.importance ?? [] } : null;
}

// --- Monitoring ----------------------------------------------------------------------------------------------

export interface HealthCheck { check: string; status: string; value: number | string | null; threshold: unknown; detail: string | null }

/** The latest health-check run. */
export async function getMonitor(sb: SupabaseClient, season: string): Promise<{ checkedAt: string; status: string; checks: HealthCheck[] } | null> {
  const { data } = await sb.from("monitor_runs").select("checked_at, status, checks")
    .eq("season", season).order("checked_at", { ascending: false }).limit(1).maybeSingle();
  return data ? { checkedAt: data.checked_at, status: data.status, checks: (data.checks ?? []) as HealthCheck[] } : null;
}

export interface DecisionOption {
  kind?: string;
  moves?: string[];
  gross?: number;
  hit_cost?: number | null;
  net?: number | null;
  net_with_actual_captain?: number | null;
}

interface BriefResult {
  status?: string;
  captain?: string;
  captain_points?: number;
  best_captain?: string;
  best_captain_points?: number;
  moves?: BriefMove[];
  autosubs?: string[];
  recommended_net_points?: number | null;
  net_with_actual_captain?: number | null;
  options_before_deadline?: DecisionOption[];
}

export interface DecisionScore {
  gameweek: number;
  /** Only an actionable final pre-deadline brief counts as scored. */
  status: string;
  /** Gross points of the recommended XI (before any transfer cost). */
  recommendedPoints: number | null;
  recommendedNet: number | null;
  recommendedHitCost: number | null;
  hindsightPoints: number | null;
  regret: number | null;
  captainRegret: number | null;
  transferRegret: number | null;
  /** FPL's gameweek points (gross) and the net after the transfer cost. */
  actualPoints: number | null;
  actualNet: number | null;
  details: BriefResult & {
    reason?: string;
    final?: boolean;
    transfer_policy?: { confirmed: boolean; paths: Record<string, { first_week: number | null; four_weeks: number | null }> };
    revisions?: Array<{ generated_at: string; status: string }>;
    last_technically_valid?: { generated_at: string; score: BriefResult } | null;
    actual_lineup?: {
      status: string;
      armband?: string | null;
      hindsight_points?: number;
      hindsight_armband?: string | null;
      hindsight_in?: string[];
      hindsight_out?: string[];
    } | null;
  };
}

/** Each gameweek's final pre-deadline assessment, including excluded conditional calls. */
export async function getDecisionScores(sb: SupabaseClient, season: string): Promise<DecisionScore[]> {
  const { data } = await sb.from("decision_scores")
    .select("gameweek, status, recommended_points, recommended_net_points, recommended_hit_cost, hindsight_points, regret, captain_regret, transfer_regret, actual_points, actual_net_points, details")
    .eq("season", season).order("gameweek", { ascending: false }).limit(38);
  return (data ?? []).map((row) => ({
    gameweek: row.gameweek, status: row.status ?? "scored", recommendedPoints: row.recommended_points,
    recommendedNet: row.recommended_net_points, recommendedHitCost: row.recommended_hit_cost,
    hindsightPoints: row.hindsight_points, regret: row.regret, captainRegret: row.captain_regret,
    transferRegret: row.transfer_regret, actualPoints: row.actual_points, actualNet: row.actual_net_points,
    details: row.details ?? {},
  }));
}
