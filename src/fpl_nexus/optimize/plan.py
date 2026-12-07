"""FPL Nexus transfer and chip plans over one to six gameweeks (shadow).

    python -m fpl_nexus.optimize --state current-state.json --horizon 6

Each mode solves its own plan, plus alternatives with different first-week
moves. Every plan is checked for legality and re-scored on the same
simulated draws. Each mode then takes the plan that ranks first by its own
measure: safe by the 10th percentile of the horizon total, balanced by the
mean, aggressive by the 90th percentile. "roll" makes no moves and plays
only pinned chips; gains are measured against it. Only the first week's
moves are a decision: the later weeks are revisited every gameweek.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from fpl_nexus.advisor.optimizer import DIFFERENTIAL_TILT

from . import legal, rescore
from .problem import CHIP_NAMES, Problem, load
from .solver import MODES, TIME_LIMIT, Plan, Week, solve

MODEL_NAME = "nexus-plan-v1"
HORIZON = 6
SIMS = 3000
ALTERNATIVES = 2


def signature(plan: Plan) -> tuple:
    return tuple((tuple(w.squad), tuple(w.starters), w.captain, w.vice, w.chip, tuple(w.buy)) for w in plan.weeks)


def candidates(problem: Problem, modes, *, alternatives: int = ALTERNATIVES, max_hits: int = 0,
               tilt: float = 0.0, pinned: dict[str, int] | None = None, auto_chips: bool = True,
               time_limit: float = TIME_LIMIT) -> list[Plan]:
    """The baseline, then each mode's best plan and alternatives; duplicates merged."""
    roll = solve(problem, MODES["balanced"], freeze=True, pinned=pinned, name="roll", time_limit=time_limit)
    if roll is None:
        raise ValueError("No legal lineup can be picked from the current squad.")
    plans, seen = [roll], {signature(roll): roll}
    for mode in modes:
        exclude: list[frozenset] = []
        for k in range(alternatives):
            plan = solve(problem, mode, max_hits=max_hits, tilt=tilt, pinned=pinned, auto_chips=auto_chips,
                         exclude=exclude, name=f"{mode.name}-{k + 1}", time_limit=time_limit)
            if plan is None:
                break
            exclude.append(frozenset(plan.weeks[0].buy))
            key = signature(plan)
            if key in seen:
                seen[key].also.append(plan.name)
                continue
            seen[key] = plan
            plans.append(plan)
    return plans


def evaluate(problem: Problem, plans: list[Plan], max_hits: int = 0) -> list[dict]:
    """Legality and simulated totals for each plan; the first plan is the baseline."""
    weekly = [rescore.plan_points(problem, plan) for plan in plans]
    return [{"plan": plan, "issues": legal.check(problem, plan, max_hits),
             "simulated": rescore.summarize(points, weekly[0])} for plan, points in zip(plans, weekly)]


def choose(results: list[dict], modes) -> dict[str, dict]:
    """Per mode, the legal plan its measure ranks first (the baseline wins ties)."""
    fine = [r for r in results if not r["issues"]]
    return {mode.name: max(fine, key=lambda r: r["simulated"][mode.utility]) for mode in modes} if fine else {}


# --- text --------------------------------------------------------------------


def who(problem: Problem, j: int) -> str:
    return f"{problem.name[j]} ({problem.club_name.get(int(problem.club[j]), '?')})"


def pairs(problem: Problem, out: list[int], into: list[int]) -> list[tuple[int, int]]:
    """Sales and purchases paired by position, dearest first."""
    def order(players):
        return sorted(players, key=lambda j: (problem.position[j], -problem.price[j]))
    return list(zip(order(out), order(into)))


def move_text(problem: Problem, out: list[int], into: list[int]) -> str:
    return "; ".join(f"{who(problem, o)} -> {who(problem, i)} {problem.price[i] / 10:.1f}m"
                     for o, i in pairs(problem, out, into)) or "-"


def week_lines(problem: Problem, week: Week, before: set[int], simulated: float) -> list[str]:
    chip = f", {CHIP_NAMES[week.chip]}" if week.chip else ""
    head = (f"  GW{week.gameweek}: {week.free_transfers} free, {week.hits} hit(s){chip}; "
            f"bank {week.bank / 10:.1f}m; simulated {simulated:.1f}")
    lines = [head]
    if week.chip == "freehit":
        lines.append("    Free Hit: " + move_text(problem, sorted(before - set(week.squad)),
                                                     sorted(set(week.squad) - before)))
    else:
        lines.append("    moves: " + move_text(problem, week.sell, week.buy))
    lines.append(f"    captain {problem.name[week.captain]}, vice {problem.name[week.vice]}; XI: "
                 + ", ".join(problem.name[j] for j in week.starters))
    lines.append("    bench: " + ", ".join(problem.name[j] for j in week.bench))
    return lines


SHORT = {"wildcard": "WC", "freehit": "FH", "bboost": "BB", "3xc": "TC"}


def chips_text(plan: Plan) -> str:
    return " ".join(f"{SHORT[w.chip]}{w.gameweek}" for w in plan.weeks if w.chip) or "-"


def print_report(problem: Problem, results: list[dict], chosen: dict, sims: int) -> None:
    start = problem.start
    chips = ", ".join(f"{CHIP_NAMES[c]} (by GW{last})" for c, last in start.chips.items()) or "none"
    print(f"{MODEL_NAME}: GW{problem.weeks[0]}-GW{problem.weeks[-1]}, {start.free_transfers} free transfers, "
          f"bank {start.bank / 10:.1f}m, chips {chips}; {len(problem)} candidates, {sims} draws per week")
    for note in start.notes + problem.notes:
        print(f"  note: {note}")
    print(f"\n  {'plan':<14}{'mean':>7}{'10-90%':>10}{'vs roll':>14}{'better':>8}  {'chips':<12}first-week moves")
    for r in results:
        plan, s = r["plan"], r["simulated"]
        gain = f"{s['gain']:+.1f} +/-{2 * s['gain_se']:.1f}" if plan.name != "roll" else ""
        better = f"{s['better']:.0%}" if plan.name != "roll" else ""
        flag = "" if not r["issues"] else "  ILLEGAL"
        print(f"  {plan.name:<14}{s['mean']:>7.1f}{s['p10']:>5.0f}-{s['p90']:<4.0f}{gain:>14}{better:>8}  "
              f"{chips_text(plan):<12}{move_text(problem, plan.weeks[0].sell, plan.weeks[0].buy)}{flag}")
        for issue in r["issues"]:
            print(f"      {issue}")
    print("\n  roll: no moves, pinned chips only. vs roll: mean gain over the horizon +/- 2 standard errors;"
          " better: share of draws the plan beats roll.\n  Chips: TC Triple Captain, FH Free Hit, WC Wildcard,"
          " BB Bench Boost, with the gameweek.")
    shown = set()
    for name, r in chosen.items():
        mode = MODES[name]
        print(f"\n{name} ({mode.description}): {r['plan'].name}")
        if r["plan"].name in shown:
            print("  (shown above)")
            continue
        shown.add(r["plan"].name)
        squad = {problem.index(pid) for pid in start.squad}
        for week, mean in zip(r["plan"].weeks, r["simulated"]["weekly_mean"]):
            for line in week_lines(problem, week, squad, mean):
                print(line)
            if week.chip != "freehit":
                squad = (squad - set(week.sell)) | set(week.buy)


def to_json(problem: Problem, results: list[dict], chosen: dict) -> dict:
    def names(players):
        return [problem.name[j] for j in players]

    return {
        "model": MODEL_NAME, "weeks": problem.weeks, "free_transfers": problem.start.free_transfers,
        "bank": problem.start.bank, "chips": problem.start.chips, "notes": problem.start.notes + problem.notes,
        "forecast_inputs": problem.forecast_inputs,
        "chosen": {mode: r["plan"].name for mode, r in chosen.items()},
        "plans": [{
            "plan": r["plan"].name, "mode": r["plan"].mode, "also": r["plan"].also, "status": r["plan"].status,
            "objective": r["plan"].objective, "issues": r["issues"], "simulated": r["simulated"],
            "weeks": [{"gameweek": w.gameweek, "chip": w.chip, "free_transfers": w.free_transfers,
                       "hits": w.hits, "bank": w.bank, "sell": names(w.sell), "buy": names(w.buy),
                       "captain": problem.name[w.captain], "vice": problem.name[w.vice],
                       "starters": names(w.starters), "bench": names(w.bench),
                       "squad_ids": [int(problem.player_id[j]) for j in w.squad]} for w in r["plan"].weeks],
        } for r in results],
    }


def parse_chips(values: list[str]) -> dict[str, int]:
    pinned = {}
    for value in values:
        chip, _, gameweek = value.partition(":")
        if chip not in CHIP_NAMES or not gameweek.isdigit():
            raise SystemExit(f"--chip takes CHIP:GW with CHIP one of {sorted(CHIP_NAMES)}, e.g. 3xc:16")
        pinned[chip] = int(gameweek)
    return pinned


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus multi-week transfer and chip plans (shadow).")
    parser.add_argument("--state", default="current-state.json", help="the advisor's state file")
    parser.add_argument("--horizon", type=int, default=HORIZON, choices=range(1, 7), metavar="1-6")
    parser.add_argument("--mode", action="append", choices=sorted(MODES), help="default: all three")
    parser.add_argument("--sims", type=int, default=SIMS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--alternatives", type=int, default=ALTERNATIVES, help="plans searched per mode")
    parser.add_argument("--free-transfers", type=int, help="override the state's count for the open deadline")
    parser.add_argument("--bank", type=int, help="override the bank, in tenths of a million")
    parser.add_argument("--max-hits", type=int, default=0, help="hits allowed per week (default none)")
    parser.add_argument("--chip", action="append", default=[], help="pin a chip, e.g. 3xc:16 or freehit:18")
    parser.add_argument("--no-chips", action="store_true", help="play only pinned chips")
    parser.add_argument("--tilt", type=float, help="ownership tilt (default: the state's strategy)")
    parser.add_argument("--time-limit", type=float, default=TIME_LIMIT, help="seconds per solve")
    parser.add_argument("--json", help="also write the plans to this file")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # player names are not all ASCII
    state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    tilt = args.tilt if args.tilt is not None else (
        DIFFERENTIAL_TILT if state.get("strategy") == "differential" else 0.0)
    modes = [MODES[name] for name in (args.mode or MODES)]
    from fpl_nexus.db.connection import get_connection

    began = time.perf_counter()
    with get_connection() as conn:
        problem = load(conn, state, args.horizon, args.sims, args.seed, args.free_transfers, args.bank)
    loaded = time.perf_counter()
    plans = candidates(problem, modes, alternatives=args.alternatives, max_hits=args.max_hits, tilt=tilt,
                       pinned=parse_chips(args.chip), auto_chips=not args.no_chips, time_limit=args.time_limit)
    results = evaluate(problem, plans, args.max_hits)
    chosen = choose(results, modes)
    print_report(problem, results, chosen, args.sims)
    print(f"\n({loaded - began:.0f} s to forecast and simulate, {time.perf_counter() - loaded:.0f} s to plan; "
          f"ownership tilt {tilt})")
    if args.json:
        Path(args.json).write_text(json.dumps(to_json(problem, results, chosen), indent=2), encoding="utf-8")
