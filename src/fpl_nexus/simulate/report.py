"""Simulation reports: a calibration backtest and the live squad view.

    python -m fpl_nexus.simulate squad                  # your squad for the open deadline
    python -m fpl_nexus.simulate top                    # best haul chances this gameweek
    python -m fpl_nexus.simulate evaluate               # calibration on 2025-26 and this season
    python -m fpl_nexus.simulate publish                # every player's outlook, for the website

Blank means 2 points or fewer; haul means 10 or more. Captaincy odds are
the chance that a starter outscores the rest of the starting eleven.
"""

from __future__ import annotations

import argparse
import json
import time
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR
from fpl_nexus.models import nexus
from fpl_nexus.models.components import Settings
from fpl_nexus.simulate import bps as bps_model
from fpl_nexus.simulate import engine

MODEL_NAME = "nexus-sim-v1"
REPORT = "simulation-report.json"
BLANK, HAUL = 2, 10
LIVE_SIMS, BACKTEST_SIMS = 10_000, 2_000
LIKELY = 0.5   # chance of playing at which a player counts as likely to play


# --- summaries ---------------------------------------------------------------


def per_row(points: np.ndarray, index: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sum a double's two fixtures: (rows, sims) points and the row labels."""
    labels, inverse = np.unique(index, return_inverse=True)
    totals = np.zeros((len(labels), points.shape[1]), dtype=np.int32)
    np.add.at(totals, inverse, points)
    return totals, labels


def summary(points: np.ndarray) -> pd.DataFrame:
    """Mean, spread and chances per row of simulated points."""
    return pd.DataFrame({
        "mean": points.mean(axis=1),
        "sd": points.std(axis=1),
        "p10": np.percentile(points, 10, axis=1),
        "p50": np.percentile(points, 50, axis=1),
        "p90": np.percentile(points, 90, axis=1),
        "blank": (points <= BLANK).mean(axis=1),
        "haul": (points >= HAUL).mean(axis=1),
    })


def pit(points: np.ndarray, actual: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Randomised probability integral transform: uniform if calibrated."""
    below = (points < actual[:, None]).mean(axis=1)
    equal = (points == actual[:, None]).mean(axis=1)
    return below + rng.random(len(actual)) * equal


def captaincy(points: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Chance each row has the most points (ties split at random)."""
    jitter = points + rng.random(points.shape) * 0.5
    best = jitter.argmax(axis=0)
    return np.bincount(best, minlength=len(points)) / points.shape[1]


# --- backtest ----------------------------------------------------------------


def _bins(predicted: np.ndarray, actual: np.ndarray, edges) -> list[dict]:
    out = []
    for low, high in pairwise(edges):
        mask = (predicted >= low) & (predicted < high)
        if mask.sum():
            out.append({"bin": f"{low:.2f}-{high:.2f}", "rows": int(mask.sum()),
                        "predicted": round(float(predicted[mask].mean()), 4),
                        "actual": round(float(actual[mask].mean()), 4)})
    return out


def backtest(data: nexus.Data, season: str, settings: Settings, walk_forward: bool,
             sims: int = BACKTEST_SIMS, seed: int = 0) -> dict:
    """Simulate every gameweek of a season from its deadline; score the distributions."""
    rng = np.random.default_rng(seed)
    target = data.frame[(data.frame["season"] == season) & data.frame.index.isin(data.fixtures.index)]
    minutes = nexus.minutes_for(data, target, walk_forward)
    rows, teams = [], []
    for week_number, inputs in enumerate(nexus.target_weeks(data, target, minutes, settings)):
        expected = nexus.expected_points(inputs.entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)
        params = engine.parameters(inputs, bps_model.fit(data.rows, inputs.cutoff))
        result = engine.simulate(params, sims, inputs.rules, seed=seed + week_number, keep_parts=True)
        totals, labels = per_row(result["points"], params.index.to_numpy())
        history = data.frame.loc[labels]
        actual = history["points"].to_numpy()
        frame = summary(totals)
        frame.index = labels
        frame["phase2"] = expected["points"].groupby(level=0).sum().reindex(labels).to_numpy()
        frame["actual"] = actual
        frame["pit"] = pit(totals, actual, rng)
        play = 1 - pd.Series(inputs.minutes[:, 0], index=params.index).groupby(level=0).max()
        frame["likely"] = play.reindex(labels).to_numpy() >= LIKELY
        frame["gameweek"] = history["gameweek"].to_numpy()
        for name in ("goals", "assists", "clean_sheet", "bonus"):
            frame[f"sim_{name}"] = pd.Series(result["parts"][name].mean(axis=1), index=params.index).groupby(
                level=0).sum().reindex(labels).to_numpy()
        rows.append(frame)
        # Correlation check: each club's total in a single match.
        single = history["fixture_count"].to_numpy() == 1
        keys = params.loc[params.index.isin(labels[single]), ["fixture", "club"]]
        for (fixture, club), group in keys.groupby(["fixture", "club"]):
            members = np.flatnonzero(np.isin(labels, group.index.unique()))
            club_points = totals[members].sum(axis=0)
            teams.append({"simulated_variance": float(club_points.var()),
                          "independent_variance": float(totals[members].var(axis=1).sum()),
                          "squared_error": float((actual[members].sum() - club_points.mean()) ** 2)})
    frame = pd.concat(rows)
    return {"rows": frame, "teams": pd.DataFrame(teams)}


def calibration(result: dict) -> dict:
    """Calibration of the simulated distributions against what happened."""
    frame, teams = result["rows"], result["teams"]
    likely = frame[frame["likely"]]
    report = {
        "rows": len(frame), "likely_rows": len(likely),
        "means": {
            "simulated": round(float(frame["mean"].sum()), 1),
            "phase2": round(float(frame["phase2"].sum()), 1),
            "actual": round(float(frame["actual"].sum()), 1),
            "mean_abs_gap_sim_vs_phase2": round(float((frame["mean"] - frame["phase2"]).abs().mean()), 4),
        },
        "blank": {
            "brier": round(float(((likely["blank"] - (likely["actual"] <= BLANK)) ** 2).mean()), 4),
            "base_rate_brier": round(float((likely["actual"] <= BLANK).var()), 4),
            "bins": _bins(likely["blank"].to_numpy(), (likely["actual"] <= BLANK).to_numpy(),
                          [0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01]),
        },
        "haul": {
            "brier": round(float(((likely["haul"] - (likely["actual"] >= HAUL)) ** 2).mean()), 4),
            "base_rate_brier": round(float((likely["actual"] >= HAUL).var()), 4),
            "predicted": round(float(likely["haul"].sum()), 1),
            "actual": int((likely["actual"] >= HAUL).sum()),
            "bins": _bins(likely["haul"].to_numpy(), (likely["actual"] >= HAUL).to_numpy(),
                          [0, 0.02, 0.04, 0.06, 0.08, 0.1, 0.15, 0.2, 1.01]),
        },
        "intervals": {
            "inside_p10_p90": round(float(((likely["pit"] >= 0.1) & (likely["pit"] <= 0.9)).mean()), 4),
            "pit_deciles": np.histogram(likely["pit"], bins=10, range=(0, 1))[0].round(-0).tolist(),
        },
        "club_totals": {
            "matches": len(teams),
            "actual_over_simulated_variance": round(float(teams["squared_error"].mean()
                                                          / teams["simulated_variance"].mean()), 3),
            "actual_over_independent_variance": round(float(teams["squared_error"].mean()
                                                            / teams["independent_variance"].mean()), 3),
        },
    }
    return report


def evaluate(conn, settings: Settings | None = None, sims: int = BACKTEST_SIMS) -> dict:
    """Calibration on the held-out season and walk-forward on the current one."""
    settings = settings or Settings()
    started = time.time()
    data = nexus.prepare(conn, settings)
    seasons = sorted(data.rows["season"].unique())
    current, holdout = seasons[-1], seasons[-2]
    data.fixtures = nexus.fixture_entries(data.rows, nexus.team_rates(data.matches, [holdout, current]))
    report = {"model": MODEL_NAME, "sims": sims, "blank": f"<= {BLANK} points", "haul": f">= {HAUL} points",
              "seasons": {}}
    for season, walk in ((holdout, False), (current, True)):
        report["seasons"][season] = calibration(backtest(data, season, settings, walk, sims))
    report["seconds"] = round(time.time() - started, 1)
    return report


# --- live --------------------------------------------------------------------


def apply_availability(params: pd.DataFrame, availability: np.ndarray) -> pd.DataFrame:
    """Scale the chances of playing by FPL's playing chance (1 = no doubt)."""
    params = params.copy()
    params["p_full"] *= availability
    params["p_short"] *= availability
    params["p_none"] = 1 - params["p_full"] - params["p_short"]
    return params


def live(conn, sims: int = LIVE_SIMS, seed: int = 0, availability: bool = True) -> dict:
    """Simulate the open deadline's gameweek for every player."""
    from fpl_nexus.evaluate import ledger

    state = nexus.upcoming(conn, horizon=1)
    if state["target"] is None:
        return {"target": None}
    inputs, players = state["inputs"], state["players"]
    params = engine.parameters(inputs, bps_model.fit(state["rows"], state["now"]))
    chance = np.ones(len(params))
    if availability:
        playing = ledger.current_availability(conn, state["season"])
        codes = players["player_code"].to_numpy()[params.index.to_numpy()]
        chance = np.array([1.0 if playing.get(c) is None else playing[c] for c in codes])
        params = apply_availability(params, chance)
    result = engine.simulate(params, sims, inputs.rules, seed=seed)
    totals, labels = per_row(result["points"], params.index.to_numpy())
    table = summary(totals)
    table.index = labels
    table = players.loc[labels, ["player_code", "player_id", "name", "position", "club", "now_cost"]].join(table)
    table["availability"] = pd.Series(chance, index=params.index).groupby(level=0).min().reindex(labels)
    opponents = _opponents(inputs.entries)
    table["fixture"] = [opponents.get(label, "") for label in labels]
    played, _ = per_row(result["minutes"].astype(np.int32), params.index.to_numpy())
    return {"season": state["season"], "target": state["target"], "trained_through": state["trained_through"],
            "table": table, "points": totals, "labels": labels, "params": params, "minutes": played,
            "information_cutoff": state["information_cutoff"], "fixtures": state["fixtures"],
            "odds_mode": state["odds_mode"],
            "artifact": state["artifact"],
            "configuration": {**state["configuration"], "sims": sims, "seed": seed, "availability": availability}}


def _opponents(entries: pd.DataFrame) -> dict:
    """Fixture text per row, like 'LEE (H)', or 'ARS (A), CHE (H)' for a double."""
    text: dict = {}
    for row, opponent, home in zip(entries.index, entries["opponent"], entries["home"]):
        text.setdefault(row, []).append(f"{opponent} ({'H' if home else 'A'})")
    return {row: ", ".join(values) for row, values in text.items()}


def squad_view(result: dict, picks: list[dict], rng: np.random.Generator) -> dict:
    """XI and bench with ranges, captaincy odds and match stacking risk."""
    table = result["table"]
    by_id = {int(pid): label for label, pid in zip(table.index, table["player_id"])}
    location = {label: i for i, label in enumerate(result["labels"])}
    starters = [p for p in picks if p["position"] <= 11]
    bench = [p for p in picks if p["position"] > 11]
    xi = [by_id.get(p["element"]) for p in starters]
    present = [label for label in xi if label is not None]
    points = np.stack([result["points"][location[label]] for label in present])
    odds = captaincy(points, rng)
    total = points.sum(axis=0)
    independent_sd = float(np.sqrt(points.var(axis=1).sum()))
    params = result["params"]
    matches = {}
    for label in present:
        for fixture in params.loc[params.index == label, "fixture"]:
            matches.setdefault(int(fixture), []).append(label)
    stacking = []
    variance = total.var()
    for fixture, members in matches.items():
        subtotal = sum(result["points"][location[m]] for m in members)
        stacking.append({"fixture": fixture, "players": [table.loc[m, "name"] for m in members],
                         "share_of_variance": round(float(np.cov(subtotal, total)[0, 1] / variance), 3)})
    stacking.sort(key=lambda item: -item["share_of_variance"])

    def rows(labels):
        return [{"name": table.loc[label, "name"], "fixture": table.loc[label, "fixture"],
                 **{k: round(float(table.loc[label, k]), 3) for k in
                    ("mean", "p10", "p50", "p90", "blank", "haul", "availability")}} for label in labels]

    xi_rows = rows(present)
    for row, chance in zip(xi_rows, odds):
        row["captain_odds"] = round(float(chance), 3)
    return {
        "xi": xi_rows,
        "bench": rows([by_id[p["element"]] for p in bench if p["element"] in by_id]),
        "total": {"mean": round(float(total.mean()), 2), "sd": round(float(total.std()), 2),
                  "independent_sd": round(independent_sd, 2),
                  "p10": float(np.percentile(total, 10)), "p90": float(np.percentile(total, 90))},
        "stacking": stacking,
    }


OUTLOOK_COLUMNS = ("mean", "p10", "p50", "p90", "blank", "haul")


def outlook_rows(result: dict) -> list[tuple]:
    """`nexus_outlook` rows for the simulated gameweek: one per player."""
    table = result["table"]
    rows = []
    for _, row in table.iterrows():
        values = [round(float(row[c]), 3) for c in OUTLOOK_COLUMNS]
        chance = row["availability"]
        rows.append((result["season"], int(result["target"]), int(row["player_code"]), MODEL_NAME,
                     result["trained_through"], *values,
                     None if pd.isna(chance) else round(float(chance), 3), row["fixture"] or None))
    return rows


def publish(conn, result: dict) -> dict:
    """Replace the season's outlook with this simulation's. The caller commits."""
    if result["target"] is None:
        return {"published": 0, "reason": "no open deadline"}
    from fpl_nexus.evaluate.forecast_runs import append
    from fpl_nexus.evaluate.ledger import open_deadline

    deadline = open_deadline(conn, result["season"])
    if deadline is None or deadline[0] != result["target"]:
        return {"published": 0, "reason": "forecast and open deadline disagree"}
    rows = outlook_rows(result)
    archive = append(conn, result["season"], "simulation", deadline, [result["target"]], sorted(rows),
                     model_version=MODEL_NAME, fixtures=result["fixtures"], configuration=result["configuration"],
                     information_cutoff=result["information_cutoff"], odds_mode=result["odds_mode"],
                     artifact_version=result["artifact"], input_details={"training_data_fingerprint": result["artifact"]})
    if archive is None:
        return {"published": 0, "reason": "deadline passed during recording"}
    conn.execute("delete from nexus_outlook where season = %s", (result["season"],))
    conn.cursor().executemany(
        f"""
        insert into nexus_outlook (season, gameweek, player_code, model, trained_through,
            {", ".join(OUTLOOK_COLUMNS)}, availability, fixture)
        values ({", ".join(["%s"] * (7 + len(OUTLOOK_COLUMNS)))})
        """,
        rows,
    )
    return {"published": len(rows), "gameweek": int(result["target"]), "forecast_run_id": str(archive)}


# --- command line ------------------------------------------------------------


def _print_calibration(report: dict) -> None:
    print(f"{report['model']}: {report['sims']} simulations per gameweek, blank {report['blank']}, "
          f"haul {report['haul']}")
    for season, part in report["seasons"].items():
        m, b, h, i, c = (part[k] for k in ("means", "blank", "haul", "intervals", "club_totals"))
        print(f"\n{season}: {part['rows']} rows, {part['likely_rows']} likely to play")
        print(f"  points: simulated {m['simulated']}, phase 2 {m['phase2']}, actual {m['actual']}")
        print(f"  blank chance: Brier {b['brier']} (base rate {b['base_rate_brier']})")
        print("    " + ", ".join(f"{x['predicted']:.2f}->{x['actual']:.2f}" for x in b["bins"]))
        print(f"  haul chance: Brier {h['brier']} (base rate {h['base_rate_brier']}); "
              f"predicted {h['predicted']}, actual {h['actual']}")
        print("    " + ", ".join(f"{x['predicted']:.3f}->{x['actual']:.3f}" for x in h["bins"]))
        print(f"  inside the 10-90% range: {i['inside_p10_p90']:.1%} (80% if calibrated); "
              f"PIT deciles {i['pit_deciles']}")
        print(f"  club match totals: actual/simulated variance {c['actual_over_simulated_variance']}, "
              f"actual/independent {c['actual_over_independent_variance']} ({c['matches']} club-matches)")


def _print_squad(result: dict, view: dict) -> None:
    print(f"{MODEL_NAME}: GW{result['target']} simulated, results through GW{result['trained_through']} "
          f"(availability applied)")
    header = f"  {'player':<16}{'mean':>6}{'10-90%':>9}{'blank':>7}{'haul':>6}{'captain':>9}{'avail':>7}"
    print(header)
    for row in view["xi"]:
        print(f"  {row['name']:<16}{row['mean']:>6.2f}{int(row['p10']):>5}-{int(row['p90']):<3}"
              f"{row['blank']:>7.0%}{row['haul']:>6.0%}{row['captain_odds']:>9.0%}{row['availability']:>7.0%}")
    print("  bench:")
    for row in view["bench"]:
        print(f"  {row['name']:<16}{row['mean']:>6.2f}{int(row['p10']):>5}-{int(row['p90']):<3}"
              f"{row['blank']:>7.0%}{row['haul']:>6.0%}{'':>9}{row['availability']:>7.0%}")
    t = view["total"]
    print(f"  XI total (before captain): mean {t['mean']}, 10-90% {t['p10']:.0f}-{t['p90']:.0f}, "
          f"sd {t['sd']} (independent players would give {t['independent_sd']})")
    print("  stacking, share of the XI's spread by match:")
    for item in view["stacking"]:
        print(f"    {item['share_of_variance']:>6.0%}  {', '.join(item['players'])}")


def main() -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus Monte Carlo gameweeks (shadow).")
    commands = parser.add_subparsers(dest="command", required=True)
    squad = commands.add_parser("squad", help="simulate your squad for the open deadline")
    squad.add_argument("--state", default="current-state.json", help="the advisor's state file")
    squad.add_argument("--sims", type=int, default=LIVE_SIMS)
    squad.add_argument("--json", help="also write the view to this file")
    top = commands.add_parser("top", help="best haul chances for the open deadline")
    top.add_argument("--count", type=int, default=15)
    top.add_argument("--sims", type=int, default=LIVE_SIMS)
    run = commands.add_parser("evaluate", help="calibration backtest; saves the report")
    run.add_argument("--sims", type=int, default=BACKTEST_SIMS)
    out = commands.add_parser("publish", help="write every player's outlook to nexus_outlook")
    out.add_argument("--sims", type=int, default=LIVE_SIMS)
    args = parser.parse_args()
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        if args.command == "evaluate":
            report = evaluate(conn, sims=args.sims)
            path = Path(MODEL_DIR) / REPORT
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            _print_calibration(report)
            print(f"\nReport saved to {path} ({report['seconds']} s)")
            return
        result = live(conn, sims=args.sims)
        if args.command == "publish":
            outcome = publish(conn, result)
            conn.commit()
            print(f"{MODEL_NAME}: {outcome}")
            return
    if result["target"] is None:
        print("No upcoming deadline.")
        return
    if args.command == "top":
        table = result["table"].sort_values("haul", ascending=False).head(args.count)
        print(f"GW{result['target']}: highest haul chances (10+ points), availability applied")
        for _, row in table.iterrows():
            print(f"  {row['name']:<16} mean {row['mean']:.2f}  10-90% {row['p10']:.0f}-{row['p90']:.0f}  "
                  f"haul {row['haul']:.0%}  blank {row['blank']:.0%}")
        return
    state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    view = squad_view(result, state["picks"], np.random.default_rng(0))
    _print_squad(result, view)
    if args.json:
        Path(args.json).write_text(json.dumps(view, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
