"""Multi-week plans: transfers, banked free transfers, chips and lineups in one program.

One mixed-integer program covers the whole horizon. Each week has a squad
(bought and sold players), a playing squad (a different one only on a Free
Hit), an XI and a captain. Free transfers carry over to a cap of five. A
Wildcard or Free Hit keeps them without adding one. Hits cost four points.
Each chip is played at most once and only in its window. The program
maximises expected points in a mode's terms. The plans it returns are then
re-scored by simulation (`rescore.py`) and checked by `legal.py`, which knows
nothing about this program.

Squad rules are the advisor's (`advisor.optimizer`, `advisor.rules`), so both
optimizers obey the same limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from fpl_nexus.advisor.optimizer import (
    BENCH_WEIGHT,
    CLUB_LIMIT,
    SQUAD_SHAPE,
    START_LIMITS,
)
from fpl_nexus.advisor.rules import HIT_COST, MAX_FREE_TRANSFERS

from .problem import POSITIONS, Problem

SHAPE = {code: SQUAD_SHAPE[name] for code, name in POSITIONS.items()}
LIMITS = {code: START_LIMITS[name] for code, name in POSITIONS.items()}
# Later weeks count less: forecasts age and plans get revised.
DECAY = 0.9
# A purchase must gain this much beyond its free transfer. Picking the best
# of many noisy forecasts flatters new names (the advisor's RETAIN_BONUS).
TRANSFER_MARGIN = 0.5
# Each free transfer still banked after the horizon is worth this much, so the
# last weeks do not spend transfers that would be better kept.
FT_VALUE = 1.0
TIME_LIMIT = 120.0
MIP_GAP = 1e-4
BIG = 20        # bounds a week's change in banked transfers (5 banked + 15 moves)


@dataclass(frozen=True)
class Mode:
    """How a mode values a player-week and how simulation ranks its plans."""

    name: str
    risk: float                 # weekly value = mean + risk x simulated spread
    max_per_match: int | None   # starters allowed from one match (both clubs)
    utility: str                # rank by the horizon total's p10, mean or p90
    description: str


MODES = {
    "safe": Mode("safe", -0.3, 3, "p10",
                 "steadier players, at most 3 starters per match, judged on a bad run (10th percentile)"),
    "balanced": Mode("balanced", 0.0, None, "mean", "expected points, judged on the average"),
    "aggressive": Mode("aggressive", 0.3, None, "p90",
                       "upside players, judged on a good run (90th percentile)"),
}


@dataclass
class Week:
    """One gameweek of a plan. Players are pool indices into the `Problem`."""

    gameweek: int
    squad: list[int]        # the 15 who play this week (the Free Hit squad on a Free Hit)
    starters: list[int]
    bench: list[int]        # three outfield players in priority order, then the reserve keeper
    captain: int
    vice: int
    buy: list[int]          # moves made before this deadline (none on a Free Hit)
    sell: list[int]
    chip: str | None
    free_transfers: int     # available before this week's moves
    hits: int
    bank: int               # after this week's moves


@dataclass
class Plan:
    name: str
    mode: str
    weeks: list[Week]
    objective: float
    status: str
    also: list[str] = field(default_factory=list)   # other searches that found the same plan


class _Program:
    """A sparse mixed-integer program built row by row."""

    def __init__(self):
        self.cost: list[float] = []
        self.lower: list[float] = []
        self.upper: list[float] = []
        self.integral: list[int] = []
        self.rows: list[int] = []
        self.cols: list[int] = []
        self.vals: list[float] = []
        self.row_lower: list[float] = []
        self.row_upper: list[float] = []

    def var(self, lower=0.0, upper=1.0, integral=True) -> int:
        self.cost.append(0.0)
        self.lower.append(lower)
        self.upper.append(upper)
        self.integral.append(int(integral))
        return len(self.cost) - 1

    def grid(self, shape, upper=1.0) -> np.ndarray:
        upper = np.broadcast_to(upper, shape)
        return np.array([self.var(upper=float(u)) for u in upper.ravel()]).reshape(shape)

    def gain(self, index, value) -> None:
        """Add `value` to the objective (maximised) per unit of the variable."""
        for i, v in zip(np.ravel(index), np.broadcast_to(value, np.shape(index)).ravel()):
            self.cost[int(i)] -= float(v)

    def add(self, terms, lower=-np.inf, upper=np.inf) -> None:
        row = len(self.row_lower)
        for col, val in terms:
            self.rows.append(row)
            self.cols.append(int(col))
            self.vals.append(float(val))
        self.row_lower.append(lower)
        self.row_upper.append(upper)

    def solve(self, time_limit: float):
        matrix = coo_matrix((self.vals, (self.rows, self.cols)),
                            shape=(len(self.row_lower), len(self.cost))).tocsr()
        return milp(np.array(self.cost), integrality=np.array(self.integral),
                    bounds=Bounds(np.array(self.lower), np.array(self.upper)),
                    constraints=LinearConstraint(matrix, self.row_lower, self.row_upper),
                    options={"time_limit": time_limit, "mip_rel_gap": MIP_GAP})


def chip_weeks(problem: Problem, pinned: dict[str, int] | None = None, auto: bool = True) -> tuple[dict, set]:
    """Week indices each chip may be played in, and the (chip, week) pairs forced.

    A chip is only chosen automatically when the horizon reaches the end of
    its window, so the plan sees every week it could be saved for. Otherwise
    it is played only where pinned.
    """
    weeks, start = problem.weeks, problem.start
    allowed, forced = {}, set()
    if start.active_chip:
        allowed[start.active_chip] = [0]
        forced.add((start.active_chip, 0))
    for chip, last in start.chips.items():
        if chip == start.active_chip:
            continue
        if pinned and chip in pinned:
            gameweek = pinned[chip]
            if gameweek not in weeks or gameweek > last:
                raise ValueError(f"{chip} cannot be pinned to GW{gameweek}: plan GW{weeks[0]}-{weeks[-1]}, "
                                 f"window ends GW{last}.")
            allowed[chip] = [weeks.index(gameweek)]
            forced.add((chip, weeks.index(gameweek)))
        elif auto and last <= weeks[-1]:
            allowed[chip] = [t for t, gw in enumerate(weeks) if gw <= last]
    for chip in pinned or {}:
        if chip not in allowed:
            raise ValueError(f"{chip} is not available to pin.")
    weeks_used = [t for chip, t in forced]
    if len(weeks_used) != len(set(weeks_used)):
        raise ValueError("Only one chip can be played per gameweek.")
    return allowed, forced


def solve(problem: Problem, mode: Mode = MODES["balanced"], *, max_hits: int = 0, tilt: float = 0.0,
          freeze: bool = False, pinned: dict[str, int] | None = None, auto_chips: bool = True,
          exclude: list[frozenset] = (), name: str | None = None,
          time_limit: float = TIME_LIMIT, first_squad: set[int] | None = None) -> Plan | None:
    """Best plan for `mode`; `freeze` makes no moves and plays only pinned chips (the baseline).

    `tilt` lowers each player's value by tilt x ownership share for choosing
    players only, as the advisor's differential strategy does. `exclude` lists
    sets of first-week purchases that are not allowed again, which gives
    alternatives (the empty set forces at least one move this week).
    """
    n, T = len(problem), len(problem.weeks)
    start = problem.start
    weight = DECAY ** np.arange(T)
    value = np.clip(problem.mean + mode.risk * problem.sd, 0.0, None)
    select = np.clip(value - tilt * problem.ownership[:, None] / 100, 0.0, None) if tilt else value
    allowed, forced = chip_weeks(problem, pinned, auto_chips and not freeze)
    owned = problem.owned.astype(float)

    prog = _Program()
    X = prog.grid((n, T))                                            # in the squad after the week's moves
    if first_squad is not None:
        if len(first_squad) != 15 or not first_squad <= set(problem.player_id):
            raise ValueError("The fixed first permanent squad must contain 15 players from the pool.")
        for j, pid in enumerate(problem.player_id):
            keep = int(pid in first_squad)
            prog.add([(X[j, 0], 1)], keep, keep)
    B = prog.grid((n, T), 0.0 if freeze else (~problem.owned).astype(float)[:, None])   # bought
    D = prog.grid((n, T), 0.0 if freeze else 1.0)                    # sold
    S, C = prog.grid((n, T)), prog.grid((n, T))                      # starter, captain
    chip = {(c, t): prog.var(lower=1.0 if (c, t) in forced else 0.0) for c, ts in allowed.items() for t in ts}
    bank = [prog.var(upper=np.inf, integral=False) for _ in range(T)]
    ft = [prog.var(start.free_transfers, start.free_transfers)]
    ft += [prog.var(0, MAX_FREE_TRANSFERS) for _ in range(T)]
    hits = [prog.var(0, max_hits) for _ in range(T)]

    def chip_on(c, t):
        return [(chip[c, t], 1)] if (c, t) in chip else []

    playing = X.copy()          # the squad that plays: X, or the Free Hit squad
    free_hit = {t for c, t in chip if c == "freehit"}
    for t in free_hit:
        P, K = prog.grid(n), prog.grid(n)                            # Free Hit squad, kept in both
        playing[:, t] = P
        for j in range(n):
            prog.add([(P[j], 1), (X[j, t], -1), (chip["freehit", t], -1)], upper=0)
            prog.add([(X[j, t], 1), (P[j], -1), (chip["freehit", t], -1)], upper=0)
            prog.add([(K[j], 1), (P[j], -1)], upper=0)
            prog.add([(K[j], 1), (X[j, t], -1)], upper=0)
        # Buys on the Free Hit cost at most the bank plus what the sold ones fetch.
        prog.add([*((P[j], problem.price[j]) for j in range(n)), *((K[j], problem.sell[j] - problem.price[j])
                  for j in range(n)), *((X[j, t], -problem.sell[j]) for j in range(n)), (bank[t], -1)], upper=0)

    clubs = {}
    for k, club in enumerate(problem.club):
        clubs.setdefault(int(club), []).append(k)
    for t in range(T):
        for j in range(n):
            previous = [(X[j, t - 1], -1)] if t else []
            constant = 0.0 if t else owned[j]
            prog.add([(X[j, t], 1), *previous, (B[j, t], -1), (D[j, t], 1)], constant, constant)
            prog.add([(B[j, t], 1), (D[j, t], 1)], upper=1)
        # Squad shape and club limits for the kept squad and any Free Hit squad.
        # A club already over the limit (a real-life move) may stay at its count.
        squads = [(X[:, t], True)] + ([(playing[:, t], False)] if t in free_hit else [])
        for squad, kept in squads:
            for code, count in SHAPE.items():
                prog.add([(squad[j], 1) for j in np.flatnonzero(problem.position == code)], count, count)
            for members in clubs.values():
                limit = max(CLUB_LIMIT, int(owned[members].sum())) if kept else CLUB_LIMIT
                prog.add([(squad[j], 1) for j in members], upper=limit)
        # Bank and transfers.
        moves = [(B[j, t], 1) for j in range(n)]
        previous = [(bank[t - 1], -1)] if t else []
        constant = 0.0 if t else float(start.bank)
        prog.add([(bank[t], 1), *previous, *((D[j, t], -problem.sell[j]) for j in range(n)),
                  *((B[j, t], problem.price[j]) for j in range(n))], constant, constant)
        wildcard, freehit = chip_on("wildcard", t), chip_on("freehit", t)
        prog.add([*moves, (ft[t], -1), (hits[t], -1), *((v, -15) for v, _ in wildcard)], upper=0)
        prog.add([*moves, *((v, 15) for v, _ in freehit)], upper=15)          # no moves on a Free Hit
        prog.add([(hits[t], 1), *((v, max_hits) for v, _ in wildcard + freehit)], upper=max_hits)
        prog.add([(hits[t], 1), *((col, -1) for col, _ in moves)], upper=0)    # no hit without a move
        if max_hits:
            # Hits are exactly the moves beyond the free ones, never extra to bank a transfer.
            paid = prog.var()
            prog.add([(hits[t], 1), (paid, -max_hits)], upper=0)
            prog.add([(hits[t], 1), *((col, -1) for col, _ in moves), (ft[t], 1), (paid, BIG)], upper=BIG)
        chip_week = [(v, BIG) for v, _ in wildcard + freehit]
        # Banked transfers: one more each week, minus free ones used; kept as they are on a Wildcard or Free Hit.
        prog.add([(ft[t + 1], 1), (ft[t], -1), *moves, (hits[t], -1), *((v, -BIG) for v, _ in chip_week)],
                 upper=1)
        if chip_week:
            prog.add([(ft[t + 1], 1), (ft[t], -1), *((v, BIG) for v, _ in chip_week)], upper=BIG)
        # Lineup.
        prog.add([(S[j, t], 1) for j in range(n)], 11, 11)
        for code, (low, high) in LIMITS.items():
            prog.add([(S[j, t], 1) for j in np.flatnonzero(problem.position == code)], low, high)
        prog.add([(C[j, t], 1) for j in range(n)], 1, 1)
        for j in range(n):
            prog.add([(S[j, t], 1), (playing[j, t], -1)], upper=0)
            prog.add([(C[j, t], 1), (S[j, t], -1)], upper=0)
        if mode.max_per_match:
            for members in problem.matches.get(t, []):
                if len(members) > mode.max_per_match:
                    prog.add([(S[j, t], 1) for j in members], upper=mode.max_per_match)
        if ("3xc", t) in chip:
            Q = prog.grid(n)
            prog.add([*((Q[j], 1) for j in range(n)), (chip["3xc", t], -1)], upper=0)
            for j in range(n):
                prog.add([(Q[j], 1), (C[j, t], -1)], upper=0)
            prog.gain(Q, weight[t] * select[:, t])
        if ("bboost", t) in chip:
            E = prog.grid(n)
            prog.add([*((E[j], 1) for j in range(n)), (chip["bboost", t], -4)], upper=0)
            for j in range(n):
                prog.add([(E[j], 1), (S[j, t], 1), (playing[j, t], -1)], upper=0)
            prog.gain(E, weight[t] * (1 - BENCH_WEIGHT) * select[:, t])
        prog.gain(playing[:, t], weight[t] * BENCH_WEIGHT * select[:, t])
        prog.gain(S[:, t], weight[t] * (1 - BENCH_WEIGHT) * select[:, t])
        prog.gain(C[:, t], weight[t] * select[:, t])
        prog.gain(hits[t], -weight[t] * HIT_COST)
        prog.gain(B[:, t], -weight[t] * TRANSFER_MARGIN)
        if any((c, t) in chip for c in allowed):
            prog.add([(chip[c, t], 1) for c in allowed if (c, t) in chip], upper=1)
    for c, ts in allowed.items():
        prog.add([(chip[c, t], 1) for t in ts], upper=1)
    prog.gain(ft[T], FT_VALUE)
    for bought in exclude:
        # Not exactly this set of first-week purchases again.
        prog.add([*((B[j, 0], -1) for j in bought), *((B[j, 0], 1) for j in range(n) if j not in bought)],
                 lower=1 - len(bought))

    result = prog.solve(time_limit)
    if result.x is None:
        return None
    x = result.x
    on = x > 0.5
    weeks = []
    for t, gameweek in enumerate(problem.weeks):
        squad = [j for j in range(n) if on[playing[j, t]]]
        if tilt:    # ownership chose the players; the XI and armband follow the forecasts alone
            starters, captain = pick_lineup(problem, squad, t, value[:, t], mode.max_per_match)
        else:
            starters, captain = [j for j in squad if on[S[j, t]]], next(j for j in squad if on[C[j, t]])
        starters = sorted(starters, key=lambda j: (problem.position[j], -value[j, t]))
        vice = max((j for j in starters if j != captain), key=lambda j: (value[j, t], problem.mean[j, t]))
        outfield = sorted((j for j in squad if j not in starters and problem.position[j] != 1),
                          key=lambda j: (-value[j, t], -problem.mean[j, t]))
        keeper = [j for j in squad if j not in starters and problem.position[j] == 1]
        played_chip = next((c for (c, s), col in chip.items() if s == t and on[col]), None)
        weeks.append(Week(gameweek, squad, starters, outfield + keeper, captain, vice,
                          [j for j in range(n) if on[B[j, t]]], [j for j in range(n) if on[D[j, t]]],
                          played_chip, 0, 0, round(float(x[bank[t]]))))
    replay(problem, weeks)
    return Plan(name or mode.name, mode.name, weeks, round(-float(result.fun), 3),
                "optimal" if result.status == 0 else result.message)


def pick_lineup(problem: Problem, squad: list[int], t: int, value: np.ndarray,
                max_per_match: int | None = None) -> tuple[list[int], int]:
    """Best XI and captain from a fixed squad for week `t` by `value`."""
    prog = _Program()
    S, C = {j: prog.var() for j in squad}, {j: prog.var() for j in squad}
    prog.add([(S[j], 1) for j in squad], 11, 11)
    for code, (low, high) in LIMITS.items():
        prog.add([(S[j], 1) for j in squad if problem.position[j] == code], low, high)
    prog.add([(C[j], 1) for j in squad], 1, 1)
    for j in squad:
        prog.add([(C[j], 1), (S[j], -1)], upper=0)
        prog.gain(S[j], (1 - BENCH_WEIGHT) * value[j])
        prog.gain(C[j], value[j])
    for members in problem.matches.get(t, []) if max_per_match else []:
        inside = [j for j in members if j in S]
        if len(inside) > max_per_match:
            prog.add([(S[j], 1) for j in inside], upper=max_per_match)
    on = prog.solve(TIME_LIMIT).x > 0.5
    return [j for j in squad if on[S[j]]], next(j for j in squad if on[C[j]])


def replay(problem: Problem, weeks: list[Week]) -> None:
    """Set each week's free transfers and hits by FPL's rules from its moves."""
    free = problem.start.free_transfers
    for week in weeks:
        week.free_transfers = free
        moves = len(week.buy)
        if week.chip in ("wildcard", "freehit"):
            week.hits = 0
        else:
            week.hits = max(moves - free, 0)
            free = min(MAX_FREE_TRANSFERS, max(free - moves, 0) + 1)
