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

/** A brief step's status, as a tone for chips: good, warning, critical or muted. */
export type StepStatus = "ok" | "warn" | "skipped" | "error" | "fail";
/** Model opinions use markdown bold; split it out so the page renders it instead of showing asterisks. */
export function emphasisParts(text: string): Array<{ text: string; bold: boolean }> {
  return text.split(/\*\*(.+?)\*\*/g).map((part, index) => ({ text: part, bold: index % 2 === 1 })).filter((part) => part.text !== "");
}

export function stepTone(status: string): "good" | "warning" | "critical" | "muted" {
  if (status === "ok" || status === "ready") return "good";
  if (status === "warn" || status === "check") return "warning";
  if (status === "fail" || status === "error" || status === "blocked") return "critical";
  return "muted";
}

export const STEP_LABELS: Record<string, string> = {
  freshness: "Data freshness",
  champion: "Champion decision",
  challengers: "Challenger models",
  market: "Market vs model",
  news: "Team news",
  minutes: "Start chances",
  verify: "Verification",
  sensitivity: "What if",
};

/** How settled a player's place is, from the start model's chance of starting. */
export function startBand(pStart: number): { label: string; tone: "good" | "warning" | "critical" | "muted" } {
  if (pStart >= 0.85) return { label: "Nailed", tone: "good" };
  if (pStart >= 0.6) return { label: "Likely starter", tone: "good" };
  if (pStart >= 0.3) return { label: "Rotation risk", tone: "warning" };
  if (pStart >= 0.1) return { label: "Bench option", tone: "critical" };
  return { label: "Unlikely to play", tone: "muted" };
}

/** Clean-sheet chance for a side from the goals its opponent is expected to score (Poisson). */
export function cleanSheetFromRate(opponentGoals: number): number {
  return Math.exp(-Math.max(opponentGoals, 0));
}

export interface NewsClaim {
  source: string;
  status: string;
  credibility: number;
  confirmed: boolean;
  titleKey: string;
  publishedAt: string | null;
  expectedReturn: string | null;
  url: string;
  quote: string;
  title: string;
}

export interface NewsVerdict {
  status: string;
  expectedReturn: string | null;
  confidence: number;
  sources: string[];
  official: boolean;
  contradiction: boolean;
  evidence: NewsClaim[];
}

/**
 * One verdict from several claims about a player, by the same rules as
 * `fpl_nexus.news.extract.combine`: independent sources only (a syndicated
 * headline counts once), confidence 1 - Π(1 - reliability), unconfirmed
 * claims at 60% weight, FPL's own status decides, contradictions flagged.
 */
export function combineClaims(claims: NewsClaim[]): NewsVerdict | null {
  if (!claims.length) return null;
  const sorted = [...claims].sort((a, b) => (b.publishedAt ?? "").localeCompare(a.publishedAt ?? ""));
  const chosen = new Map<string, NewsClaim>();
  for (const claim of sorted) {
    const key = claim.source === "fpl" ? "fpl|" : `${claim.source}|${claim.titleKey}`;
    const syndicated = [...chosen.values()].some((c) => c.source !== claim.source && c.titleKey === claim.titleKey);
    if (syndicated || chosen.has(key)) continue;
    chosen.set(key, claim);
  }
  const list = [...chosen.values()];
  const official = list.filter((c) => c.source === "fpl");
  const latest = official[0] ?? list[0];
  const statuses = new Set(list.map((c) => c.status));
  const doubtFree = list.reduce((product, c) => product * (1 - c.credibility * (c.confirmed ? 1 : 0.6)), 1);
  return {
    status: latest.status,
    expectedReturn: latest.expectedReturn,
    confidence: Math.round((1 - doubtFree) * 1000) / 1000,
    sources: [...new Set(list.map((c) => c.source))].sort(),
    official: official.length > 0,
    contradiction: statuses.has("out") && statuses.has("available"),
    evidence: list.slice(0, 5),
  };
}
