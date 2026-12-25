"""Whole-squad transfer plans: several free transfers together, or a Wildcard.

Single-move options cannot show combinations whose value depends on each
other (one sale funding another purchase, two suspended defenders replaced
together). This module selects the best legal 15 under a limit on incoming
players with an integer program over the same weekly scores, then re-scores
each plan with ``best_lineup`` so plans and single moves stay comparable.
Scores are the active ranking's units, never guaranteed points.
"""

from collections import Counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .model import (
    CAPTAIN_DIFFERENTIAL_MARGIN,
    MIN_GAIN,
    TRANSFER_TIE_MARGIN,
    armband,
    best_lineup,
    captain_order,
    lineup_evidence,
    reliable_minutes,
    week_score,
)
from .rules import available, legal_swap

SQUAD_SHAPE = {"GKP": 2, "DEF": 5, "MID": 5, "FWD": 3}
START_LIMITS = {"GKP": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
CLUB_LIMIT = 3
# Reserves score only through autosubs; a small weight prefers usable cover.
BENCH_WEIGHT = 0.1
# Candidate pool per position: best by score, plus cheap regulars that make
# a squad affordable.
POOL_BY_SCORE = 60
POOL_CHEAPEST = 10
PLAN_ALTERNATIVES = 3
# Keep a current player unless a replacement gains at least this much over
# the horizon. Picking the best of many noisy forecasts flatters new names,
# so near-ties go to the incumbent rather than to churn.
RETAIN_BONUS = 0.5
# A Wildcard must beat the best free-transfer plan by this much over the
# horizon before chip advice recommends it this week.
WILDCARD_MARGIN = 5.0
# Differential strategy: when choosing players, a 100%-owned player's weekly
# score counts this many points less (a 20%-owned one 0.2 less). Reported
# gains stay real predicted points; the tilt only breaks near-ties toward
# players the field does not own.
DIFFERENTIAL_TILT = 1.0
# The ownership-tilted Wildcard may give up at most this much predicted score
# over the horizon against the plain Wildcard with the same constraints.
DIFFERENTIAL_PLAN_COST = 4.0


def buyable(player: dict, target: int) -> bool:
    """Same safety bar as single moves: available, a fixture, real minutes."""
    profile = player.get("performance") or {}
    return (
        available(player)
        and player.get("chance_of_playing_next_round") in (None, 100)
        and player.get("next_gameweek_fixture_count", 0) > 0
        and (profile.get("sample_matches") or 0) >= 3
        and (profile.get("recent_minutes") or 0) >= 60
        and (player.get("evidence") or {}).get("supported", True)
    )


def doubtful_targets(squad: list[dict], players: list[dict], weeks: list[int], bank: int | None,
                     avoid_clubs: frozenset[int] = frozenset(), limit: int = 5) -> list[dict]:
    """Single moves for players whom only a 50-99% fitness flag keeps out of the search.

    `gain_if_fit` clears the coming week's flag; `gain_with_flag` keeps its
    discount. These are prompts to check late team news, never recommendations.
    """
    if bank is None:
        return []
    owned = {p["player_id"] for p in squad}

    def total(group):
        by_id = {p["player_id"]: p for p in group}
        lines = [best_lineup(group, gw) for gw in weeks]
        return sum(line["score"] + armband(by_id, line, gw) for line, gw in zip(lines, weeks))

    base, found = None, []
    for player in players:
        chance = player.get("chance_of_playing_next_round")
        profile = player.get("performance") or {}
        if (player["player_id"] in owned or player["team_id"] in avoid_clubs or player.get("news_override")
                or player.get("status") != "d" or chance is None or not 50 <= chance < 100
                or "predicted_points" not in profile):
            continue
        points = dict(profile["predicted_points"])
        points[weeks[0]] = points.get(weeks[0], 0.0) * 100 / chance
        fit = {**player, "status": "a", "chance_of_playing_next_round": 100,
               "performance": {**profile, "predicted_points": points}}
        if not buyable(fit, weeks[0]):
            continue
        base = total(squad) if base is None else base
        best = None
        for out in squad:
            if legal_swap(squad, out, fit, bank):
                gain = total([fit if p is out else p for p in squad]) - base
                if best is None or gain > best[0]:
                    best = gain, out
        if best and best[0] >= MIN_GAIN:
            gain, out = best
            found.append({"player_in": player["player"], "in_id": player["player_id"], "player_out": out["player"],
                          "out_id": out["player_id"], "chance": chance, "gain_if_fit": round(gain, 3),
                          "gain_with_flag": round(total([player if p is out else p for p in squad]) - base, 3)})
    return sorted(found, key=lambda row: -row["gain_if_fit"])[:limit]


def candidate_pool(
    players: list[dict],
    owned: set[int],
    target: int,
    weeks: list[int],
    avoid_clubs: frozenset[int] = frozenset(),
) -> list[dict]:
    """Buyable players; clubs the manager chose to avoid are never bought."""
    pool = []
    for position in SQUAD_SHAPE:
        group = [
            p
            for p in players
            if p["position"] == position
            and p["player_id"] not in owned
            and p["team_id"] not in avoid_clubs
            and buyable(p, target)
        ]
        by_score = sorted(group, key=lambda p: (-sum(week_score(p, gw) for gw in weeks), p["player_id"]))
        cheapest = sorted(group, key=lambda p: (p["now_cost"], p["player_id"]))
        chosen = {p["player_id"]: p for p in by_score[:POOL_BY_SCORE] + cheapest[:POOL_CHEAPEST]}
        pool.extend(chosen.values())
    return pool


def solve_squad(
    squad: list[dict],
    pool: list[dict],
    weeks: list[int],
    bank: int,
    max_new: int | None,
    exclude: list[set[int]] = (),
    tilt: float = 0.0,
) -> list[dict] | None:
    """Best 15 by weekly best-XI score; ``max_new=None`` means a Wildcard.

    ``tilt`` lowers each player's weekly score by tilt x ownership share for
    selection only (see DIFFERENTIAL_TILT).
    """
    players = squad + pool
    n, g = len(players), len(weeks)
    forecasts = np.array([[week_score(p, gw) for gw in weeks] for p in players])
    scores = forecasts
    if tilt:
        owned_share = np.array([(p.get("ownership") or 0.0) / 100 for p in players])
        scores = np.clip(scores - tilt * owned_share[:, None], 0.0, None)
    owned = {p["player_id"] for p in squad}
    price = np.array(
        [p["selling_price"] if p["player_id"] in owned else p["now_cost"] for p in players],
        dtype=float,
    )
    budget = bank + sum(p["selling_price"] for p in squad)
    # Variables: x[i] in squad; s[i, w] starter in week w at n + w*n + i;
    # c[i, w] captain in week w at n + g*n + w*n + i (the armband doubles).
    size = n + 2 * n * g
    cost = np.zeros(size)
    cost[:n] = -BENCH_WEIGHT * scores.sum(axis=1)
    cost[: len(squad)] -= RETAIN_BONUS
    for w in range(g):
        cost[n + w * n : n + (w + 1) * n] = -(1 - BENCH_WEIGHT) * scores[:, w]
        cost[n + g * n + w * n : n + g * n + (w + 1) * n] = -scores[:, w]

    rows, cols, vals, lower, upper = [], [], [], [], []

    def add(entries, lo, hi):
        row = len(lower)
        for col, val in entries:
            rows.append(row)
            cols.append(col)
            vals.append(val)
        lower.append(lo)
        upper.append(hi)

    for position, count in SQUAD_SHAPE.items():
        add([(i, 1) for i, p in enumerate(players) if p["position"] == position], count, count)
    for club in {p["team_id"] for p in players}:
        add([(i, 1) for i, p in enumerate(players) if p["team_id"] == club], 0, CLUB_LIMIT)
    add([(i, price[i]) for i in range(n)], 0, budget)
    if max_new is not None:
        add([(i, 1) for i in range(len(squad), n)], 0, max_new)
    for incoming in exclude:
        ids = [i for i, p in enumerate(players) if p["player_id"] in incoming]
        add([(i, 1) for i in ids], 0, len(ids) - 1)
    for w in range(g):
        base = n + w * n
        add([(base + i, 1) for i in range(n)], 11, 11)
        for position, (lo, hi) in START_LIMITS.items():
            add([(base + i, 1) for i, p in enumerate(players) if p["position"] == position], lo, hi)
        for i in range(n):
            add([(base + i, 1), (i, -1)], -np.inf, 0)
        armband = n + g * n + w * n
        add([(armband + i, 1) for i in range(n)], 1, 1)
        for i in range(n):
            add([(armband + i, 1), (base + i, -1)], -np.inf, 0)
        # If the preferred captain starts, only a clear upgrade can take
        # the armband. Use raw forecasts even in a differential search.
        for i, player in enumerate(players):
            if player.get("preferred_captain") and reliable_minutes(player, weeks[w]):
                close = [(armband + j, 1) for j in range(n) if j != i
                         and forecasts[j, w] <= forecasts[i, w]
                         + player.get("captain_margin", CAPTAIN_DIFFERENTIAL_MARGIN)]
                add([(base + i, 1), *close], 0, 1)

    matrix = coo_matrix((vals, (rows, cols)), shape=(len(lower), size)).tocsr()
    result = milp(
        cost,
        constraints=LinearConstraint(matrix, lower, upper),
        integrality=np.ones(size),
        bounds=Bounds(0, 1),
        options={"time_limit": 60},
    )
    if result.x is None:
        return None
    chosen = [players[i] for i in range(n) if result.x[i] > 0.5]
    return chosen if len(chosen) == 15 else None


def plan_moves(squad: list[dict], new_squad: list[dict]) -> list[dict]:
    """Pair sales and purchases by position, most expensive first."""
    kept = {p["player_id"] for p in new_squad}
    owned = {p["player_id"] for p in squad}
    moves = []
    for position in SQUAD_SHAPE:
        out = sorted(
            (p for p in squad if p["position"] == position and p["player_id"] not in kept),
            key=lambda p: -p["selling_price"],
        )
        inc = sorted(
            (p for p in new_squad if p["position"] == position and p["player_id"] not in owned),
            key=lambda p: -p["now_cost"],
        )
        for o, i in zip(out, inc):
            moves.append(
                {
                    "player_out": o["player"],
                    "player_in": i["player"],
                    "out_id": o["player_id"],
                    "in_id": i["player_id"],
                    "position": position,
                    "in_ownership": i.get("ownership"),
                }
            )
    return moves


def describe_plan(
    plan_id: str,
    kind: str,
    squad: list[dict],
    new_squad: list[dict],
    weeks: list[int],
    baseline: list[dict],
    bank: int,
) -> dict:
    target = weeks[0]
    # Keep squad order: retained players stay in place, buys take the sold slots.
    by_out = {m["out_id"]: m["in_id"] for m in plan_moves(squad, new_squad)}
    lookup = {p["player_id"]: p for p in new_squad}
    ordered = [lookup[by_out.get(p["player_id"], p["player_id"])] for p in squad]
    lineups = [best_lineup(ordered, gw) for gw in weeks]
    moves = plan_moves(squad, new_squad)
    by_id = {p["player_id"]: p for p in ordered}
    old = {p["player_id"]: p for p in squad}
    totals = [l["score"] + armband(by_id, l, gw) for l, gw in zip(lineups, weeks)]
    before = [b["score"] + armband(old, b, gw) for b, gw in zip(baseline, weeks)]
    gain = sum(totals) - sum(before)
    immediate = totals[0] - before[0]
    spent = sum(lookup[m["in_id"]]["now_cost"] for m in moves)
    sold = sum(p["selling_price"] for p in squad if p["player_id"] in {m["out_id"] for m in moves})
    path = []
    for gw, future in zip(weeks, lineups):
        captains = [p["player_id"] for p in captain_order(ordered, set(future["starters"]), gw)]
        path.append({"gameweek": gw, "starters": future["starters"], "bench": future["bench"],
                     "captain": captains[0] if captains else None, "vice": captains[1] if len(captains) > 1 else None})
    return {
        "plan_id": plan_id,
        "kind": kind,
        "transfers": len(moves),
        "moves": moves,
        "horizon_gain": round(gain, 3),
        "next_gameweek_gain": round(immediate, 3),
        "weekly_scores": [round(t, 3) for t in totals],
        "bank_after": bank + sold - spent,
        "club_counts": dict(Counter(p["team_id"] for p in ordered).most_common(3)),
        "lineup": lineup_evidence(ordered, target, lineups[0]),
        "captain_candidates": [
            p["player_id"] for p in captain_order(ordered, set(lineups[0]["starters"]), target)
        ],
        "squad_ids": [p["player_id"] for p in ordered],
        "lineup_path": path,
        # Purchases may fall outside the truncated candidate lists; describe
        # them here so a reply can cite real values for every new player.
        "incoming": [incoming_detail(lookup[m["in_id"]], weeks) for m in moves],
    }


def incoming_detail(player: dict, weeks: list[int]) -> dict:
    profile = player.get("performance") or {}
    return {
        "player_id": player["player_id"],
        "player": player["player"],
        "team": player.get("team"),
        "position": player["position"],
        "price": player["now_cost"],
        "ownership": player.get("ownership"),
        "scores": [round(week_score(player, gw), 3) for gw in weeks],
        "p60": profile.get("p60"),
        "minutes_per_fixture": profile.get("minutes_per_fixture"),
        "recent_minutes": profile.get("recent_minutes"),
        "recent_points": [r["total_points"] for r in player.get("recent_form", [])[:5]],
        "club_form": player.get("club_form"),
        "evidence": player.get("evidence"),
        "fixtures": [
            {k: f.get(k) for k in ("gameweek", "opponent", "was_home", "difficulty")}
            for f in player.get("upcoming_fixtures", [])
            if f["gameweek"] in weeks
        ],
    }


def ranked_transfers(decision: dict) -> list[dict]:
    """Eligible moves in choice order, including one contender per smaller budget.

    Use the existing transfer margin once for each *additional* move. Otherwise
    a large first upgrade can hide several marginal transfers. This is a
    tie-break, never a deduction from the reported forecast or an FPL hit.
    """
    unique = {}
    for option in decision.get("transfer_options", []):
        if option.get("eligible"):
            move = {k: option[k] for k in ("player_out", "player_in", "out_id", "in_id")}
            unique[(move["out_id"], move["in_id"])] = {
                **option, "kind": "transfer", "transfers": 1, "moves": [move]}
    for plan in (decision.get("squad_plans") or {}).get("plans", []):
        if plan["kind"] == "free_transfers" and plan.get("eligible"):
            key = tuple(sorted(plan["squad_ids"])) if "squad_ids" in plan else plan["plan_id"]
            if plan["transfers"] == 1:
                move = plan["moves"][0]
                key = (move["out_id"], move["in_id"])
            unique.setdefault(key, {**plan, "kind": "plan"})
    if not unique:
        return []
    options = list(unique.values())
    best = max(options, key=lambda o: (round(o["horizon_gain"] - TRANSFER_TIE_MARGIN * o["transfers"], 3),
                                       -o["transfers"]))
    # Single moves already prefer reliable cover inside their own tie margin.
    if best["transfers"] == 1:
        best = next(o for o in options if o["transfers"] == 1
                    and o["horizon_gain"] >= best["horizon_gain"] - TRANSFER_TIE_MARGIN)
    # Show the best option at each other transfer count before variants of
    # the same spend. Keep full lineups for scoring after the deadline.
    seen = {best["transfers"]}
    ranked, variants = [best], []
    for option in sorted(options, key=lambda o: -o["horizon_gain"]):
        if option is best:
            continue
        (variants if option["transfers"] in seen else ranked).append(option)
        seen.add(option["transfers"])
    ranked += variants[:max(0, PLAN_ALTERNATIVES + 1 - len(ranked))]
    # A near-tie settled by the other models (agents/brief.py `agreed_moves`).
    agreed = decision.get("agreed_moves")
    if agreed:
        ranked.sort(key=lambda o: {(m["out_id"], m["in_id"]) for m in o["moves"]} != set(agreed))
    return ranked


def squad_plans(
    squad: list[dict],
    players: list[dict],
    target: int,
    horizon: int,
    bank: int | None,
    free_transfers: int | None,
    wildcard_available: bool,
    active_chip: str | None = None,
    avoid_clubs: frozenset[int] = frozenset(),
    tilt: float = 0.0,
    *,
    free_hit_available: bool = False,
) -> dict:
    """Best free-transfer plans (up to the free allowance) and a Wildcard squad.

    With a Wildcard or Free Hit already active, moves are unlimited and the
    chip is spent, so the single unlimited plan is eligible by definition. A
    Free Hit squad lasts one gameweek, so it is optimised for that week only.
    """
    if bank is None:
        return {"plans": [], "note": "Unknown bank: plans need a confirmed state."}
    weeks = list(range(target, target + horizon))
    if active_chip in ("wildcard", "freehit"):
        if active_chip == "freehit":
            weeks = weeks[:1]
        owned = {p["player_id"] for p in squad}
        pool = candidate_pool(players, owned, target, weeks, avoid_clubs)
        baseline = [best_lineup(squad, gw) for gw in weeks]
        new_squad = solve_squad(squad, pool, weeks, bank, None)
        plans = []
        if new_squad is not None:
            kind = "wildcard" if active_chip == "wildcard" else "free_hit"
            plan = describe_plan(kind, kind, squad, new_squad, weeks, baseline, bank)
            plan["eligible"] = True
            plan["chip_already_active"] = True
            plans.append(plan)
            tilted = solve_squad(squad, pool, weeks, bank, None, tilt=tilt) if tilt else None
            if tilted is not None and {p["player_id"] for p in tilted} != {p["player_id"] for p in new_squad}:
                diff = describe_plan(f"{kind}-differential", kind, squad, tilted, weeks, baseline, bank)
                diff["cost_vs_wildcard"] = round(plan["horizon_gain"] - diff["horizon_gain"], 3)
                diff["eligible"] = diff["cost_vs_wildcard"] <= DIFFERENTIAL_PLAN_COST
                diff["chip_already_active"] = True
                plans.append(diff)
        return {
            "plans": plans,
            "pool_size": len(pool),
            "active_chip": active_chip,
            "note": f"The {active_chip} is already active: moves are free until the deadline. The plan is the best "
            "squad from the current one; horizon_gain compares it with keeping the current squad.",
        }
    owned = {p["player_id"] for p in squad}
    pool = candidate_pool(players, owned, target, weeks, avoid_clubs)
    baseline = [best_lineup(squad, gw) for gw in weeks]
    plans = []
    if free_transfers:
        seen_squads = set()
        # Excluding a three-buy package can just produce another three-buy
        # package. Search the lower allowances independently, without bans
        # on players who appeared in the larger plans.
        # All legal single moves are already compared by decision_context.
        for limit in [free_transfers, *range(free_transfers - 1, 1, -1)]:
            found = []
            for _ in range(PLAN_ALTERNATIVES if limit == free_transfers else 1):
                new_squad = solve_squad(squad, pool, weeks, bank, limit, found)
                if new_squad is None:
                    break
                ids = frozenset(p["player_id"] for p in new_squad)
                incoming = ids - owned
                if not incoming:
                    break
                found.append(incoming)
                if ids in seen_squads:
                    continue
                seen_squads.add(ids)
                plan = describe_plan(f"ft-{len(plans) + 1}", "free_transfers", squad, new_squad, weeks, baseline, bank)
                plan["eligible"] = (
                    plan["horizon_gain"] >= MIN_GAIN * plan["transfers"]
                    and plan["next_gameweek_gain"] >= 0.25
                )
                plans.append(plan)
    if wildcard_available:
        new_squad = solve_squad(squad, pool, weeks, bank, None)
        if new_squad is not None:
            plan = describe_plan("wildcard", "wildcard", squad, new_squad, weeks, baseline, bank)
            best_ft = max(
                (p["horizon_gain"] for p in plans if p["eligible"]), default=0.0
            )
            plan["gain_over_best_free_plan"] = round(plan["horizon_gain"] - best_ft, 3)
            plan["eligible"] = plan["gain_over_best_free_plan"] >= WILDCARD_MARGIN
            plans.append(plan)
            if tilt:
                tilted = solve_squad(squad, pool, weeks, bank, None, tilt=tilt)
                if tilted is not None and {p["player_id"] for p in tilted} != {p["player_id"] for p in new_squad}:
                    diff = describe_plan(
                        "wildcard-differential", "wildcard", squad, tilted, weeks, baseline, bank
                    )
                    diff["gain_over_best_free_plan"] = round(diff["horizon_gain"] - best_ft, 3)
                    diff["cost_vs_wildcard"] = round(plan["horizon_gain"] - diff["horizon_gain"], 3)
                    diff["eligible"] = (
                        diff["gain_over_best_free_plan"] >= WILDCARD_MARGIN
                        and diff["cost_vs_wildcard"] <= DIFFERENTIAL_PLAN_COST
                    )
                    plans.append(diff)
    if free_hit_available:
        hit_pool = candidate_pool(players, owned, target, weeks[:1], avoid_clubs)
        temporary = solve_squad(squad, hit_pool, weeks[:1], bank, None)
        if temporary is not None:
            plan = describe_plan("free-hit", "free_hit", squad, temporary, weeks[:1], baseline[:1], bank)
            plan["eligible"] = plan["next_gameweek_gain"] > max(
                (p["next_gameweek_gain"] for p in plans if p["kind"] == "free_transfers" and p["eligible"]), default=0)
            plans.append(plan)
    return {
        "plans": plans,
        "pool_size": len(pool),
        "wildcard_margin": WILDCARD_MARGIN,
        "avoided_club_ids": sorted(avoid_clubs),
        "differential_tilt": tilt,
        "differential_plan_cost": DIFFERENTIAL_PLAN_COST,
        "note": "Each plan is one complete set of moves made together. weekly_scores are the best XI plus the "
        "captain's second score, as single transfer_options are; horizon_gain "
        "compares the same totals with keeping the current squad. A Wildcard plan is eligible only when it "
        "beats the best eligible free-transfer plan by wildcard_margin.",
    }
