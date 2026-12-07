"""Season replay of the phase 4 optimizer (backlog D1; rule in docs/nexus-roadmap.md).

Phase 5 replayed each source through the advisor's one-week optimizer with no
chips and no hits. This replays the phase 4 multi-week optimizer instead:

- At each deadline, Nexus forecasts for that week and the three after are
  rebuilt from what was known then: the match model, the minutes classifier,
  position averages, form and the BPS model are all fitted on matches known at
  the deadline. Bookmaker odds count only for the deadline's own round, since
  later rounds' odds were not yet published. There is no injury news, as in
  phase 5.
- The optimizer plans the horizon (balanced mode), and the plan's first week
  is applied: moves, chip, XI, captain and vice. Points are actual, with
  automatic substitutions, Bench Boost, Triple Captain and the Free Hit revert.
- Both runs start from the GW1 squad of the phase 5 Nexus replay, which is
  rerun here as the control.

    python -m fpl_nexus.evaluate.plan_replay control             # phase 5 control and GW1 squads
    python -m fpl_nexus.evaluate.plan_replay run --season 2025-26 [--no-chips]
    python -m fpl_nexus.evaluate.plan_replay report              # gains, once the runs are saved
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR

HORIZON = 4
SIMS = 1000
CHIP_SPLIT = 19          # first set of chips must be played by this gameweek
CONTROL = "plan-replay-control.json"
RUN = "plan-replay-{season}-{variant}.json"
CONTROL_TUNING = "plan-replay-control-tuning.json"
TUNING = ("2023-24", "2024-25")        # R3 chooses its setting here only
TEST = ("2025-26", "2026-27")
R3_HORIZONS = (1, 3, 4, 6)
R3_HITS = (0, 1)              # most hits a week
POSITION_NAMES = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
MINUTE = 1 / 1440        # in days, the match model's time unit


@dataclass
class Context:
    """Everything loaded once for a replay: matches, player rows and their history features."""

    matches: object
    rows: pd.DataFrame
    single: pd.DataFrame     # single-fixture rows with history features (minutes classifier)
    settings: object


def load_context(conn) -> Context:
    from fpl_nexus.models import match, nexus
    from fpl_nexus.models.components import Settings
    from fpl_nexus.models.players import load_rows

    settings = Settings()
    matches = match.load_matches(conn, match.odds.RECONSTRUCTED)
    rows = load_rows(conn, matches)
    single = nexus.features(rows, settings)
    return Context(matches, rows, single[single["fixture_count"] == 1], settings)


def players_at(ctx: Context, season: str, target: int, owned: list[int]) -> pd.DataFrame:
    """Players listed for the deadline: those with a match row that gameweek, plus anyone owned.

    The price is the gameweek's listed value (as in the phase 5 replay). An
    owned player without a row that week keeps his last row: in a blank week
    his club's later fixtures still count; if his club played without him in
    the league's records, he has left, so he gets no fixtures (club -1) and
    scores nothing, as in phase 5.
    """
    matches = ctx.matches
    week = (matches.season == season) & (matches.gameweek == target)
    playing = {matches.codes[i] for i in np.concatenate([matches.home[week], matches.away[week]])}
    rows = ctx.rows[ctx.rows["season"] == season]
    now = rows[rows["gameweek"] == target].drop_duplicates("player_code", keep="last")
    missing = [c for c in owned if c not in set(now["player_code"])]
    earlier = rows[(rows["gameweek"] < target) & rows["player_code"].isin(missing)]
    earlier = earlier.sort_values("gameweek").drop_duplicates("player_code", keep="last")
    earlier = earlier.assign(club=[-1 if club in playing else club for club in earlier["club"]])
    frame = pd.concat([now, earlier])
    frame = pd.DataFrame({
        "player_code": frame["player_code"].astype(int).to_numpy(),
        "player_id": frame["player_code"].astype(int).to_numpy(),
        "club": frame["club"].to_numpy(),
        "position": frame["position"].astype(int).to_numpy(),
        "now_cost": frame["value"].astype(int).to_numpy(),
        "name": frame["name"].to_numpy(),
    })
    return frame.reset_index(drop=True)


def forecasts_at(ctx: Context, season: str, target: int, owned: list[int], horizon: int = HORIZON,
                 sims: int = SIMS, seed: int = 0) -> dict:
    """Nexus expected points and simulated draws for `target` .. `target + horizon - 1`, as of its deadline."""
    from fpl_nexus.models import match
    from fpl_nexus.models.components import (
        club_weights,
        expected_points,
        fit_minutes,
        predict_minutes,
        priors,
        shrunk_rates,
    )
    from fpl_nexus.models.nexus import Inputs
    from fpl_nexus.models.players import history_features
    from fpl_nexus.models.scoring import rules_for
    from fpl_nexus.simulate import bps, engine

    matches, settings = ctx.matches, ctx.settings
    now = matches.deadlines[(season, target)] - MINUTE
    last = min(target + horizon - 1, int(matches.gameweek[matches.season == season].max()))
    model = match.fit(matches, now, match.CONFIG)
    index = np.flatnonzero((matches.season == season) & (matches.gameweek >= target) & (matches.gameweek <= last))
    this_week = matches.gameweek[index] == target
    home_rate, away_rate = np.empty(len(index)), np.empty(len(index))
    for mask, weight in ((this_week, match.CONFIG["odds_weight"]), (~this_week, 0.0)):
        if mask.any():
            home_rate[mask], away_rate[mask] = match.expected_goals(model, matches, index[mask], weight, cutoff=now)

    frame = players_at(ctx, season, target, owned)
    queries = pd.DataFrame({"query_id": frame.index, "player_code": frame["player_code"], "time": now})
    frame = frame.join(history_features(ctx.rows, queries, settings.history))
    frame["price"] = frame["price"].fillna(frame["now_cost"] / 10)
    frame["season_week"] = target
    known = ctx.single[ctx.single["kickoff"] + match.RESULT_DELAY_DAYS < now]
    minutes = predict_minutes(fit_minutes(known), frame)
    prior = priors(ctx.rows, now, settings)
    rates = shrunk_rates(frame, prior, settings)

    entries, clubs = [], frame["club"].to_numpy()
    for i, home, away in zip(index, home_rate, away_rate):
        home_code, away_code = matches.codes[matches.home[i]], matches.codes[matches.away[i]]
        for club, own, other, opponent, at_home in ((home_code, home, away, away_code, True),
                                                    (away_code, away, home, home_code, False)):
            for row in np.flatnonzero(clubs == club):
                entries.append((row, int(matches.gameweek[i]), int(matches.fixture[i]), club, own, other,
                                matches.names[opponent], at_home, float(matches.kickoff[i])))
    entries = pd.DataFrame(entries, columns=["row", "gameweek", "fixture", "club", "team_rate", "against_rate",
                                             "opponent", "home", "kickoff"])
    rows_index = entries.pop("row").to_numpy()
    entries.index = rows_index
    entries["position"] = frame["position"].to_numpy()[rows_index]
    rates = club_weights(entries, rates.loc[rows_index], minutes[rows_index], prior)
    inputs = Inputs(entries, frame.loc[rows_index], rates, minutes[rows_index], prior, rules_for(season), season, now)
    expected = expected_points(entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)["points"]
    draws = engine.simulate(engine.parameters(inputs, bps.fit(ctx.rows, now)), sims, inputs.rules, seed=seed)
    return {"frame": frame, "entries": entries, "expected": expected.to_numpy(), "draws": draws,
            "weeks": list(range(target, last + 1))}


def build_problem(forecast: dict, start) -> object:
    """A phase 4 `Problem` from `forecasts_at` output and a replay `Start` (ids are player codes)."""
    from fpl_nexus.optimize.problem import Problem, per_week, select_pool

    frame, entries, weeks = forecast["frame"], forecast["entries"], forecast["weeks"]
    rows = frame.index.to_numpy()
    mean = per_week(entries, rows, weeks, forecast["expected"])
    points = per_week(entries, rows, weeks, forecast["draws"]["points"])
    played = per_week(entries, rows, weeks, forecast["draws"]["minutes"] > 0, reduce="any")
    by_id = {int(pid): i for i, pid in enumerate(frame["player_id"])}
    owned = np.zeros(len(rows), dtype=bool)
    owned[[by_id[pid] for pid in start.squad]] = True
    position = frame["position"].to_numpy().astype(int)
    price = frame["now_cost"].to_numpy().astype(int)
    pool = select_pool(position, price, mean, points.std(axis=2), owned)
    ids = frame["player_id"].to_numpy()[pool].astype(int)
    sell = np.array([start.selling.get(int(pid), int(p)) for pid, p in zip(ids, price[pool])])
    location = {row: k for k, row in enumerate(rows[pool])}
    groups: dict[int, dict[int, list[int]]] = {}
    for row, gameweek, fixture in zip(entries.index, entries["gameweek"], entries["fixture"]):
        if row in location:
            groups.setdefault(int(gameweek) - weeks[0], {}).setdefault(int(fixture), []).append(location[row])
    return Problem(
        weeks=weeks, start=start, player_id=ids, name=frame["name"].to_numpy()[pool].tolist(),
        position=position[pool], club=frame["club"].to_numpy()[pool].astype(int), price=price[pool], sell=sell,
        owned=owned[pool], ownership=np.zeros(len(pool)), mean=mean[pool], sd=points[pool].std(axis=2),
        points=points[pool], played=played[pool],
        matches={t: [sorted(set(g)) for g in gs.values()] for t, gs in groups.items()},
    )


def actual(ctx: Context, season: str, gameweek: int) -> tuple[dict[int, int], dict[int, int]]:
    week = ctx.rows[(ctx.rows["season"] == season) & (ctx.rows["gameweek"] == gameweek)]
    totals = week.groupby("player_code")[["points", "minutes"]].sum()
    return ({int(c): int(v) for c, v in totals["points"].items()},
            {int(c): int(v) for c, v in totals["minutes"].items()})


def score_week(squad: list[int], starters: list[int], bench: list[int], captain: int, vice: int,
               chip: str | None, position: dict[int, str], points: dict[int, int],
               minutes: dict[int, int]) -> tuple[int, int | None]:
    """Actual points for one week: autosubs, the armband, and the Bench Boost or Triple Captain.

    The rules are in `evaluate/team_points.py`. Under Bench Boost all 15 score.
    """
    from fpl_nexus.evaluate.team_points import lineup_points

    keeper = [c for c in bench if position[c] == "GKP"]
    ordered = keeper + [c for c in bench if position[c] != "GKP"]
    out = lineup_points(starters, ordered, captain, vice, position, points, minutes,
                        multiplier=3 if chip == "3xc" else 2, bench_boost=chip == "bboost")
    if chip == "bboost" and sorted(out["xi"]) != sorted(squad):
        raise ValueError("Bench Boost: the lineup is not the whole squad.")
    return out["points"], out["armband"]


def replay_season(ctx: Context, season: str, opening: dict, chips: bool, max_hits: int = 0,
                  horizon: int = HORIZON, sims: int = SIMS, log=print) -> dict:
    """Manage `season` from the opening squad with the phase 4 optimizer; actual points."""
    from fpl_nexus.advisor.rules import CHIPS, MAX_FREE_TRANSFERS
    from fpl_nexus.evaluate.backtest import selling_price
    from fpl_nexus.optimize.problem import Start
    from fpl_nexus.optimize.solver import MODES, solve

    first = int(opening["gameweek"])
    bought = {int(c): int(p) for c, p in opening["bought"].items()}
    bank, free = int(opening["bank"]), 0
    used: set[tuple[str, int]] = set()   # (chip, half)
    weeks_played = [int(g) for g in opening["gameweeks"]]   # the control's completed gameweeks
    log_rows = [{"gameweek": first, "points": int(opening["points"]), "chip": None, "transfers": 0, "hits": 0}]
    last_value = {}
    for gameweek in [g for g in weeks_played if g > first]:
        started = time.time()
        half = 1 if gameweek <= CHIP_SPLIT else 2
        free = min(free + 1, MAX_FREE_TRANSFERS) if log_rows[-1]["chip"] not in ("wildcard", "freehit") else free
        forecast = forecasts_at(ctx, season, gameweek, list(bought), horizon, sims, seed=gameweek)
        frame = forecast["frame"]
        value = dict(zip(frame["player_code"].astype(int), frame["now_cost"].astype(int)))
        last_value.update(value)
        selling = {c: selling_price(p, last_value.get(c, p)) for c, p in bought.items()}
        window = CHIP_SPLIT if half == 1 else 38
        available = {c: window for c in CHIPS if chips and (c, half) not in used}
        start = Start(gameweek, list(bought), selling, bank, free, available)
        problem = build_problem(forecast, start)
        plan = solve(problem, MODES["balanced"], max_hits=max_hits)
        position = {int(c): POSITION_NAMES[int(p)] for c, p in zip(frame["player_code"], frame["position"])}
        points, minutes = actual(ctx, season, gameweek)
        if plan is None:    # keep the squad; the best XI by forecast
            from fpl_nexus.evaluate.backtest import pick_lineup

            ids = list(bought)
            forecast_now = {int(problem.player_id[j]): float(problem.mean[j, 0]) for j in range(len(problem))}
            lineup = pick_lineup(ids, position, forecast_now)
            total, armband = score_week(ids, lineup["starters"], lineup["bench"] + [lineup["keeper"]],
                                        lineup["captain"], lineup["vice"], None, position, points, minutes)
            log_rows.append({"gameweek": gameweek, "points": total, "chip": None, "transfers": 0, "hits": 0,
                             "note": "no plan found", "seconds": round(time.time() - started, 1)})
            continue
        week = plan.weeks[0]
        pid = problem.player_id
        squad = [int(pid[j]) for j in week.squad]
        buys, sells = [int(pid[j]) for j in week.buy], [int(pid[j]) for j in week.sell]
        total, armband = score_week(squad, [int(pid[j]) for j in week.starters], [int(pid[j]) for j in week.bench],
                                    int(pid[week.captain]), int(pid[week.vice]), week.chip, position, points, minutes)
        total -= 4 * week.hits
        if week.chip != "freehit":
            for code in sells:
                bank += selling[code]
                bought.pop(code)
            for code in buys:
                bank -= value[code]
                bought[code] = value[code]
        if week.chip not in ("wildcard", "freehit"):
            free = max(free - len(buys), 0)
        if week.chip:
            used.add((week.chip, half))
        if len(bought) != 15 or bank < 0:
            raise RuntimeError(f"GW{gameweek}: illegal state after the plan ({len(bought)} players, bank {bank}).")
        log_rows.append({"gameweek": gameweek, "points": int(total), "chip": week.chip, "transfers": len(buys),
                         "hits": int(week.hits), "captain": int(pid[week.captain]), "armband": armband,
                         "bank": bank, "free_after": free, "seconds": round(time.time() - started, 1)})
        log(f"  {season} GW{gameweek}: {total} pts, {len(buys)} moves, chip {week.chip or '-'} "
            f"({time.time() - started:.0f} s)")
    return {"season": season, "chips": chips, "max_hits": max_hits, "horizon": horizon, "sims": sims,
            "points": int(sum(w["points"] for w in log_rows)), "weekly": [w["points"] for w in log_rows],
            "chips_played": {f"{c} ({h})": next((w['gameweek'] for w in log_rows
                                                 if w["chip"] == c and (w["gameweek"] <= CHIP_SPLIT) == (h == 1)), None)
                             for c, h in sorted(used)},
            "weeks": log_rows}


def _control_entry(table: pd.DataFrame, season: str, log=print) -> dict:
    """The phase 5 one-week replay on `nexus` for one season table: its points and GW1 squad."""
    from fpl_nexus.evaluate.backtest import replay

    run = replay(table, "nexus")
    first = run["weeks"][0]
    gw1 = table[table["gameweek"] == first["gameweek"]]
    value = dict(zip(gw1["player_code"].astype(int), gw1["value"].astype(int)))
    log(f"{season}: control (phase 5 Nexus replay) {run['points']} points")
    return {"points": run["points"], "weekly": [w["points"] for w in run["weeks"]],
            "opening": {"gameweek": first["gameweek"], "bank": first["bank"], "points": first["points"],
                        "bought": {str(c): value[c] for c in first["squad"]},
                        "gameweeks": [w["gameweek"] for w in run["weeks"]]}}


def control(conn, log=print) -> dict:
    """The phase 5 Nexus replay, rerun: its points and each season's GW1 squad."""
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.evaluate.backtest import load_tables, replayed_seasons

    learned_data = load_dataset(conn)
    seasons = replayed_seasons(learned_data)
    tables, _ = load_tables(conn, learned_data, seasons, log=log)
    return {season: _control_entry(tables[season], season, log) for season in seasons}


def tuning_control(conn, log=print) -> dict:
    """Opening squads for the tuning seasons (audit R3): the phase 5 one-week replay on Nexus forecasts.

    The learned model's walk-forward frames are not kept for these seasons, so
    Nexus stands in for both models in the purchase pool (`core`).
    """
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.evaluate import backtest as bt

    data = load_dataset(conn)
    result = {}
    for season in TUNING:
        weeks = {e["gameweek"] for e in data[season]["examples"]}
        part = bt.cached("nexus", season, weeks, lambda s=season: (bt.nexus_forecasts(conn, s), None), log=log,
                         fingerprint=bt.fingerprint("nexus", season, conn=conn))
        stand_in = part["frame"][["player_code", "gameweek", "nexus", "p60_nexus"]].rename(
            columns={"nexus": "learned", "p60_nexus": "p60_learned"})
        result[season] = _control_entry(bt.season_table(data[season], part["frame"], stand_in), season, log)
    return result


def variant_name(chips: bool, horizon: int = HORIZON, max_hits: int = 0) -> str:
    """D1's file names for its own setting; R3 variants carry their horizon and hits."""
    base = "chips" if chips else "no-chips"
    return base if (horizon, max_hits) == (HORIZON, 0) else f"h{horizon}-hits{max_hits}-{base}"


def r3_report(directory: Path) -> dict:
    """R3's fixed reading (docs/nexus-roadmap.md): choose on the tuning seasons, test once against D1's setting."""
    from fpl_nexus.evaluate.backtest import paired_interval

    def run(season, horizon, hits):
        path = directory / RUN.format(season=season, variant=variant_name(True, horizon, hits))
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def summary(runs):
        weeks = [w for r in runs for w in r["weeks"]]
        transfers = sum(w.get("transfers", 0) for w in weeks)
        return {"points": sum(r["points"] for r in runs), "by_season": {r["season"]: r["points"] for r in runs},
                "transfers": transfers, "hits": sum(w.get("hits", 0) for w in weeks),
                "chips": {r["season"]: r["chips_played"] for r in runs}}

    tuning, missing = {}, []
    for horizon in R3_HORIZONS:
        for hits in R3_HITS:
            runs = [run(season, horizon, hits) for season in TUNING]
            if any(r is None for r in runs):
                missing.append(f"h{horizon}-hits{hits}")
                continue
            tuning[(horizon, hits)] = summary(runs)
    out = {"tuning": {f"h{h}-hits{m}": v for (h, m), v in tuning.items()}, "missing": missing}
    if missing:
        return out
    best = max(v["points"] for v in tuning.values())
    close = [k for k, v in tuning.items() if v["points"] >= best * 0.99]
    chosen = min(close)          # the shorter horizon, then fewer hits
    out["chosen"] = f"h{chosen[0]}-hits{chosen[1]}"
    out["value_of_one_hit"] = {f"h{h}": tuning[(h, 1)]["points"] - tuning[(h, 0)]["points"] for h in R3_HORIZONS}
    baseline = [run(season, HORIZON, 0) for season in TEST]
    test = [run(season, *chosen) for season in TEST]
    if chosen == (HORIZON, 0):
        out["verdict"] = "D1's setting chosen on the tuning seasons; nothing changes."
    elif any(r is None for r in baseline + test):
        out["test"] = "not run yet"
    else:
        diff = [a - b for r, d in zip(test, baseline) for a, b in zip(r["weekly"], d["weekly"])]
        total, reference = sum(r["points"] for r in test), sum(r["points"] for r in baseline)
        out["test"] = {"chosen": summary(test), "d1": summary(baseline), "difference": total - reference,
                       "difference_95": paired_interval(diff, scale=len(diff))}
        out["verdict"] = (f"h{chosen[0]}-hits{chosen[1]} replaces D1's setting as the phase 4 default (shadow)"
                          if total >= reference else "D1's setting stays")
    return out


def report(directory: Path) -> dict:
    """Planning gain (chips off minus control) and chip gain (chips on minus chips off), per season."""
    control_part = json.loads((directory / CONTROL).read_text(encoding="utf-8"))
    out, totals = {}, {"control": 0, "no-chips": 0, "chips": 0}
    for season, part in control_part.items():
        runs = {}
        for variant in ("no-chips", "chips"):
            path = directory / RUN.format(season=season, variant=variant)
            if path.exists():
                runs[variant] = json.loads(path.read_text(encoding="utf-8"))
        if len(runs) < 2:
            out[season] = {"control": part["points"], "missing": [v for v in ("no-chips", "chips") if v not in runs]}
            continue
        out[season] = {"control": part["points"], "no_chips": runs["no-chips"]["points"],
                       "chips": runs["chips"]["points"],
                       "planning_gain": runs["no-chips"]["points"] - part["points"],
                       "chip_gain": runs["chips"]["points"] - runs["no-chips"]["points"],
                       "chips_played": runs["chips"]["chips_played"]}
        totals["control"] += part["points"]
        totals["no-chips"] += runs["no-chips"]["points"]
        totals["chips"] += runs["chips"]["points"]
    complete = all("planning_gain" in v for v in out.values())
    verdict = None
    if complete:
        gain = totals["no-chips"] - totals["control"]
        verdict = {"planning_gain": gain, "chip_gain": totals["chips"] - totals["no-chips"],
                   "prefer_phase4": gain > 0,
                   "rule": "Prefer the phase 4 optimizer only if the planning gain is positive over both seasons. "
                           "Neither result changes the live advice (Nexus is not promoted)."}
    return {"seasons": out, "totals": totals if complete else None, "verdict": verdict}


def main() -> None:
    parser = argparse.ArgumentParser(description="Season replay of the phase 4 optimizer (D1).")
    sub = parser.add_subparsers(dest="command", required=True)
    ctl = sub.add_parser("control", help="rerun the phase 5 Nexus replay; save GW1 squads and points")
    ctl.add_argument("--tuning", action="store_true", help="R3: opening squads for the tuning seasons")
    run = sub.add_parser("run", help="replay one season with the phase 4 optimizer")
    run.add_argument("--season", required=True)
    run.add_argument("--no-chips", action="store_true")
    run.add_argument("--sims", type=int, default=SIMS)
    run.add_argument("--horizon", type=int, default=HORIZON)
    run.add_argument("--max-hits", type=int, default=0, help="most hits a week (R3)")
    sub.add_parser("report", help="planning and chip gains from the saved runs")
    sub.add_parser("r3", help="R3's fixed reading: choose on the tuning seasons, test against D1's setting")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

    directory = Path(MODEL_DIR)
    if args.command == "report":
        print(json.dumps(report(directory), indent=2))
        return
    if args.command == "r3":
        print(json.dumps(r3_report(directory), indent=2))
        return
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        if args.command == "control":
            result = tuning_control(conn) if args.tuning else control(conn)
            (directory / (CONTROL_TUNING if args.tuning else CONTROL)).write_text(json.dumps(result, indent=2),
                                                                                    encoding="utf-8")
            return
        source = CONTROL_TUNING if args.season in TUNING else CONTROL
        opening = json.loads((directory / source).read_text(encoding="utf-8"))[args.season]["opening"]
        ctx = load_context(conn)
    variant = variant_name(not args.no_chips, args.horizon, args.max_hits)
    started = time.time()
    result = replay_season(ctx, args.season, opening, chips=not args.no_chips, max_hits=args.max_hits,
                           horizon=args.horizon, sims=args.sims)
    result["seconds"] = round(time.time() - started, 1)
    (directory / RUN.format(season=args.season, variant=variant)).write_text(json.dumps(result, indent=2),
                                                                           encoding="utf-8")
    print(f"{args.season} {variant}: {result['points']} points in {result['seconds']:.0f} s")


if __name__ == "__main__":
    main()
