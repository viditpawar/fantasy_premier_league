"""Is a plan legal? A replay of every week by FPL's rules, independent of the solver.

It starts from the confirmed squad, bank and free transfers. Each week it
applies the moves, prices them at what FPL charges and pays, counts free
transfers and hits, checks chips and the Free Hit budget, and validates
the XI with the advisor's lineup check. It shares only the rule constants
with the solver, so a modelling slip there shows up here.
"""

from __future__ import annotations

from collections import Counter

from fpl_nexus.advisor.optimizer import CLUB_LIMIT, SQUAD_SHAPE
from fpl_nexus.advisor.rules import MAX_FREE_TRANSFERS, validate_lineup

from .problem import POSITIONS, Problem
from .solver import Plan

MAX_MOVES = 20   # FPL's cap on transfers in one gameweek without a Wildcard or Free Hit


def squad_issues(problem: Problem, squad: set[int], allowance: Counter) -> list[str]:
    """Shape and club limits; a club may stay above three only at its starting count."""
    issues = []
    shape = Counter(POSITIONS[int(problem.position[j])] for j in squad)
    if len(squad) != 15 or shape != Counter(SQUAD_SHAPE):
        issues.append(f"squad shape {dict(shape)} is not 2 GKP, 5 DEF, 5 MID, 3 FWD")
    for club, count in Counter(int(problem.club[j]) for j in squad).items():
        if count > max(CLUB_LIMIT, allowance[club]):
            issues.append(f"{count} players from {problem.club_name.get(club, club)}")
    return issues


def lineup_issues(problem: Problem, week) -> list[str]:
    squad = set(week.squad)
    issues = []
    try:
        players = [{"player_id": int(problem.player_id[j]), "position": POSITIONS[int(problem.position[j])]}
                   for j in week.starters + week.bench]
        counts = Counter(POSITIONS[int(problem.position[j])] for j in week.starters)
        lineup = {"starters": [int(problem.player_id[j]) for j in week.starters],
                  "bench": [int(problem.player_id[j]) for j in week.bench],
                  "formation": f"{counts['DEF']}-{counts['MID']}-{counts['FWD']}"}
        if set(week.starters + week.bench) != squad:
            raise ValueError("the XI and bench are not the playing squad")
        validate_lineup(players, lineup)
    except ValueError as error:
        issues.append(str(error))
    if week.captain == week.vice or not {week.captain, week.vice} <= set(week.starters):
        issues.append("captain and vice must be two different starters")
    return issues


def check(problem: Problem, plan: Plan, max_hits: int = 0) -> list[str]:
    """Every rule the plan breaks, as text; an empty list means legal."""
    start = problem.start
    issues: list[str] = []
    if [week.gameweek for week in plan.weeks] != problem.weeks:
        return [f"plan weeks {[w.gameweek for w in plan.weeks]} do not match {problem.weeks}"]
    squad = {problem.index(pid) for pid in start.squad}
    fetch = {j: int(problem.sell[j]) for j in squad}     # what each player raises when sold
    allowance = Counter(int(problem.club[j]) for j in squad)
    bank, free, used = start.bank, start.free_transfers, set()
    for t, week in enumerate(plan.weeks):
        found: list[str] = []
        fail = found.append
        chip = week.chip
        if chip is not None:
            if chip == start.active_chip and t == 0:
                pass
            elif chip not in start.chips:
                fail(f"{chip} is not available")
            elif week.gameweek > start.chips[chip]:
                fail(f"{chip} expired after GW{start.chips[chip]}")
            if chip in used:
                fail(f"{chip} played twice")
            used.add(chip)
        buy, sell = set(week.buy), set(week.sell)
        if len(buy) != len(week.buy) or len(sell) != len(week.sell):
            fail("a player is listed twice in the moves")
        if not sell <= squad:
            fail("sells a player who is not in the squad")
        if buy & squad:
            fail("buys a player already in the squad")
        if Counter(int(problem.position[j]) for j in buy) != Counter(int(problem.position[j]) for j in sell):
            fail("moves must swap players of the same position")
        moves = len(buy)
        if chip == "freehit" and moves:
            fail("no permanent moves on a Free Hit week")
        hits = 0 if chip in ("wildcard", "freehit") else max(moves - free, 0)
        if chip not in ("wildcard", "freehit") and moves > MAX_MOVES:
            fail(f"{moves} moves; FPL allows {MAX_MOVES} without a chip")
        if hits > max_hits:
            fail(f"{hits} hit(s) when {max_hits} are allowed")
        if week.free_transfers != free or week.hits != hits:
            fail(f"transfer count: plan says {week.free_transfers} free and {week.hits} hits, "
                 f"the rules give {free} and {hits}")
        bank += sum(fetch[j] for j in sell & squad) - sum(int(problem.price[j]) for j in buy)
        if bank < 0:
            fail(f"overspends: bank {bank / 10:.1f}m")
        if week.bank != bank:
            fail(f"bank {week.bank} but the moves leave {bank}")
        squad = (squad - sell) | buy
        fetch.update({j: int(problem.price[j]) for j in buy})
        found += squad_issues(problem, squad, allowance)
        playing = set(week.squad)
        if chip == "freehit":
            found += [f"Free Hit: {text}" for text in squad_issues(problem, playing, Counter())]
            cost = sum(int(problem.price[j]) for j in playing - squad)
            if cost > bank + sum(fetch[j] for j in squad - playing):
                fail("the Free Hit squad is over budget")
        elif playing != squad:
            fail("the players picked are not the squad")
        found += lineup_issues(problem, week)
        issues += [f"GW{week.gameweek}: {text}" for text in found]
        if chip not in ("wildcard", "freehit"):
            free = min(MAX_FREE_TRANSFERS, max(free - moves, 0) + 1)
    return issues
