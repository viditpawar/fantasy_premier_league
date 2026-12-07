"""Monte Carlo gameweeks: correlated points for every player in a match.

Each simulated match draws both clubs' goals from the match model's expected
goals, at uniform times over 90 minutes. Every player draws his minutes
(none, 1-59 as a late substitute, or 60+ from kick-off). Each goal goes to a
player on the pitch at that moment with his goal share as the chance (the
rest are own goals or unassigned), and an assist likewise. Clean sheets and
goals conceded follow from the goals scored while he was on the pitch, so
teammates and opponents move together. Saves, defensive contributions and
cards are drawn from the phase 2 rates. Bonus goes 3-2-1 to the top three
simulated BPS scores in the match (see `bps.py`), ties included.

With no goal share above the pitch's capacity, the simulated means equal
the phase 2 expected points for every part except bonus, and except keepers:
their 60-minute chances are scaled per club-match to sum to 0.99 (KEEPERS).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from fpl_nexus.models.components import defensive_dispersion
from fpl_nexus.models.scoring import GKP, Rules
from fpl_nexus.simulate import bps as bps_model

MATCH_MINUTES = 90.0
BONUS = (3, 2, 1)
# Calibration settings (backlog D5; see docs/nexus-roadmap.md). RATE_SHAPE:
# each player's goal and assist weights are multiplied per simulation by a
# gamma draw with mean 1 and this shape (None: off). BPS_OFFSET: a fixed BPS
# amount per position (1 GKP .. 4 FWD) added to every simulated score.
RATE_SHAPE: float | None = None
BPS_OFFSET: dict[int, float] = {}


def parameters(inputs, bps: dict) -> pd.DataFrame:
    """Per-entry simulation parameters from phase 2 inputs (`nexus.Inputs`)."""
    entries, rates, prior, rules = inputs.entries, inputs.rates, inputs.prior, inputs.rules
    position = entries["position"].to_numpy()
    against = entries["against_rate"].to_numpy()

    def by_position(table, default=0.0):
        return np.array([table.get(int(p), default) for p in position], dtype=float)

    p = pd.DataFrame(index=entries.index)
    for column in ("fixture", "club", "position", "team_rate", "against_rate"):
        p[column] = entries[column].to_numpy()
    p["p_none"], p["p_short"], p["p_full"] = inputs.minutes[:, 0], inputs.minutes[:, 1], inputs.minutes[:, 2]
    p["m_full"] = np.clip(rates["full_minutes"].to_numpy(), 60, 95)
    p["m_short"] = prior["short_minutes"]
    p["goal_w"] = rates["goal_w"].to_numpy()
    p["assist_w"] = rates["assist_w"].to_numpy()
    p["save90"] = np.where(position == GKP, rates["saves90"].to_numpy() * against / rates["against_avg"].to_numpy(), 0)
    p["defensive90"] = rates["defensive90"].to_numpy()
    p["dispersion"] = defensive_dispersion(position, rates, prior)
    p["threshold"] = by_position(rules.defensive_threshold)
    p["yellow90"] = rates["yellow90"].to_numpy()
    for name in ("red", "own_goals", "penalties_missed", "penalties_saved"):
        p[f"{name}90"] = by_position(prior["per90"][name])
    p["bps90"] = bps_model.player_rate(inputs.history, position, bps)
    p["bps_noise"] = np.array([bps.get(int(v), {}).get("noise", 5.0) for v in position])
    for term in bps_model.TERMS:
        p[f"bps_{term}"] = np.array([bps.get(int(v), {}).get("coef", {}).get(term, 0.0) for v in position])
    return scale_keepers(p) if KEEPERS == "scaled" else p


# Keepers' 60+ chances per club-match: "scaled" to sum to KEEPER_TOTAL (adopted 7 Dec 2026 under audit R7's keeper
# rule: lower keeper Brier in 2023-24 to this season, calibration held) or "raw" (the minutes model's, which put
# two keepers past 60 in about 2% of draws). KEEPER_TOTAL is the share of 2022-23 club-matches with a keeper past
# 60 minutes (0.9911); sums at or below KEEPER_FLOOR mean missing data and are left alone. Rule and results in
# docs/nexus-roadmap.md.
KEEPERS = "scaled"
KEEPER_TOTAL = 0.99
KEEPER_FLOOR = 0.5


def scale_keepers(p: pd.DataFrame, total: float = KEEPER_TOTAL) -> pd.DataFrame:
    """Each club-match's keepers' 60+ chances scaled in proportion to sum to `total`; 1-59 chances capped."""
    rows = np.flatnonzero(p["position"].to_numpy() == GKP)
    if len(rows) == 0:
        return p
    sums = p.iloc[rows].groupby(["fixture", "club"])["p_full"].transform("sum").to_numpy()
    rows, sums = rows[sums > KEEPER_FLOOR], sums[sums > KEEPER_FLOOR]
    out = p.copy()
    full = np.clip(out["p_full"].to_numpy()[rows] * total / sums, 0.0, 1.0)
    short = np.minimum(out["p_short"].to_numpy()[rows], 1.0 - full)
    for column, values in (("p_full", full), ("p_short", short), ("p_none", 1.0 - full - short)):
        out.iloc[rows, out.columns.get_loc(column)] = values
    return out


def systematic(chances: np.ndarray, sims: int, rng: np.random.Generator,
               blocks: np.ndarray | None = None) -> np.ndarray:
    """(players, sims) selections with exactly these chances and a near-fixed count.

    Ordered systematic sampling: shuffle the players, lay their chances end to
    end and take the points u, u + 1, u + 2, ... Each player is picked with his
    own chance, and the number picked is the floor or ceiling of the total, so
    a club never fields seven or sixteen players at once.

    With `blocks` (one label per player), players are laid out block by block
    (shuffled within a block only), so each block also gets the floor or
    ceiling of its own total.
    """
    n = len(chances)
    if n == 0:
        return np.zeros((0, sims), dtype=bool)
    chances = np.clip(np.asarray(chances, dtype=float), 0.0, 1.0)
    keys = rng.random((n, sims))
    if blocks is not None:
        keys = keys + np.unique(np.asarray(blocks), return_inverse=True)[1].reshape(-1)[:, None]
    order = np.argsort(keys, axis=0)
    ordered = chances[order]
    upper = np.cumsum(ordered, axis=0)
    lower = upper - ordered
    u = rng.random(sims)[None, :]
    picked = np.floor(upper - u) > np.floor(lower - u)
    selected = np.zeros((n, sims), dtype=bool)
    np.put_along_axis(selected, order, picked, axis=0)
    return selected


# How 60+ appearances are grouped within a club: "ordered" (outfield players in position blocks under one grid;
# adopted 6 Dec 2026 under audit R7's rule), "outfield" (all outfield players together; the earlier sampler) or
# "position" (each position apart; rejected: more impossible draws). Rules and results in docs/nexus-roadmap.md.
LINEUP_GROUPS = "ordered"


def lineups(p: pd.DataFrame, sims: int, rng: np.random.Generator, groups: str | None = None) -> np.ndarray:
    """Minutes states per player and simulation: 0 none, 1 for 1-59, 2 for 60+.

    Within each club, 60+ appearances are drawn first (goalkeepers apart from
    outfield players; by LINEUP_GROUPS, outfield positions together, apart, or
    in position blocks under one grid), then 1-59 among the rest of the
    keepers or outfield players with chance p_short / (1 - p_full), so every
    player keeps his own three chances.
    """
    groups = groups or LINEUP_GROUPS
    if groups not in ("outfield", "position", "ordered"):
        raise ValueError(f"Unknown line-up grouping: {groups}")
    state = np.zeros((len(p), sims), dtype=np.int8)
    clubs, position = p["club"].to_numpy(), p["position"].to_numpy()
    keepers = position == GKP
    full, short = p["p_full"].to_numpy(), p["p_short"].to_numpy()
    rest = np.divide(short, 1 - full, out=np.zeros_like(short), where=(1 - full) > 1e-9)
    for club in pd.unique(clubs):
        for side in (np.flatnonzero((clubs == club) & keepers), np.flatnonzero((clubs == club) & ~keepers)):
            starts = np.zeros((len(side), sims), dtype=bool)
            parts = [side] if groups == "outfield" else [side[position[side] == v] for v in pd.unique(position[side])]
            if groups == "ordered":
                starts = systematic(full[side], sims, rng, blocks=position[side])
            else:
                for part in parts:
                    starts[np.isin(side, part)] = systematic(full[part], sims, rng)
            subs = systematic(rest[side], sims, rng) & ~starts
            state[side] = np.where(starts, 2, np.where(subs, 1, 0))
    return state


def _draw(weights: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Pick one player per (simulation, goal) by weight; len(weights) means nobody.

    Weights are chances; where they add up to more than one they are scaled down.
    """
    total = weights.sum(axis=0)
    scaled = weights / np.maximum(total, 1.0)
    cumulative = np.cumsum(scaled, axis=0)
    u = rng.random(total.shape)
    return (cumulative <= u[None]).sum(axis=0)


def _count(choice: np.ndarray, valid: np.ndarray, players: int) -> np.ndarray:
    """(players, sims) counts of how often each player was chosen."""
    sims = choice.shape[0]
    flat = (choice + (players + 1) * np.arange(sims)[:, None])[valid]
    counts = np.bincount(flat, minlength=(players + 1) * sims).reshape(sims, players + 1)
    return counts[:, :players].T


def award_bonus(score: np.ndarray) -> np.ndarray:
    """FPL bonus from BPS scores (players, sims); -inf marks a player who did not play.

    A player's bonus depends on how many scored strictly more: none 3, one 2,
    two 1. So a tie for first gives 3, 3 and then 1; a tie for third gives
    3, 2, 1, 1.
    """
    if len(score) == 0:
        return np.zeros(score.shape, dtype=np.int8)
    top = -np.sort(-score, axis=0)[: len(BONUS)]
    above = (top[:, None, :] > score[None]).sum(axis=0)
    table = np.array([*BONUS, 0], dtype=np.int8)
    return np.where(np.isfinite(score), table[np.minimum(above, len(BONUS))], 0).astype(np.int8)


def simulate_match(p: pd.DataFrame, sims: int, rng: np.random.Generator, rules: Rules) -> dict[str, np.ndarray]:
    """Simulated outcomes for one match's players (both clubs): arrays (players, sims)."""
    n = len(p)
    position = p["position"].to_numpy()
    # Minutes: 0 none, 1 a late substitute, 2 from kick-off for 60+.
    state = lineups(p, sims, rng)
    m_full, m_short = p["m_full"].to_numpy()[:, None], p["m_short"].to_numpy()[:, None]
    minutes = np.where(state == 2, m_full, np.where(state == 1, m_short, 0.0))
    start = np.where(state == 1, MATCH_MINUTES - m_short, 0.0)
    end = np.where(state == 2, np.minimum(m_full, MATCH_MINUTES), np.where(state == 1, MATCH_MINUTES, 0.0))

    goals = np.zeros((n, sims), dtype=np.int16)
    assists = np.zeros((n, sims), dtype=np.int16)
    conceded = np.zeros((n, sims), dtype=np.int16)
    team_goals = np.zeros((n, sims), dtype=np.int16)   # his club's goals while he was on
    clubs = p["club"].to_numpy()
    sides = list(dict.fromkeys(clubs))
    timing = {}
    spread = (rng.gamma(RATE_SHAPE, 1 / RATE_SHAPE, (n, sims)) if RATE_SHAPE else np.ones((n, sims)))
    for club in sides:
        team = np.flatnonzero(clubs == club)
        scored = rng.poisson(p["team_rate"].to_numpy()[team[0]], sims)
        slots = max(int(scored.max()), 1)
        valid = np.arange(slots)[None, :] < scored[:, None]
        # A goal goes to a player in proportion to his share and minutes played.
        played90 = minutes[team] / 90 * spread[team]
        scorer = _draw((p["goal_w"].to_numpy()[team][:, None] * played90)[:, :, None]
                       * np.ones((1, 1, slots)), rng)
        # The assist goes to a teammate: the club's assist chance for the goal
        # (capped at one) is shared among the others, so excluding the scorer
        # does not lose it.
        weights = p["assist_w"].to_numpy()[team][:, None] * played90
        chance = np.minimum(weights.sum(axis=0), 1.0)[:, None]
        others = (np.arange(len(team))[:, None, None] != scorer[None]) * weights[:, :, None]
        assister = _draw(others * (chance / np.maximum(others.sum(axis=0), 1e-12))[None], rng)
        goals[team] += _count(scorer, valid, len(team)).astype(np.int16)
        assists[team] += _count(assister, valid, len(team)).astype(np.int16)
        # Its time falls in the scorer's spell on the pitch (any time if nobody's).
        index = np.minimum(scorer, len(team) - 1)
        first = np.take_along_axis(start[team].T, index, axis=1)
        last = np.take_along_axis(end[team].T, index, axis=1)
        nobody = scorer == len(team)
        first, last = np.where(nobody, 0.0, first), np.where(nobody, MATCH_MINUTES, last)
        timing[club] = (first + rng.random((sims, slots)) * (last - first), valid)
    for club in sides:
        team = np.flatnonzero(clubs == club)
        opponents = [c for c in sides if c != club]
        if opponents:
            times, valid = timing[opponents[0]]
        else:  # the other club has no players listed: draw its goals anyway
            scored = rng.poisson(p["against_rate"].to_numpy()[team[0]], sims)
            times = rng.random((sims, max(int(scored.max()), 1))) * MATCH_MINUTES
            valid = np.arange(times.shape[1])[None, :] < scored[:, None]
        inside = (start[team][:, :, None] <= times[None]) & (times[None] < end[team][:, :, None]) & valid[None]
        conceded[team] = inside.sum(axis=2)
        own_times, own_valid = timing[club]
        on_for = (start[team][:, :, None] <= own_times[None]) & (own_times[None] < end[team][:, :, None])
        team_goals[team] = (on_for & own_valid[None]).sum(axis=2)

    on90 = minutes / 90
    played = state > 0
    clean = (state == 2) & (conceded == 0)
    saves = rng.poisson(p["save90"].to_numpy()[:, None] * on90)
    mean = np.maximum(p["defensive90"].to_numpy()[:, None] * on90, 1e-9)
    shape = p["dispersion"].to_numpy()[:, None]
    defensive = rng.poisson(rng.gamma(shape, mean / shape))
    threshold = p["threshold"].to_numpy()[:, None]
    defensive_hit = (threshold > 0) & (defensive >= threshold) & played

    def chance(column):
        return rng.random((n, sims)) < np.clip(p[column].to_numpy()[:, None] * on90, 0, 1)

    yellow, red = chance("yellow90"), chance("red90")
    own_goals, missed, saved = chance("own_goals90"), chance("penalties_missed90"), chance("penalties_saved90")

    # BPS and bonus: top three in the match get 3, 2 and 1.
    events = {"short": state == 1, "full": state == 2, "goals": goals, "assists": assists, "clean_sheets": clean,
              "goals_conceded": conceded, "saves": saves, "yellow": yellow, "red": red, "own_goals": own_goals,
              "penalties_missed": missed, "penalties_saved": saved, "team_goals": team_goals}
    score = p["bps90"].to_numpy()[:, None] * on90
    for term, value in events.items():
        score = score + p[f"bps_{term}"].to_numpy()[:, None] * value
    score = score + rng.standard_normal((n, sims)) * p["bps_noise"].to_numpy()[:, None] * np.sqrt(on90)
    if BPS_OFFSET:
        score = score + np.array([BPS_OFFSET.get(int(v), 0.0) for v in position])[:, None] * played
    bonus = award_bonus(np.where(played, np.round(score), -np.inf))

    def by_position(table):
        return np.array([table.get(int(v), 0) for v in position], dtype=float)[:, None]

    parts = {
        "appearance": np.where(state == 2, rules.long_play, np.where(state == 1, rules.short_play, 0)),
        "goals": by_position(rules.goal) * goals,
        "assists": rules.assist * assists,
        "clean_sheet": by_position(rules.clean_sheet) * clean,
        "conceded": by_position(rules.conceded_per_two) * (conceded // 2),
        "saves": np.where(position[:, None] == GKP, rules.saves_per_three * (saves // 3), 0),
        "defensive": by_position(rules.defensive_points) * defensive_hit,
        "bonus": bonus,
        "cards": rules.yellow * yellow + rules.red * red,
        "other": rules.own_goal * own_goals + rules.penalty_miss * missed + rules.penalty_save * saved,
    }
    points = sum(parts.values())
    return {"points": points.astype(np.int16), "minutes": state, "goals": goals, "assists": assists,
            "clean": clean, "bonus": bonus, "parts": parts}


def simulate(params: pd.DataFrame, sims: int, rules: Rules, seed: int = 0, keep_parts: bool = False) -> dict:
    """Simulate every match in `params`; points per entry as (entries, sims).

    Matches are independent; within a match everything is drawn jointly.
    `minutes` holds each draw's playing state: 0 none, 1 under 60, 2 60+.
    """
    rng = np.random.default_rng(seed)
    points = np.zeros((len(params), sims), dtype=np.int16)
    minutes = np.zeros((len(params), sims), dtype=np.int8)
    parts = {} if keep_parts else None
    fixtures = params["fixture"].to_numpy()
    for fixture in pd.unique(fixtures):
        locations = np.flatnonzero(fixtures == fixture)
        result = simulate_match(params.iloc[locations], sims, rng, rules)
        points[locations] = result["points"]
        minutes[locations] = result["minutes"]
        if keep_parts:
            for name, value in result["parts"].items():
                parts.setdefault(name, np.zeros((len(params), sims), dtype=np.float32))[locations] = value
    return {"points": points, "minutes": minutes, "parts": parts}
