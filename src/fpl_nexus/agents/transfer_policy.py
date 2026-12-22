"""Frozen four-week comparisons of spending or saving the current transfer."""
from __future__ import annotations

import numpy as np

from fpl_nexus.advisor.model import week_score
from fpl_nexus.advisor.optimizer import ranked_transfers
from fpl_nexus.advisor.rules import HIT_COST
from fpl_nexus.optimize import legal, solver
from fpl_nexus.optimize.problem import POSITIONS, Problem, select_pool, start_from_state


def _problem(context, state, players, moves):
    target = context["for_gameweek"]
    weeks = list(range(target, target + context["decision"]["horizon"]))
    start = start_from_state(state, target)
    required = set(start.squad) | {m["in_id"] for m in moves}
    pool = [p for p in players if p["player_id"] in required or (
        p["team"] not in context["avoid_clubs"] and p["status"] == "a" and p["evidence"]["supported"]
        and (p["performance"].get("recent_minutes") or 0) >= 60
        and (p["performance"].get("sample_matches") or 0) >= 3)]
    position_code = {name: code for code, name in POSITIONS.items()}
    positions = np.array([position_code[p["position"]] for p in pool])
    prices = np.array([p["now_cost"] for p in pool])
    means = np.array([[week_score(p, w) for w in weeks] for p in pool])
    ids = np.array([p["player_id"] for p in pool])
    selected = select_pool(positions, prices, means, np.zeros_like(means), np.isin(ids, list(required)))
    ids, prices, means = ids[selected], prices[selected], means[selected]
    return Problem(weeks=weeks, start=start, player_id=ids, name=[pool[i]["player"] for i in selected],
                   position=positions[selected], club=np.array([pool[i]["team_id"] for i in selected]),
                   price=prices, sell=np.array([start.selling.get(int(pid), int(price)) for pid, price in zip(ids, prices)]),
                   owned=np.isin(ids, start.squad), ownership=np.zeros(len(ids)), mean=means, sd=np.zeros_like(means))


def _snapshot(problem, plan):
    def ids(indices):
        return [int(problem.player_id[i]) for i in indices]

    path = []
    for t, w in enumerate(plan.weeks):
        scorers = w.squad if w.chip == "bboost" else w.starters
        points = problem.mean[scorers, t].sum() + problem.mean[w.captain, t] * (2 if w.chip == "3xc" else 1)
        path.append({"gameweek": w.gameweek, "chip": w.chip, "starters": ids(w.starters), "bench": ids(w.bench),
                     "captain": int(problem.player_id[w.captain]), "vice": int(problem.player_id[w.vice]),
                     "positions": {str(problem.player_id[i]): POSITIONS[problem.position[i]] for i in w.squad},
                     "buy": ids(w.buy), "sell": ids(w.sell), "free_transfers": w.free_transfers, "bank": w.bank,
                     "hits": w.hits, "expected_net": round(float(points) - HIT_COST * w.hits, 3)})
    return {"weeks": path, "solver_status": plan.status, "expected_net": round(sum(w["expected_net"] for w in path), 3)}


def public_comparison(policy):
    """Website fields only. Detailed lineups, budget and solver inputs stay private."""
    return {"summary": policy["summary"], "status": policy["status"], "moves": policy["moves"],
            "confirmed": policy["confirmed"], "free_transfers": policy["inputs"]["free_transfers"],
            "horizon": len(policy["inputs"]["weeks"]), "missing": policy["missing"],
            "rows": [{k: s[k] for k in ("free_hit", "policy", "expected_net", "solver_status")}
                     for s in policy["scenarios"]]}


def compare(context, state, players):
    if not state or not context["state_verified"] or context.get("active_chip"):
        return {"status": "skipped", "summary": "A current pre-chip squad is required."}
    if context["ranking_policy"].get("selected") != "learned":
        return {"status": "skipped", "summary": "A gated points forecast is required."}
    decision = context["decision"]
    ranked = ranked_transfers(decision)
    moves = ranked[0]["moves"] if ranked else []
    if not moves and context["free_transfers"] and decision["transfer_options"]:
        moves = [max(decision["transfer_options"], key=lambda opt: opt["horizon_gain"])]
    problem = _problem(context, state, players, moves)
    start = problem.start
    original = set(start.squad)
    moved = (original - {m["out_id"] for m in moves}) | {m["in_id"] for m in moves}
    expiry = start.chips.get("freehit")
    dates = [None]
    if expiry is not None and expiry <= problem.weeks[-1]:
        dates = [w for w in problem.weeks if w <= expiry and (w != start.gameweek or not state["transfers"]["made"])]
    scenarios = []
    missing = []
    for date in dates:
        for policy, squad in (("roll", original), ("transfer", moved)):
            if policy == "transfer" and (not moves or date == start.gameweek):
                continue
            plan = solver.solve(problem, first_squad=squad, pinned={"freehit": date} if date else None,
                                time_limit=12)
            if plan is None or legal.check(problem, plan):
                missing.append({"free_hit": date, "policy": policy})
                continue
            scenarios.append({"free_hit": date, "policy": policy, **_snapshot(problem, plan)})
    if not scenarios:
        return {"status": "warn", "summary": "No feasible policy comparison available.", "missing": missing}
    # Select the paths now; the scorer must never choose them using actual outcomes.
    best = {policy: max((s for s in scenarios if s["policy"] == policy), key=lambda s: s["expected_net"])
            for policy in sorted({s["policy"] for s in scenarios})}
    winner = max(best.values(), key=lambda s: s["expected_net"])
    description = ", ".join(f"{m['player_out']} to {m['player_in']}" for m in moves)
    message = f"Highest projected plan compared: {description if winner['policy'] == 'transfer' else 'roll'}"
    if winner["free_hit"]:
        message += f", Free Hit in GW{winner['free_hit']}"
    message += f" ({winner['expected_net']:.2f} expected net points over {len(problem.weeks)} weeks)."
    if len(best) == 2:
        message += f" {description} versus rolling: {best['transfer']['expected_net'] - best['roll']['expected_net']:+.2f}."
    limited = any(s["solver_status"] != "optimal" for s in scenarios)
    if limited:
        message += " The solver reached its time limit on some plans."
    if missing:
        message += " Some scenarios could not be solved."
    confirmed = state.get("free_transfers_confirmed", True)
    if not confirmed:
        message += f" Conditional on {start.free_transfers} free transfer{'s' if start.free_transfers != 1 else ''}."
    inputs = {"weeks": problem.weeks, "start_squad": start.squad, "bank": start.bank,
              "free_transfers": start.free_transfers, "chips": start.chips, "max_hits": 0,
              "pool_columns": ["player_id", "position", "club", "price", "sell", "expected_points"],
              "pool": [[int(pid), int(pos), int(club), int(price), int(sell), forecast.tolist()]
                       for pid, pos, club, price, sell, forecast in zip(
                           problem.player_id, problem.position, problem.club, problem.price, problem.sell, problem.mean)]}
    return {"status": "warn" if missing or not confirmed or limited else "ok", "inputs": inputs, "summary": message,
            "moves": description, "scenarios": scenarios, "missing": missing, "confirmed": confirmed,
            "selected_dates": {policy: s["free_hit"] for policy, s in best.items()},
            "model_selected_transfer": bool(ranked)}
