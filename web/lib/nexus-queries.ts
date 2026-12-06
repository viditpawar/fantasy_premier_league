import type { SupabaseClient } from "@supabase/supabase-js";
import { getPlayers } from "./queries";
import type { PlayerSeasonRow } from "./types";
import { afterAvailability, type LedgerSource, type OutlookRow, type ScoredPrediction } from "./nexus";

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
    sb.from("match_forecasts").select("fixture_id, gameweek, home_goals, away_goals, p_home, p_draw, p_away, home_clean_sheet, away_clean_sheet")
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
      fixtureId: row.fixture_id, gameweek: row.gameweek, kickoff: fixture.kickoff_time, home, away,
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
