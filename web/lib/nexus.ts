/**
 * FPL Nexus helpers for the website: pure functions only (no imports), so the
 * unit tests can load this file on its own.
 */

export type LedgerSource = "nexus" | "ensemble" | "learned" | "fpl-ep";

export const SOURCE_LABELS: Record<LedgerSource, string> = {
  nexus: "Nexus",
  ensemble: "Nexus ensemble",
  learned: "Current model",
  "fpl-ep": "FPL expected points",
};

export const SOURCE_NOTES: Record<LedgerSource, string> = {
  nexus: "nexus-components-v1, in shadow",
  ensemble: "nexus-ensemble-v1: boosted trees over the Nexus components, in shadow",
  learned: "learned-hgb-v3, drives the advice",
  "fpl-ep": "FPL's own forecast, as a baseline",
};

export const POSITIONS = ["GKP", "DEF", "MID", "FWD"] as const;

export interface OutlookRow {
  playerCode: number;
  gameweek: number;
  mean: number;
  p10: number;
  p50: number;
  p90: number;
  blank: number;
  haul: number;
  availability: number | null;
  fixture: string | null;
}

/** A forecast after FPL's playing chance; `availability` null means it is already included. */
export function afterAvailability(points: number | null | undefined, availability: number | null | undefined): number | null {
  if (points == null || Number.isNaN(points)) return null;
  return availability == null ? points : points * availability;
}

/** Percent positions for a 10th-90th percentile bar with a mean tick, on a 0..scale axis. */
export function rangeGeometry(p10: number, mean: number, p90: number, scale: number) {
  const clamp = (value: number) => Math.min(100, Math.max(0, (value / Math.max(scale, 1e-9)) * 100));
  const left = clamp(p10);
  const right = clamp(p90);
  return { left, width: Math.max(right - left, 1.5), marker: clamp(mean) };
}

/** Home, draw and away chances as whole percentages that add up to 100 (largest remainder). */
export function oddsPercents(home: number, draw: number, away: number): [number, number, number] {
  const values = [home, draw, away].map((value) => Math.max(0, value));
  const total = values.reduce((sum, value) => sum + value, 0) || 1;
  const exact = values.map((value) => (value / total) * 100);
  const floors = exact.map(Math.floor);
  let missing = 100 - floors.reduce((sum, value) => sum + value, 0);
  const order = exact.map((value, i) => ({ i, rest: value - floors[i] })).sort((a, b) => b.rest - a.rest || a.i - b.i);
  for (const { i } of order) {
    if (missing <= 0) break;
    floors[i] += 1;
    missing -= 1;
  }
  return [floors[0], floors[1], floors[2]];
}

export interface ScoredPrediction {
  source: string;
  gameweek: number;
  playerCode: number;
  predicted: number;
  actual: number;
}

export interface SourceScore {
  source: string;
  weeks: number;
  players: number;
  mae: number;
  bias: number;
  /** Average actual points of each gameweek's top `top` forecasts. */
  topAverage: number;
}

/** Accuracy per source: mean absolute error, bias, and how the top forecasts actually scored. */
export function scoreSources(rows: ScoredPrediction[], top = 20): SourceScore[] {
  const bySource = new Map<string, ScoredPrediction[]>();
  for (const row of rows) {
    const list = bySource.get(row.source) ?? [];
    list.push(row);
    bySource.set(row.source, list);
  }
  const scores: SourceScore[] = [];
  for (const [source, list] of bySource) {
    const weeks = new Map<number, ScoredPrediction[]>();
    for (const row of list) weeks.set(row.gameweek, [...(weeks.get(row.gameweek) ?? []), row]);
    const tops = [...weeks.values()].map((week) => {
      const best = [...week].sort((a, b) => b.predicted - a.predicted || a.playerCode - b.playerCode).slice(0, top);
      return best.reduce((sum, row) => sum + row.actual, 0) / Math.max(best.length, 1);
    });
    scores.push({
      source,
      weeks: weeks.size,
      players: list.length,
      mae: list.reduce((sum, row) => sum + Math.abs(row.predicted - row.actual), 0) / list.length,
      bias: list.reduce((sum, row) => sum + row.predicted - row.actual, 0) / list.length,
      topAverage: tops.reduce((sum, value) => sum + value, 0) / Math.max(tops.length, 1),
    });
  }
  const order = ["nexus", "learned", "fpl-ep"];
  return scores.sort((a, b) => (order.indexOf(a.source) + 99) % 99 - (order.indexOf(b.source) + 99) % 99 || a.source.localeCompare(b.source));
}

export interface MatchForecastRow {
  pHome: number;
  pDraw: number;
  pAway: number;
  homeGoals: number;
  awayGoals: number;
}

/** Brier score of 1X2 forecasts against results, and the same for a flat one-third forecast. */
export function matchBrier(rows: Array<MatchForecastRow & { result: "H" | "D" | "A" }>) {
  if (!rows.length) return null;
  const score = (p: [number, number, number], result: "H" | "D" | "A") => {
    const outcome: [number, number, number] = [result === "H" ? 1 : 0, result === "D" ? 1 : 0, result === "A" ? 1 : 0];
    return p.reduce((sum, value, i) => sum + (value - outcome[i]) ** 2, 0);
  };
  const model = rows.reduce((sum, row) => sum + score([row.pHome, row.pDraw, row.pAway], row.result), 0) / rows.length;
  const flat = rows.reduce((sum, row) => sum + score([1 / 3, 1 / 3, 1 / 3], row.result), 0) / rows.length;
  return { matches: rows.length, model, flat };
}

export function percent(value: number | null | undefined, digits = 0): string {
  return value == null || Number.isNaN(value) ? "-" : `${(value * 100).toFixed(digits)}%`;
}

export function points(value: number | null | undefined, digits = 1): string {
  return value == null || Number.isNaN(value) ? "-" : value.toFixed(digits);
}
