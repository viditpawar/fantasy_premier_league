"""FPL team scoring for one gameweek, shared by the decision ledger and the replays (audit V5).

The rules, as FPL applies them after the gameweek:

- **Automatic substitutions.** Each starter who played no minutes is replaced,
  in team order, by the highest-priority reserve who played and keeps the
  formation legal (1 keeper; 3-5 defenders; 2-5 midfielders; 1-3 forwards). The
  reserve keeper replaces only the keeper. One minute counts as playing.
  Because a 15-man squad holds exactly 5 defenders, 5 midfielders and 3
  forwards, the maximums never bind, so processing reserves in bench order
  gives the same XI (checked on 200,000 random gameweeks).
- **Armband.** The captain's points count twice (three times with Triple
  Captain), negative points included. If the captain did not play (or is not in
  the final XI), the vice-captain gets the armband if he played; otherwise nobody.
- **Bench Boost.** All 15 players score; there are no automatic substitutions.
- **Transfers.** Each transfer beyond the free ones costs 4 points; none under a
  Wildcard or Free Hit.
- **Blanks and doubles.** A player with no fixture has 0 minutes and is
  substituted; a double gameweek's points and minutes are summed per player.
"""

from __future__ import annotations

import math
from itertools import product

LIMITS = {"GKP": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
HIT = 4
CHIPS = ("wildcard", "free_hit", "bench_boost", "triple_captain")


def valid_xi(positions: list[str]) -> bool:
    counts = {p: positions.count(p) for p in LIMITS}
    return len(positions) == 11 and all(low <= counts[p] <= high for p, (low, high) in LIMITS.items())


def autosub(starters: list[int], bench: list[int], position: dict[int, str], minutes: dict[int, int]) -> list[int]:
    """The XI after FPL's automatic substitutions (see the module notes)."""
    xi = list(starters)
    used: set[int] = set()
    for out in [p for p in starters if minutes.get(p, 0) == 0]:
        for sub in bench:
            if sub in used or minutes.get(sub, 0) == 0:
                continue
            if (position[out] == "GKP") != (position[sub] == "GKP"):
                continue
            trial = [sub if p == out else p for p in xi]
            if valid_xi([position[p] for p in trial]):
                xi, used = trial, used | {sub}
                break
    return xi


def hit_cost(transfers: int, free_transfers: int | None, chip: str | None = None) -> int | None:
    """Points deducted for the transfers; None when the free transfers are unknown."""
    if chip in ("wildcard", "free_hit") or transfers == 0:
        return 0
    if free_transfers is None:
        return None
    return HIT * max(0, transfers - free_transfers)


def lineup_points(starters: list[int], bench: list[int], captain: int | None, vice: int | None,
                  position: dict[int, str], points: dict[int, int], minutes: dict[int, int],
                  multiplier: int = 2, bench_boost: bool = False) -> dict:
    """Gross points for a lineup: substitutions (or Bench Boost), then the armband."""
    xi = list(starters) + list(bench) if bench_boost else autosub(starters, bench, position, minutes)
    armband = captain if captain in xi and minutes.get(captain, 0) > 0 else (
        vice if vice in xi and minutes.get(vice, 0) > 0 else None)
    total = sum(points.get(p, 0) for p in xi)
    if armband is not None:
        total += (multiplier - 1) * points.get(armband, 0)
    return {"points": total, "xi": xi, "armband": armband,
            "bench_points": sum(points.get(p, 0) for p in bench if p not in xi)}


def best_xi(squad: list[int], position: dict[int, str], points: dict[int, int], multiplier: int = 2,
            bench_boost: bool = False, *, minutes: dict[int, int] | None = None,
            preferred: tuple[int, ...] = ()) -> dict:
    """Best legal XI in hindsight. Break ties by retaining as many fielded players as possible.

    With minutes available, a non-player cannot keep a negative-scoring player
    on the bench if FPL would automatically substitute him. Within each position
    fill with players who appeared first. Any remaining forced substitution
    changes formation to another one considered below.
    """
    def played(i):
        return minutes is None or minutes.get(i, 0) > 0

    def score(xi, formation):
        captain = max((i for i in xi if played(i)), key=lambda i: points.get(i, 0), default=None)
        total = sum(points.get(i, 0) for i in xi) + (multiplier - 1) * points.get(captain, 0)
        return {"points": total, "xi": xi, "formation": formation, "captain": captain}

    if bench_boost:
        return score(list(squad), "bench boost")
    by_position = {
        p: sorted((i for i in squad if position[i] == p),
                  key=lambda i: (not played(i), -points.get(i, 0), i not in preferred))
        for p in LIMITS
    }
    best = {"points": -math.inf, "xi": []}
    for d, m, f in product(range(3, 6), range(2, 6), range(1, 4)):
        if 1 + d + m + f != 11 or len(by_position["DEF"]) < d or len(by_position["MID"]) < m or len(by_position["FWD"]) < f:
            continue
        xi = by_position["GKP"][:1] + by_position["DEF"][:d] + by_position["MID"][:m] + by_position["FWD"][:f]
        if minutes is not None and autosub(xi, [i for i in squad if i not in xi], position, minutes) != xi:
            continue
        candidate = score(xi, f"{d}-{m}-{f}")
        if (candidate["points"], len(set(xi).intersection(preferred))) > (
                best["points"], len(set(best["xi"]).intersection(preferred))):
            best = candidate
    return best
