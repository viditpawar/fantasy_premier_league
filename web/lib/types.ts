export type Position = "GKP" | "DEF" | "MID" | "FWD";

export const POSITION_NAMES: Record<number, Position> = {
  1: "GKP",
  2: "DEF",
  3: "MID",
  4: "FWD",
};

export interface UpcomingFixture {
  gameweek: number;
  opponent: string;
  wasHome: boolean;
  difficulty: number | null;
  kickoffTime: string | null;
}

export interface SquadPlayer {
  player: string;
  elementType: number;
  position: Position;
  team: string;
  teamId: number;
  teamCode: number;
  playerCode: number;
  nowCost: number;
  price: number;
  status: string;
  news: string;
  squadPosition: number;
  multiplier: number;
  isCaptain: boolean;
  isViceCaptain: boolean;
  lastGameweekPoints: number;
  upcomingFixtures: UpcomingFixture[];
}

export interface Budget {
  bank: number;
  teamValue: number;
  totalPoints: number;
  overallRank: number;
}

export interface TopScorer {
  player: string;
  team: string;
  teamCode: number;
  points: number;
  goals: number;
  assists: number;
  playerCode: number;
}

export interface GameweekHistoryPoint {
  gameweek: number;
  points: number;
  totalPoints: number;
  overallRank: number;
}

export interface SuggestedTransfer {
  player_out: string;
  player_in: string;
  position: Position;
  reasoning: string;
}

export interface ChipRecommendation {
  recommended: boolean;
  reason: string;
}

export interface ChipAdvice {
  wildcard: ChipRecommendation;
  freeHit: ChipRecommendation;
  benchBoost: ChipRecommendation;
  tripleCaptain: ChipRecommendation;
}

export interface AdvisorSuggestion {
  forGameweek: number;
  freeTransfers: number | null;
  unlimitedTransfers: boolean;
  isCurrent: boolean;
  reviewNote: string | null;
  generatedAt: string;
  recommendedTransfers: SuggestedTransfer[];
  hitTransfers: SuggestedTransfer[];
  captain: string;
  viceCaptain: string;
  captaincyReasoning: string;
  lineupWatch: string[];
  chipAdvice: ChipAdvice | null;
  summary: string;
  decision: AdvisorDecision | null;
  /** A complete set of moves made together (free transfers or a Wildcard). */
  transferPlan: TransferPlan | null;
}

export interface TransferPlan {
  planId: string;
  kind: "free_transfers" | "wildcard" | "free_hit";
  reasoning: string;
  moves: { player_out: string; player_in: string; position: string }[];
  bankAfter: number;
  horizonGain: number;
  nextGameweekGain: number;
}

export interface AdvisorDecision {
  model_version: string;
  /** "learned predicted points…" when the trained model passed its gate; otherwise a heuristic index. */
  score_units?: string;
  horizon: number;
  action: "roll" | "consider_transfer";
  reason: string;
  lineup: AdvisorLineup;
  compared_candidates?: number;
  compared_options?: number;
  transfer_options: {
    player_out: string; player_in: string; horizon_gain: number;
    next_gameweek_gain: number; bank_after: number; eligible: boolean;
    lineup?: AdvisorLineup;
  }[];
}

export interface AdvisorLineup {
  formation: string;
  starters: number[];
  bench: number[];
  selection_note?: string | null;
  warnings?: string[];
  reliable_outfield_bench?: number[];
  uncovered_starters?: number[];
  coverage_note?: string;
}

export interface TransferMover {
  player: string;
  playerCode: number;
  teamCode: number;
  position: Position;
  price: number;
  net: number;
  transfersIn: number;
  transfersOut: number;
}

export type LeagueType = "classic" | "h2h";

export interface ManagerLeague {
  leagueId: number;
  leagueName: string;
  leagueType: LeagueType;
  entryRank: number | null;
  entryLastRank: number | null;
}

export interface LeagueStandingRow {
  entryTeamId: number;
  entryName: string;
  playerName: string;
  rank: number;
  lastRank: number;
  total: number;
  eventTotal: number | null;
}

export interface GameweekMeta {
  id: number;
  name: string;
  deadlineTime: string | null;
  averageEntryScore: number | null;
  highestScore: number | null;
  finished: boolean;
  isCurrent: boolean;
  isNext: boolean;
}

export interface PlayerSeasonRow {
  playerCode: number;
  playerId: number;
  player: string;
  team: string;
  teamId: number;
  teamCode: number;
  position: Position;
  elementType: number;
  price: number;
  nowCost: number;
  status: string;
  news: string;
  chanceOfPlaying: number | null;
  gamesPlayed: number;
  totalPoints: number;
  goals: number;
  assists: number;
  cleanSheets: number;
  minutes: number;
  bonus: number;
  bps: number;
  ictIndex: number;
  pointsPerGame: number;
  pointsPerMillion: number;
  ownership: number | null;
  form5: number;
  formSeries: number[];
  inSquad: boolean;
  upcomingFixtures?: UpcomingFixture[];
  /** Learned model points per gameweek (before availability), when active. */
  predicted?: Record<number, number>;
  /** Learned chance of 60+ minutes in the target gameweek. */
  p60?: number | null;
}

/** The published learned-model run behind `predicted` values. */
export interface PredictionRun {
  modelVersion: string;
  trainedThrough: number;
  fromGameweek: number | null;
  generatedAt: string;
  holdoutLift: number | null;
  holdoutSeason: string | null;
}

export interface PlayerGameLogRow {
  gameweek: number;
  opponent: string;
  wasHome: boolean;
  difficulty: number | null;
  minutes: number;
  goals: number;
  assists: number;
  cleanSheets: number;
  goalsConceded: number;
  bonus: number;
  bps: number;
  ictIndex: number;
  totalPoints: number;
  value: number | null;
}

export interface PlayerDetail {
  meta: PlayerSeasonRow;
  gameLog: PlayerGameLogRow[];
  upcomingFixtures: UpcomingFixture[];
}

export interface ManagerGameweekRow {
  gameweek: number;
  finished: boolean | null;
  points: number;
  totalPoints: number;
  overallRank: number | null;
  pointsOnBench: number;
  transferCost: number;
  averageEntryScore: number | null;
  vsAverage: number | null;
  /** Points come from live player stats because FPL's history still lags. */
  live?: boolean;
}

export interface ManagerAnalytics {
  rows: ManagerGameweekRow[];
  teamValueSeries: { gameweek: number; value: number }[];
  averagePoints: number;
  bestGameweek: { gameweek: number; points: number } | null;
  worstGameweek: { gameweek: number; points: number } | null;
  greenArrows: number;
  redArrows: number;
  totalBenchPoints: number;
  totalHitCost: number;
  currentRank: number | null;
  startRank: number | null;
}

export interface LivePlayer {
  player: string;
  playerCode: number;
  teamCode: number;
  team: string;
  position: Position;
  squadPosition: number;
  multiplier: number;
  isCaptain: boolean;
  isViceCaptain: boolean;
  livePoints: number; // raw, before multiplier
  minutes: number;
  fixtureFinished: boolean;
  hasFixture: boolean;
}

export interface LiveGameweek {
  gameweek: number;
  finished: boolean;
  players: LivePlayer[];
  liveTotal: number; // all saved scoring picks, including autosubs and chips
  benchPoints: number;
  playersYetToPlay: number;
  playersPlaying: number;
  captain: string | null;
  averageEntryScore: number | null;
}

export interface LeagueRival {
  entryTeamId: number;
  entryName: string;
  playerName: string;
  rank: number;
  lastRank: number;
  total: number;
  eventTotal: number | null;
  isMe: boolean;
}

export interface LeagueRivalsView {
  leagueId: number;
  leagueName: string;
  podium: LeagueRival[];
  nearby: LeagueRival[];
  me: LeagueRival | null;
  gapToFirst: number | null;
  gapToPodium: number | null;
  gapToNextRank: number | null;
}
