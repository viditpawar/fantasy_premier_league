"""Deterministic forecast × optimizer comparison on complete prospective runs."""

import json
from datetime import datetime

import numpy as np

from fpl_nexus.advisor.optimizer import solve_squad
from fpl_nexus.evaluate import backtest, forecast_runs, ledger
from fpl_nexus.evaluate.team_points import lineup_points
from fpl_nexus.optimize import legal, solver
from fpl_nexus.optimize.problem import POSITIONS, Problem, Start, select_pool

HORIZON = 4
MIN_WEEKS = 10
CELLS = {
    "A": ("learned", "champion"), "B": ("learned", "advanced"),
    "C": ("nexus", "champion"), "D": ("nexus", "advanced"),
    "E": ("ensemble", "champion"), "F": ("ensemble", "advanced"),
    "G": ("blend", "advanced"),
}
SOURCES = ("learned", "nexus", "ensemble")


def signature(fixtures: list[dict], weeks: list[int]) -> tuple:
    def time_value(row, name):
        if f"{name}_days" in row:
            days = row[f"{name}_days"]
            return round(days * 86400) if days is not None else None
        moment = row.get(name)
        return round(datetime.fromisoformat(moment).timestamp()) if moment else None

    return tuple(sorted((r["gameweek"], r["fixture_id"], r["home_code"], r["away_code"],
                         time_value(r, "kickoff"), time_value(r, "deadline"))
                        for r in fixtures if r["gameweek"] in weeks))


def load_cases(conn, season: str) -> tuple[list[dict], dict]:
    """Find same-run forecast archives, schedules and verified original squad state."""
    from fpl_nexus.advisor.gameweeks import COMPLETED

    candidates = conn.execute(
        f"""select p.run_id, p.gameweek, p.deadline, d.brief->'decision_state'
            from pipeline_runs p join pipeline_brief_drafts d on d.run_id = p.run_id
            join gameweeks g on g.season = p.season and g.id = p.gameweek
            where p.season = %s and p.pipeline = 'deadline' and p.finished_at < p.deadline
              and p.deadline = g.deadline_time and p.detail->>'verdict' = 'READY'
              and d.brief->'decision_state' is not null and {COMPLETED}
            order by p.gameweek, p.finished_at desc""", (season,)).fetchall()
    cases, excluded, seen = [], {}, set()
    for run_id, gw, _, state in candidates:
        if gw in seen:
            continue
        seen.add(gw)
        weeks = list(range(gw, min(gw + HORIZON, 39)))
        archives = {
            source: (forecast_runs.read_payload(conn, inputs), forecast_runs.read_payload(conn, outputs))
            for source, inputs, outputs in conn.execute(
                """select distinct on (source) source, input_digest, output_digest from forecast_runs
                   where pipeline_run_id = %s and deadline_gw = %s and source = any(%s)
                   order by source, recorded_at desc""", (run_id, gw, list(SOURCES)))
        }
        if set(archives) != set(SOURCES):
            excluded[gw] = "missing a same-run forecast archive"
            continue
        signatures = {signature(inputs["fixtures"], weeks) for inputs, _ in archives.values()}
        universes = {tuple(tuple(p) for p in inputs.get("player_universe", [])) for inputs, _ in archives.values()}
        if len(signatures) != 1 or len(universes) != 1 or not next(iter(universes)):
            excluded[gw] = "fixture knowledge or player prices differ"
            continue
        players = next(iter(universes))
        ids = {r[0] for r in players}
        keys = {(code, week) for code in ids for week in weeks}
        values = {source: {(code, week): (points, availability) for code, week, points, _, availability in output
                           if week in weeks} for source, (_, output) in archives.items()}
        if any(set(values[source]) != keys for source in SOURCES) or any(
                len({values[source][k][1] for source in SOURCES}) != 1 for k in keys):
            excluded[gw] = "incomplete forecasts or unequal availability inputs"
            continue
        transitions = state.get("transfers") or {}
        if transitions.get("limit") is None:
            excluded[gw] = "unknown ordinary transfer allowance"
            continue
        by_id = {p[5]: p[0] for p in players if len(p) > 5}
        selling = {by_id.get(p["element"]): int(p["selling_price"]) for p in state["picks"]}
        if len(selling) != 15 or not set(selling) <= ids:
            excluded[gw] = "a confirmed owned player is missing"
            continue
        actual = conn.execute(
            """select player_code, sum(total_points), sum(minutes) from player_gameweek_stats
               where season = %s and gameweek = %s group by player_code""", (season, gw)).fetchall()
        start = Start(gw, sorted(selling), selling, int(transitions["bank"]),
                      max(0, int(transitions["limit"]) - int(transitions["made"])), {})
        cases.append({"weeks": weeks, "players": players, "start": start, "values": values, "actual": actual})
    return sorted(cases, key=lambda r: r["weeks"][0]), excluded


def compare_week(case: dict) -> dict:
    weeks, start, players = (case[k] for k in ("weeks", "start", "players"))
    ids, clubs, positions, prices = (np.array([p[col] for p in players], dtype=int) for col in range(4))
    means = {source: np.array([[ledger.adjusted(*points[(code, gw)]) for gw in weeks] for code in ids])
             for source, points in case["values"].items()}
    means["blend"] = (means["learned"] + means["nexus"]) / 2
    owned = np.isin(ids, start.squad)
    common_score = np.maximum.reduce([means[source] for source in means])
    pool = select_pool(positions, prices, common_score, np.zeros_like(common_score), owned)
    ids, clubs, positions, prices, owned = (array[pool] for array in (ids, clubs, positions, prices, owned))
    sell = np.array([start.selling.get(int(code), int(price)) for code, price in zip(ids, prices)])
    pos = {int(code): POSITIONS[int(p)] for code, p in zip(ids, positions)}
    actual = {code: int(points) for code, points, _ in case["actual"]}
    minutes = {code: int(played) for code, _, played in case["actual"]}
    output = {}
    for cell, (source, optimizer) in CELLS.items():
        mean = means[source][pool]
        if optimizer == "champion":
            candidates = [{"player_id": int(c), "position": pos[int(c)], "team_id": int(club),
                           "now_cost": int(price), "selling_price": int(s),
                           "performance": {"predicted_points": dict(zip(weeks, values))}}
                          for c, club, price, s, values in zip(ids, clubs, prices, sell, mean)]
            squad = solve_squad([p for p, own in zip(candidates, owned) if own],
                                [p for p, own in zip(candidates, owned) if not own], weeks[:1], start.bank,
                                start.free_transfers)
            selection = [p["player_id"] for p in squad] if squad else start.squad
            lineup = backtest.pick_lineup(selection, pos, dict(zip(ids, mean[:, 0])))
            starters, bench = lineup["starters"], [lineup["keeper"], *lineup["bench"]]
            captain, vice = lineup["captain"], lineup["vice"]
        else:
            problem = Problem(weeks=weeks, start=start, player_id=ids, name=[str(c) for c in ids],
                              position=positions, club=clubs, price=prices, sell=sell, owned=owned,
                              ownership=np.zeros(len(ids)), mean=mean, sd=np.zeros_like(mean))
            plan = solver.solve(problem, auto_chips=False)
            if plan is None or legal.check(problem, plan):
                return {"unavailable": f"cell {cell} failed to produce a legal solution"}
            first = plan.weeks[0]
            selection, starters, bench = ([int(ids[i]) for i in group] for group in (first.squad, first.starters, first.bench))
            captain, vice = int(ids[first.captain]), int(ids[first.vice])
        scored = lineup_points(starters, bench, captain, vice, pos, actual, minutes)
        output[cell] = {"net_points": scored["points"], "moves": sorted(set(selection) - set(start.squad)),
                        "captain": captain}
    return output


def check(conn, season: str) -> dict:
    cases, excluded = load_cases(conn, season)
    if len(cases) < MIN_WEEKS:
        return {"status": "waiting", "eligible_weeks": len(cases), "minimum": MIN_WEEKS, "excluded": excluded}
    scores = {r["weeks"][0]: compare_week(r) for r in cases[:MIN_WEEKS]}
    if any("unavailable" in row for row in scores.values()):
        return {"status": "incomplete", "weeks": scores, "excluded": excluded}
    values = {cell: np.array([row[cell]["net_points"] for row in scores.values()]) for cell in CELLS}
    gains = {f"{b}-{a}": {"net_points": int((values[b] - values[a]).sum()),
                            "paired_95": backtest.paired_interval(values[b] - values[a], scale=MIN_WEEKS)}
             for a, b in (("A", "B"), ("C", "D"), ("E", "F"), ("A", "C"), ("A", "E"),
                          ("B", "D"), ("B", "F"), ("B", "G"))}
    return {"status": "scored", "cells": CELLS, "gains": gains, "weeks": scores, "excluded": excluded}


if __name__ == "__main__":
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    with get_connection() as connection:
        print(json.dumps(check(connection, current_season()), indent=2))
