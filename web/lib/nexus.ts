/**
 * FPL Nexus helpers for the website: pure functions only (no imports), so the
 * unit tests can load this file on its own.
 */

export type LedgerSource = "nexus" | "ensemble" | "learned" | "fpl-ep";

export function currentBrief(
  brief: { deadline: string; generated_at: string },
  deadline: string,
  now: number,
): boolean {
  const due = Date.parse(deadline);
  const generated = Date.parse(brief.generated_at);
  return due > now && Date.parse(brief.deadline) === due
    && generated <= now && now - generated <= 6 * 60 * 60 * 1000;
}

/** A brief for the open deadline, however old: older than six hours, the page shows it with a warning. */
export function briefForDeadline(
  brief: { deadline: string; generated_at: string },
  deadline: string,
  now: number,
): boolean {
  const due = Date.parse(deadline);
  return due > now && Date.parse(brief.deadline) === due && Date.parse(brief.generated_at) <= now;
}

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

/** A new coach's own record: matches since he was first recorded, with his XI changes when he has any. */
export function coachNote(regime: { matches: number; changesPerMatch: number | null }, firstRecorded: string): string {
  const since = `first recorded ${firstRecorded}`;
  if (!regime.matches) return `${since}, no matches since`;
  const changes = regime.changesPerMatch == null ? "" : `, ${regime.changesPerMatch.toFixed(1)} XI changes a match`;
  return `${since}: ${regime.matches} match${regime.matches === 1 ? "" : "es"}${changes}`;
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
  decisions: "Decision by model",
  captaincy: "Captain check",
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
  /** The chosen status's evidence score: a heuristic from source reliability, not a probability. */
  confidence: number;
  scores: Record<string, number>;
  independentSources: number;
  sources: string[];
  official: boolean;
  confirmed: boolean;
  contradiction: boolean;
  /** A confirmed report newer than FPL's status that disagrees with it. */
  newerThanOfficial: NewsClaim | null;
  evidence: NewsClaim[];
}

const CONFLICTS = new Set(["out|available", "available|out", "doubt|available", "available|doubt"]);
const FOLD: Record<string, string> = { "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L", "đ": "d", "ı": "i" };

/** Lower case without accents, punctuation reduced to spaces (as `fpl_nexus.news.sources.fold`). */
export function foldText(text: string): string {
  return (text ?? "").replace(/[øØæÆßłŁđı]/g, (c) => FOLD[c]).normalize("NFKD").replace(/\p{M}/gu, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

/** The statement a quote repeats (its first twelve folded words), or null when it is under three words. */
export function quoteKey(quote: string): string | null {
  const words = foldText(quote).split(" ").filter(Boolean);
  return words.length >= 3 ? words.slice(0, 12).join(" ") : null;
}

const when = (claim: NewsClaim) => (claim.publishedAt ? Date.parse(claim.publishedAt) : Number.NEGATIVE_INFINITY);
const weight = (claim: NewsClaim) => claim.credibility * (claim.confirmed ? 1 : 0.6);

/** Claims that are one piece of evidence: the same outlet, the same headline or the same quoted statement. */
export function newsClusters(claims: NewsClaim[]): NewsClaim[][] {
  const parent = claims.map((_, i) => i);
  const find = (i: number): number => {
    while (parent[i] !== i) {
      parent[i] = parent[parent[i]];
      i = parent[i];
    }
    return i;
  };
  const first = new Map<string, number>();
  claims.forEach((claim, i) => {
    for (const link of [`source|${claim.source}`, claim.titleKey ? `title|${claim.titleKey}` : null,
      quoteKey(claim.quote) !== null ? `quote|${quoteKey(claim.quote)}` : null]) {
      if (link === null) continue;
      const seen = first.get(link);
      if (seen === undefined) first.set(link, i);
      else parent[find(i)] = find(seen);
    }
  });
  const groups = new Map<number, NewsClaim[]>();
  claims.forEach((claim, i) => groups.set(find(i), [...(groups.get(find(i)) ?? []), claim]));
  return [...groups.values()];
}

/** Per status: 1 - product of (1 - weight) over independent clusters, each at its strongest claim. */
export function statusScores(claims: NewsClaim[]): Record<string, number> {
  const scores: Record<string, number> = {};
  for (const status of [...new Set(claims.map((c) => c.status))].sort()) {
    const doubtFree = newsClusters(claims.filter((c) => c.status === status))
      .reduce((product, group) => product * (1 - Math.max(...group.map(weight))), 1);
    scores[status] = Math.round((1 - doubtFree) * 1000) / 1000;
  }
  return scores;
}

/**
 * One verdict from several claims about a player, by the same rules as
 * `fpl_nexus.news.extract.combine` (audit V8): an outlet's articles, a
 * syndicated headline and a repeated quote count once; each status has its
 * own score, so a contradicting report never raises it; unconfirmed claims
 * count at 60%; FPL's own status decides, and a newer confirmed report that
 * disagrees is kept as `newerThanOfficial`; without FPL, the newest confirmed
 * report wins when it is newer than every report of another status.
 */
export function combineClaims(claims: NewsClaim[]): NewsVerdict | null {
  if (!claims.length) return null;
  const ordered = [...claims].sort((a, b) => when(b) - when(a));
  const scores = statusScores(ordered);
  const official = ordered.filter((c) => c.source === "fpl");
  const newestConfirmed = ordered.find((c) => c.confirmed || c.source === "fpl") ?? null;
  let status: string;
  let newerThanOfficial: NewsClaim | null = null;
  if (official.length) {
    status = official[0].status;
    newerThanOfficial = ordered.find((c) => c.source !== "fpl" && c.confirmed && c.status !== status
      && when(c) > when(official[0])) ?? null;
  } else if (newestConfirmed && ordered.every((c) => c.status === newestConfirmed.status || when(newestConfirmed) > when(c))) {
    status = newestConfirmed.status;
  } else {
    const newest = (s: string) => Math.max(...ordered.filter((c) => c.status === s).map(when));
    status = Object.keys(scores).reduce((best, s) => (scores[s] > scores[best] || (scores[s] === scores[best]
      && newest(s) > newest(best)) ? s : best));
  }
  const conflicting = ordered.filter((c) => CONFLICTS.has(`${c.status}|${status}`)
    || ordered.some((d) => CONFLICTS.has(`${c.status}|${d.status}`)));
  const resolved = conflicting.length > 0 && ordered[0] === newestConfirmed
    && conflicting.every((c) => c.status === ordered[0].status || when(ordered[0]) > when(c));
  const ofStatus = ordered.filter((c) => c.status === status);
  return {
    status,
    expectedReturn: ofStatus[0].expectedReturn,
    confidence: scores[status],
    scores,
    independentSources: newsClusters(ofStatus).length,
    sources: [...new Set(ordered.map((c) => c.source))].sort(),
    official: official.length > 0,
    confirmed: ofStatus.some((c) => c.confirmed || c.source === "fpl"),
    contradiction: conflicting.length > 0 && !resolved,
    newerThanOfficial,
    evidence: [...ofStatus, ...ordered.filter((c) => c.status !== status)].slice(0, 5),
  };
}

// --- Captain check and XI risk ------------------------------------------------------------------------------

export interface CaptainPlayer {
  player: string;
  player_code: number;
  team: string | null;
  role: "captain" | "vice" | "option";
  models: Partial<Record<LedgerSource, number>>;
  range: { mean: number; p10: number; p50: number; p90: number; blank: number; haul: number } | null;
  fixture: string | null;
  p_start: number | null;
  club_goals: number | null;
  form: Array<{ gameweek: number; points: number }>;
  season: { matches: number; average: number; returns: number; blanks: number; xgi90: number | null } | null;
}

export interface CaptaincyStep {
  status: string;
  summary: string;
  note?: string | null;
  opinion?: string | null;
  players?: CaptainPlayer[];
}

/** Both players' points by gameweek; null marks a week without a recorded match. */
export function captainForm(first: Pick<CaptainPlayer, "form">, second: Pick<CaptainPlayer, "form">) {
  const a = new Map(first.form.map((row) => [row.gameweek, row.points]));
  const b = new Map(second.form.map((row) => [row.gameweek, row.points]));
  return [...new Set([...a.keys(), ...b.keys()])].sort((x, y) => x - y)
    .map((gameweek) => ({ gameweek, first: a.get(gameweek) ?? null, second: b.get(gameweek) ?? null }));
}

interface ExposurePlayer { name: string; team: string | null; fixture: string | null; predicted: number | null; captain: boolean }

/** The share of the XI's projected points that rests on each match (home v away), captain counted twice.
 *  A player with two matches is split evenly between them. */
export function matchExposure(players: ExposurePlayer[]): Array<{ match: string; share: number; players: string[] }> {
  const matches = new Map<string, { value: number; players: string[] }>();
  let total = 0;
  for (const player of players) {
    const games = [...(player.fixture ?? "").matchAll(/([A-Z]{3}) \((H|A)\)/g)];
    if (!games.length || !player.team) continue;
    const value = Math.max(0, player.predicted ?? 0) * (player.captain ? 2 : 1);
    total += value;
    for (const [, opponent, venue] of games) {
      const match = venue === "H" ? `${player.team} v ${opponent}` : `${opponent} v ${player.team}`;
      const entry = matches.get(match) ?? { value: 0, players: [] };
      entry.value += value / games.length;
      entry.players.push(player.captain ? `${player.name} (C)` : player.name);
      matches.set(match, entry);
    }
  }
  return [...matches].map(([match, entry]) => ({ match, share: total ? entry.value / total : 0, players: entry.players }))
    .sort((a, b) => b.share - a.share);
}
