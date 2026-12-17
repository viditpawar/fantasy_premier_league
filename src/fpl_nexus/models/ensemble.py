"""FPL Nexus ensemble (nexus-ensemble-v1): gradient boosting over Nexus components.

The blueprint's machine-learning layer pairs specialised models for each scoring
event with an ensemble that combines them. Phase 2's component models forecast
minutes, goals, assists, clean sheets, saves, defensive contributions, bonus and
cards. This model reads those forecasts together with the rolling-form, price
and team features of `learned-hgb-v3`, and predicts points per fixture with the
same gradient-boosting learner.

Training rows carry Nexus forecasts made walk-forward (each at its own
deadline), so no input saw its gameweek's result. Settings are chosen on
2023-24 and 2024-25 only (`select`); 2025-26 and this season are left for the
phase 5 backtest.

    python -m fpl_nexus.models.ensemble select          # compare the settings on the tuning seasons
    python -m fpl_nexus.models.ensemble predict --save  # forecast the open deadline into the ledger
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from math import nan
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR

ENSEMBLE_VERSION = "nexus-ensemble-v1"
FIRST_SEASON = "2022-23"        # first season with Nexus forecasts as training rows
TUNING_SEASONS = ("2023-24", "2024-25")
MAE_MARGIN = 0.01
SELECTION = "nexus-ensemble-selection.json"
# Nexus outputs used as inputs (per fixture, averaged over a double).
COMPONENTS = ("points", "p_full", "p_short", "appearance", "expected_goals", "expected_assists",
              "clean_sheet_chance", "conceded", "saves", "defensive_chance", "bonus", "cards",
              "team_rate", "against_rate")
NX_INPUTS = [f"nx_{name}" for name in COMPONENTS]
# The setting `select` chose on the tuning seasons by the rule in its docstring
# (report: nexus-ensemble-selection.json); None until then, or if none qualified.
SELECTED: str | None = "ensemble-smoother"
# Fixed candidate set, compared once on the tuning seasons.
CONFIGS = (
    {"name": "ensemble", "params": {}},
    {"name": "ensemble-smoother", "params": {"max_iter": 100}},
    {"name": "ensemble-starters", "params": {}, "starter_weight": 3.0},
)


def inputs() -> list[str]:
    from fpl_nexus.advisor.learned import V3_INPUTS

    return [*V3_INPUTS, *NX_INPUTS]


def attach(examples: list[dict], frame: pd.DataFrame | None) -> list[dict]:
    """Copy each example's Nexus components into it (missing ones stay unknown)."""
    lookup = {} if frame is None else {
        key: row for key, row in zip(zip(frame["player_code"], frame["gameweek"]),
                                     frame[NX_INPUTS].to_dict("records"))}
    for example in examples:
        row = lookup.get((example["player_code"], example["gameweek"]))
        for name in NX_INPUTS:
            example[name] = nan if row is None else float(row[name])
    return examples


def _matrix(examples: list[dict], columns: list[str]) -> np.ndarray:
    return np.array([[float(e[c]) for c in columns] for e in examples], dtype=float)


def fit(examples: list[dict], config: dict):
    """Points per fixture with the learned model's learner and parameters."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    from fpl_nexus.advisor.features import CATEGORICAL
    from fpl_nexus.advisor.learned import PARAMS

    columns = inputs()
    X = _matrix(examples, columns)
    empty = np.flatnonzero(np.isnan(X).all(axis=0)).tolist()
    X[:, empty] = 0.0
    weights = np.ones(len(examples))
    if config.get("starter_weight"):
        weights = np.where([e["minutes_5"] >= 60 for e in examples], config["starter_weight"], 1.0)
    model = HistGradientBoostingRegressor(categorical_features=[c in CATEGORICAL for c in columns],
                                         **{**PARAMS, **config.get("params", {})})
    model.fit(X, [e["target_points"] for e in examples], sample_weight=weights)
    return {"model": model, "columns": columns, "empty": empty, "config": config["name"]}


def predict(bundle: dict, examples: list[dict]) -> np.ndarray:
    if not examples:
        return np.zeros(0)
    X = _matrix(examples, bundle["columns"])
    X[:, bundle["empty"]] = 0.0
    return np.maximum(bundle["model"].predict(X), -1.0)


def walk_forward(learned_data: dict, season: str, config: dict) -> pd.DataFrame:
    """Refit before every gameweek of `season` on earlier Nexus seasons plus its finished weeks.

    `learned_data` examples must already carry Nexus components (`attach`).
    """
    from fpl_nexus.advisor.features import known_before

    past = [e for s in sorted(learned_data) if FIRST_SEASON <= s < season for e in learned_data[s]["examples"]]
    examples = learned_data[season]["examples"]
    records = []
    for gameweek in sorted({e["gameweek"] for e in examples}):
        week = [e for e in examples if e["gameweek"] == gameweek]
        cutoff = week[0].get("deadline_time")
        before = [e for e in examples if e["gameweek"] < gameweek and known_before(e, cutoff)]
        predictions = predict(fit(past + before, config), week)
        records.extend((e["player_code"], gameweek, float(p)) for e, p in zip(week, predictions))
    return pd.DataFrame(records, columns=["player_code", "gameweek", "ensemble"])


def with_components(conn, learned_data: dict, rebuild: bool = False, log=print) -> dict[str, pd.DataFrame]:
    """Attach the cached walk-forward Nexus components to every season from FIRST_SEASON.

    Returns the Nexus forecast frame per season.
    """
    from fpl_nexus.evaluate.backtest import cached, fingerprint, nexus_forecasts

    frames = {}
    for season in sorted(learned_data):
        if season < FIRST_SEASON or not learned_data[season]["examples"]:
            continue
        weeks = {e["gameweek"] for e in learned_data[season]["examples"]}
        part = cached("nexus", season, weeks, lambda s=season: (nexus_forecasts(conn, s), None), rebuild, log,
                      fingerprint=fingerprint("nexus", season, conn=conn))
        attach(learned_data[season]["examples"], part["frame"])
        frames[season] = part["frame"]
    return frames


def select(conn, log=print) -> dict:
    """Compare CONFIGS on the tuning seasons with the learned model's own walk-forward forecasts.

    Rule (fixed before the comparison): the highest top-five return pooled over
    both tuning seasons among settings whose average error is no more than
    MAE_MARGIN worse than the learned model's in either season. If none
    qualifies, the ensemble is not a candidate.
    """
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.evaluate import backtest

    started = time.time()
    learned_data = load_dataset(conn)
    frames = with_components(conn, learned_data, log=log)
    results, parts_by_config = {}, {}
    for season in TUNING_SEASONS:
        weeks = {e["gameweek"] for e in learned_data[season]["examples"]}
        learned_part = backtest.cached("learned", season, weeks,
                                       lambda s=season: backtest.learned_forecasts(learned_data, s), log=log,
                                       fingerprint=backtest.fingerprint("learned", season, learned_data=learned_data))
        table = backtest.season_table(learned_data[season], frames[season], learned_part["frame"])
        for config in CONFIGS:
            log(f"{season}: {config['name']} walk-forward...")
            frame = walk_forward(learned_data, season, config)
            scored = table.merge(frame, on=["player_code", "gameweek"], how="left")
            core = scored[scored["core"] & scored["ensemble"].notna()]
            sources = ["ensemble", "learned", "nexus"]
            parts = backtest.ranking(learned_data[season]["rows"], core, sources)
            parts_by_config.setdefault(config["name"], {})[season] = parts
            results.setdefault(config["name"], {})[season] = {
                "accuracy": backtest.accuracy(core, sources),
                "ranking": backtest.ranking_summary(parts),
                "captaincy": backtest.captaincy(core, sources),
            }
    for name, seasons in results.items():
        weeks = {s: {} for s in ("ensemble", "learned", "nexus")}
        for season, parts in parts_by_config[name].items():
            for source in weeks:
                weeks[source].update({(season, w): v for w, v in parts[source]["weeks"].items()})
        seasons["pooled_ranking"] = backtest.ranking_summary({s: {"weeks": w} for s, w in weeks.items()})
        seasons["qualifies"] = all(
            seasons[s]["accuracy"]["ensemble"]["all"]["mae"]
            <= seasons[s]["accuracy"]["learned"]["all"]["mae"] + MAE_MARGIN for s in TUNING_SEASONS)
    qualified = [c["name"] for c in CONFIGS if results[c["name"]]["qualifies"]]
    chosen = max(qualified, key=lambda n: results[n]["pooled_ranking"]["ensemble"]["return"]) if qualified else None
    return {"version": ENSEMBLE_VERSION, "tuning_seasons": list(TUNING_SEASONS), "chosen": chosen,
            "results": results, "seconds": round(time.time() - started, 1)}


def chosen_config(name: str | None = None) -> dict | None:
    """The settings named `name`, by default those `select` chose (SELECTED); None if nothing qualified."""
    name = SELECTED if name is None else name
    return next((c for c in CONFIGS if c["name"] == name), None)


# --- live forecasts ----------------------------------------------------------


def live_components(state: dict) -> pd.DataFrame:
    """Nexus components per player and upcoming gameweek, from `nexus.upcoming`."""
    from fpl_nexus.models.components import expected_points

    inputs = state["inputs"]
    parts = expected_points(inputs.entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)
    parts["team_rate"] = inputs.entries["team_rate"].to_numpy()
    parts["against_rate"] = inputs.entries["against_rate"].to_numpy()
    parts["gameweek"] = inputs.entries["gameweek"].to_numpy()
    parts["row"] = parts.index
    means = parts.groupby(["row", "gameweek"])[list(COMPONENTS)].mean().reset_index()
    means["player_code"] = state["players"]["player_code"].to_numpy()[means["row"].to_numpy()]
    return means.rename(columns={name: f"nx_{name}" for name in COMPONENTS}).drop(columns="row")


def forecast(conn, config: dict, log=print, explain: bool = False) -> dict:
    """Expected points per player for the open deadline and the gameweeks after.

    Fitted on every finished gameweek since FIRST_SEASON; the live rows get the
    learned model's features and Nexus's components for the same deadline.
    Doubles sum, blanks are zero; availability is applied when scoring.
    """
    from fpl_nexus.advisor import learned
    from fpl_nexus.advisor.features import load_dataset, load_season, previous_summaries
    from fpl_nexus.models import nexus

    state = nexus.upcoming(conn)
    if state["target"] is None:
        return {"season": state["season"], "target": None, "players": {}}
    season, target, last = state["season"], state["target"], state["last"]
    learned_data = load_dataset(conn)
    with_components(conn, learned_data, log=log)
    train = [e for s in sorted(learned_data) if s >= FIRST_SEASON for e in learned_data[s]["examples"]]
    bundle = fit(train, config)
    digest = hashlib.sha256(json.dumps(train, sort_keys=True, default=str).encode())
    digest.update(state["artifact"].encode())
    rows, fixtures = load_season(conn, season)
    earlier = [s for s in sorted(learned_data) if s < season]
    previous = (previous_summaries(learned_data[earlier[-1]]["rows"])
                if earlier and int(season[:4]) == int(earlier[-1][:4]) + 1 else {})
    players = learned.load_players(conn, season)
    examples, keys = learned.upcoming_examples(rows, fixtures, previous, players, target, last - target + 1)
    for example, (code, _) in zip(examples, keys):
        example["player_code"] = code
    components = live_components(state)
    attach(examples, components)
    p_full = {(c, g): p for c, g, p in zip(components["player_code"], components["gameweek"], components["nx_p_full"])}
    names = {p["code"]: (p["web_name"], p["element_type"]) for p in players}
    result = {code: {"name": name, "position": position, "points": {gw: 0.0 for gw in range(target, last + 1)},
                     "p60": {}} for code, (name, position) in names.items()}
    for (code, gameweek), example, points in zip(keys, examples, predict(bundle, examples)):
        result[code]["points"][gameweek] = float(points) * example["fixture_count"]
        if example["fixture_count"] == 1 and (code, gameweek) in p_full:
            result[code]["p60"][gameweek] = float(p_full[code, gameweek])
    out = {"season": season, "target": target, "last": last, "trained_through": state["trained_through"],
           "config": config["name"], "players": result, "odds_mode": state["odds_mode"], "fixtures": state["fixtures"],
           "information_cutoff": state["information_cutoff"],
           "configuration": {"ensemble": config, **state["configuration"]}, "artifact": digest.hexdigest()}
    if explain:     # SHAP for the open gameweek, while the fitted model is at hand
        from fpl_nexus.evaluate import explain as explanations

        out["explanations"] = explanations.ensemble(bundle, examples, keys, target)
    return out


def record_forecast(conn, result: dict) -> dict:
    """Write the forecast to the prediction ledger as source "ensemble" (shadow)."""
    from fpl_nexus.evaluate import ledger

    if not result["players"]:
        return {"recorded": 0, "reason": "no open deadline"}
    players = result["players"]
    return ledger.record(
        conn, result["season"], "ensemble", {code: row["points"] for code, row in players.items()},
        p60={code: row["p60"] for code, row in players.items()},
        availability=ledger.forecast_availability(conn, result["season"], result["target"], result["last"]),
        model_version=f"{ENSEMBLE_VERSION} ({result['config']})", trained_through=result["trained_through"],
        gate_passed=None,
        target=result["target"], configuration=result["configuration"], fixtures=result["fixtures"],
        information_cutoff=result["information_cutoff"], odds_mode=result["odds_mode"],
        artifact_version=result["artifact"], input_details={"training_data_fingerprint": result["artifact"]},
    )


def _print_selection(report: dict) -> None:
    for name, seasons in report["results"].items():
        line = []
        for season in report["tuning_seasons"]:
            part = seasons[season]
            acc, rank = part["accuracy"], part["ranking"]
            line.append(f"{season}: MAE ens {acc['ensemble']['all']['mae']:.3f} learned "
                        f"{acc['learned']['all']['mae']:.3f} nexus {acc['nexus']['all']['mae']:.3f}; top-5 ens "
                        f"{rank['ensemble']['return']:.2f} learned {rank['learned']['return']:.2f} nexus "
                        f"{rank['nexus']['return']:.2f}; captain ens {part['captaincy']['ensemble']['mean']:.2f} "
                        f"learned {part['captaincy']['learned']['mean']:.2f}")
        pooled = seasons["pooled_ranking"]
        print(f"{name} ({'qualifies' if seasons['qualifies'] else 'error too high'}):")
        for item in line:
            print(f"  {item}")
        print(f"  pooled top-5: ens {pooled['ensemble']['return']:.3f} (vs learned 95% "
              f"{pooled['ensemble']['minus_incumbent_95']}), learned {pooled['learned']['return']:.3f}, "
              f"nexus {pooled['nexus']['return']:.3f}")
    print(f"Chosen: {report['chosen']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("select", help="choose the settings on the tuning seasons")
    show = commands.add_parser("predict", help="forecast the open deadline and the gameweeks after")
    show.add_argument("--top", type=int, default=5, help="players shown per position")
    show.add_argument("--save", action="store_true", help="record the forecast in the ledger as 'ensemble'")
    args = parser.parse_args()
    from fpl_nexus.db.connection import get_connection

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # player names are not all ASCII
    if args.command == "predict":
        config = chosen_config()
        if config is None:
            print("No settings chosen yet: run `python -m fpl_nexus.models.ensemble select` first.")
            return
        with get_connection() as conn:
            result = forecast(conn, config, explain=args.save)
            if result["target"] is None:
                print("No upcoming deadline.")
                return
            target = result["target"]
            print(f"{ENSEMBLE_VERSION} ({config['name']}): GW{target} expected points, "
                  f"results through GW{result['trained_through']}")
            ranked = sorted(result["players"].values(), key=lambda row: -row["points"][target])
            for position, label in ((1, "GKP"), (2, "DEF"), (3, "MID"), (4, "FWD")):
                best = [row for row in ranked if row["position"] == position][:args.top]
                print(f"  {label}: " + ", ".join(f"{row['name']} {row['points'][target]:.2f}" for row in best))
            if args.save:
                print(f"Ledger: {record_forecast(conn, result)}")
                from fpl_nexus.evaluate import explain as explanations

                shap_part = result.get("explanations") or {}
                stored = explanations.store(conn, result["season"], target, "ensemble",
                                            f"{ENSEMBLE_VERSION} ({config['name']})", shap_part.get("players", {}),
                                            shap_part.get("importance"), result["trained_through"])
                print(f"Explanations: {stored} players")
                conn.commit()
        return

    if args.command == "select":
        with get_connection() as conn:
            report = select(conn)
        path = Path(MODEL_DIR) / SELECTION
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        _print_selection(report)
        print(f"Saved to {path} ({report['seconds']} s)")


if __name__ == "__main__":
    main()
