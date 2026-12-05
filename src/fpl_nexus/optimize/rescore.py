"""Re-score plans on simulated gameweeks: substitutions, armbands, chips and hits.

The XI, bench order and armbands are fixed before the deadline, as in the
game; the simulation then decides who plays. A starter who does not play
is replaced by the first bench player who did, in bench order, if the
formation stays legal. The keeper is replaced only by the reserve keeper.
The vice takes the armband (and a Triple Captain) when the captain does
not play. Every plan is scored on the same draws, so differences between
plans are far more precise than either total.
"""

from __future__ import annotations

import numpy as np

from fpl_nexus.advisor.optimizer import START_LIMITS
from fpl_nexus.advisor.rules import HIT_COST

from .problem import POSITIONS, Problem
from .solver import Plan, Week

MINIMUM = {code: START_LIMITS[name][0] for code, name in POSITIONS.items()}


def xi_points(points: np.ndarray, played: np.ndarray, position: np.ndarray,
              starters: list[int], bench: list[int]) -> np.ndarray:
    """The XI's points per draw after automatic substitutions."""
    score = points[starters].astype(np.int32)
    on = played[starters].copy()
    slots = position[starters]
    keeper = int(np.flatnonzero(slots == 1)[0])
    reserve = bench[-1]
    swap = ~on[keeper] & played[reserve]
    score[keeper] = np.where(swap, points[reserve], score[keeper])
    on[keeper] |= swap
    counts = {code: np.full(points.shape[1], int((slots == code).sum())) for code in (2, 3, 4)}
    for sub in bench[:-1]:
        kind = int(position[sub])
        ready = played[sub].copy()
        for slot in np.flatnonzero(slots != 1):
            kind_out = int(slots[slot])
            take = ready & ~on[slot] & ((kind_out == kind) | (counts[kind_out] > MINIMUM[kind_out]))
            score[slot] = np.where(take, points[sub], score[slot])
            on[slot] |= take
            counts[kind_out] = counts[kind_out] - take
            counts[kind] = counts[kind] + take
            ready &= ~take
    return score.sum(axis=0)


def week_points(problem: Problem, week: Week, t: int) -> np.ndarray:
    points, played = problem.points[:, t], problem.played[:, t]
    if week.chip == "bboost":
        total = points[week.squad].astype(np.int32).sum(axis=0)
    else:
        total = xi_points(points, played, problem.position, week.starters, week.bench)
    armband = np.where(played[week.captain], points[week.captain],
                       np.where(played[week.vice], points[week.vice], 0)).astype(np.int32)
    extra = 2 if week.chip == "3xc" else 1
    return total + extra * armband - HIT_COST * week.hits


def plan_points(problem: Problem, plan: Plan) -> np.ndarray:
    """Points per week and draw: (weeks, draws)."""
    return np.stack([week_points(problem, week, t) for t, week in enumerate(plan.weeks)])


def summarize(weekly: np.ndarray, baseline: np.ndarray | None = None) -> dict:
    total = weekly.sum(axis=0)
    out = {"mean": float(total.mean()), "sd": float(total.std()),
           "p10": float(np.percentile(total, 10)), "p50": float(np.percentile(total, 50)),
           "p90": float(np.percentile(total, 90)), "weekly_mean": weekly.mean(axis=1).round(2).tolist()}
    if baseline is not None:
        base = baseline.sum(axis=0)
        difference = total - base
        out["gain"] = float(difference.mean())
        out["gain_se"] = float(difference.std() / np.sqrt(len(difference)))
        out["better"] = float((difference > 0).mean() + 0.5 * (difference == 0).mean())
        out["first_week_gain"] = float((weekly[0] - baseline[0]).mean())
    return out
