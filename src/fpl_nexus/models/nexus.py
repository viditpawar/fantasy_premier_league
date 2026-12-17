"""FPL Nexus expected points: assembly and evaluation (phase 2, shadow only).

Expected points per player and fixture come from the component estimators
(`components.py`) on the history features (`players.py`), with each club's
expected goals for and against from the match model fitted at the same
deadline. Nothing here feeds the advisor yet: `learned-hgb-v3` keeps advising
until Nexus beats it in the deadline-by-deadline backtest (phase 5).

`python -m fpl_nexus.models.nexus predict --save` records the forecast for
the open deadline in the prediction ledger as source "nexus".
`python -m fpl_nexus.models.nexus evaluate` compares Nexus with the learned
model and five-week form on the same examples, with the learned model's own
protocol: the held-out season is predicted by one fit on earlier seasons, and
the current season walk-forward, refitting before every gameweek.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR
from fpl_nexus.models import match
from fpl_nexus.models.components import (
    Settings,
    club_weights,
    expected_points,
    fit_minutes,
    minutes_class,
    naive_minutes,
    predict_minutes,
    priors,
    shrunk_rates,
)
from fpl_nexus.models.players import history_features, load_rows, queries_for_rows
from fpl_nexus.models.scoring import DEF, FWD, GKP, MID, Rules, rules_for

MODEL_NAME = "nexus-components-v1"
REPORT = "nexus-report.json"
POSITION_NAMES = {GKP: "GKP", DEF: "DEF", MID: "MID", FWD: "FWD"}


@dataclass
class Data:
    matches: match.Matches
    rows: pd.DataFrame          # one row per player and gameweek (players.load_rows)
    frame: pd.DataFrame         # rows plus history features at that gameweek's deadline
    fixtures: pd.DataFrame = field(default_factory=pd.DataFrame)  # per row and fixture: team rates


def team_rates(matches: match.Matches, seasons, config: dict = match.CONFIG) -> pd.DataFrame:
    """The match model's expected goals per fixture, each fitted at its deadline."""
    from joblib import Parallel, delayed

    runs = Parallel(n_jobs=-1)(delayed(match.walk_forward)(matches, s, config) for s in seasons)
    records = []
    for season, run in zip(seasons, runs):
        if not run["matches"]:
            continue
        for i, (home_rate, away_rate) in zip(run["index"], run["model"]):
            records.append((season, int(matches.fixture[i]), matches.codes[matches.home[i]],
                            matches.codes[matches.away[i]], float(home_rate), float(away_rate)))
    return pd.DataFrame(records, columns=["season", "fixture", "home_code", "away_code", "home_rate", "away_rate"])


def fixture_entries(rows: pd.DataFrame, rates: pd.DataFrame) -> pd.DataFrame:
    """One entry per row and fixture (two for a double), with its club's rates."""
    exploded = rows[["season", "club", "fixtures"]].explode("fixtures").dropna(subset=["fixtures"])
    exploded["fixture"] = exploded["fixtures"].astype(int)
    merged = exploded.drop(columns="fixtures").reset_index().merge(rates, on=["season", "fixture"])
    home = merged["club"] == merged["home_code"]
    merged = merged[home | (merged["club"] == merged["away_code"])]
    home = merged["club"] == merged["home_code"]
    merged["team_rate"] = np.where(home, merged["home_rate"], merged["away_rate"])
    merged["against_rate"] = np.where(home, merged["away_rate"], merged["home_rate"])
    return merged.set_index("index")[["fixture", "club", "team_rate", "against_rate"]]


def prepare(conn, settings: Settings, seasons=None, odds_mode=match.odds.RECONSTRUCTED) -> Data:
    """Load rows and history features; add the match model's rates for `seasons`."""
    matches = match.load_matches(conn, odds_mode)
    rows = load_rows(conn, matches)
    data = Data(matches, rows, features(rows, settings))
    if seasons:
        data.fixtures = fixture_entries(rows, team_rates(matches, list(seasons)))
    return data


def features(rows: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    queries = queries_for_rows(rows, sorted(rows["season"].unique()))
    history = history_features(rows, queries, settings.history)
    frame = rows.join(history, how="inner")
    # A player with no earlier row (a new signing) is priced as listed.
    frame["price"] = frame["price"].fillna(frame["value"] / 10)
    frame["season_week"] = frame["gameweek"]
    return frame


# --- predictions -------------------------------------------------------------


def minutes_for(data: Data, target: pd.DataFrame, walk_forward: bool) -> pd.DataFrame:
    """0 / 1-59 / 60+ chances for target rows, from fits on earlier matches only.

    The classifier learns from single-fixture rows. Held out: one fit on
    earlier seasons. Walk-forward: a refit before every gameweek, adding the
    season's matches known at its deadline.
    """
    from joblib import Parallel, delayed

    single = data.frame[data.frame["fixture_count"] == 1]
    season = target["season"].iloc[0]
    earlier = single[single["season"] < season]
    if not walk_forward:
        model = fit_minutes(earlier)
        return pd.DataFrame(predict_minutes(model, target), index=target.index)

    def one(gameweek, week):
        cutoff = week["deadline"].iloc[0]
        known = single[(single["season"] == season) & (single["kickoff"] + match.RESULT_DELAY_DAYS < cutoff)]
        model = fit_minutes(pd.concat([earlier, known]))
        return pd.DataFrame(predict_minutes(model, week), index=week.index)

    parts = Parallel(n_jobs=-1)(delayed(one)(gw, week) for gw, week in target.groupby("gameweek"))
    return pd.concat(parts)


def aligned(minutes: np.ndarray | pd.DataFrame, index: pd.Index) -> pd.DataFrame:
    """Minutes chances in the target's row order.

    A frame is matched by its index: walk-forward chances come back grouped by
    gameweek, not in the target's order. A plain array must already be in order.
    """
    if isinstance(minutes, pd.DataFrame):
        minutes = minutes.reindex(index)
        if minutes.isna().any().any():
            raise ValueError("Minutes chances are missing for some target rows.")
        return minutes
    return pd.DataFrame(np.asarray(minutes), index=index)


@dataclass
class Inputs:
    """What expected points and the simulation need for player-fixture entries.

    Every frame and array is aligned with `entries`, whose index is the
    player's row (repeated for a double) and which holds fixture, club,
    team_rate, against_rate and position.
    """

    entries: pd.DataFrame
    history: pd.DataFrame   # history features at the deadline
    rates: pd.DataFrame     # shrunk shares and per-90 rates (components.shrunk_rates)
    minutes: np.ndarray     # chances of 0, 1-59 and 60+ minutes
    prior: dict             # position averages at the deadline (components.priors)
    rules: Rules
    season: str
    cutoff: float


def week_inputs(data: Data, week: pd.DataFrame, minutes: pd.DataFrame, settings: Settings) -> Inputs | None:
    """Inputs for one gameweek's target rows, from what was known at its deadline."""
    season, cutoff = week["season"].iloc[0], week["deadline"].iloc[0]
    entries = data.fixtures[data.fixtures.index.isin(week.index)]
    if entries.empty:
        return None
    prior = priors(data.rows, cutoff, settings)
    rates = shrunk_rates(week, prior, settings)
    entries = entries.assign(position=week.loc[entries.index, "position"].to_numpy())
    chances = minutes.loc[entries.index].to_numpy()
    rates = club_weights(entries, rates.loc[entries.index], chances, prior)
    return Inputs(entries, week.loc[entries.index], rates, chances, prior, rules_for(season), season, cutoff)


def target_weeks(data: Data, target: pd.DataFrame, minutes: np.ndarray | pd.DataFrame, settings: Settings):
    """Inputs for each gameweek of the target rows, in order."""
    minutes = aligned(minutes, target.index)
    for _, week in target.groupby(["season", "gameweek"]):
        inputs = week_inputs(data, week, minutes, settings)
        if inputs is not None:
            yield inputs


def predict(data: Data, target: pd.DataFrame, minutes: np.ndarray | pd.DataFrame,
            settings: Settings) -> pd.DataFrame:
    """Expected points per target row (per fixture, averaged over a double)."""
    out = []
    for inputs in target_weeks(data, target, minutes, settings):
        parts = expected_points(inputs.entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)
        parts["team_rate"] = inputs.entries["team_rate"]
        parts["against_rate"] = inputs.entries["against_rate"]
        out.append(parts.groupby(level=0).mean())
    return pd.concat(out).reindex(target.index)


def predict_season(data: Data, season: str, settings: Settings, walk_forward: bool) -> pd.DataFrame:
    target = data.frame[data.frame["season"] == season]
    target = target[target.index.isin(data.fixtures.index)]
    return predict(data, target, minutes_for(data, target, walk_forward), settings)


# --- live forecasts ----------------------------------------------------------

HORIZON = 6


def upcoming(conn, settings: Settings | None = None, now: float | None = None,
             horizon: int = HORIZON) -> dict:
    """Inputs for every player's fixtures from the open deadline on.

    Everything is fitted on matches known now: the match model's rates, the
    minutes classifier and the position averages. Form is fixed at now; later
    gameweeks change only the fixture. Returns the season, the first and last
    gameweek, the players frame and `Inputs` whose entries also carry the
    gameweek and kickoff in days (None as target when no deadline is open).
    """
    from datetime import UTC, datetime

    from fpl_nexus.advisor.gameweeks import LATEST_COMPLETED

    settings = settings or Settings()
    now = match._days(datetime.now(UTC)) if now is None else now
    cutoff = datetime.fromtimestamp(now * 86400, UTC)
    matches = match.load_matches(conn, cutoff=cutoff)
    season = max(matches.season)
    target = match.open_gameweek(matches, season, now)
    if target is None:
        return {"season": season, "target": None}
    last = min(target + horizon - 1, 38)
    model = match.fit(matches, now, match.CONFIG)
    index = np.flatnonzero((matches.season == season) & (matches.gameweek >= target)
                           & (matches.gameweek <= last) & ~matches.done)
    home_rate, away_rate = match.expected_goals(model, matches, index, match.CONFIG["odds_weight"], cutoff=now)

    rows = load_rows(conn, matches)
    players = pd.DataFrame(conn.execute(
        """select p.code, p.id, t.code, p.element_type, p.now_cost, p.web_name
           from players p join teams t on t.season = p.season and t.id = p.team_id
           where p.season = %s and p.element_type between 1 and 4""", (season,),
    ).fetchall(), columns=["player_code", "player_id", "club", "position", "now_cost", "name"])
    queries = pd.DataFrame({"query_id": players.index, "player_code": players["player_code"], "time": now})
    frame = players.join(history_features(rows, queries, settings.history))
    frame["price"] = frame["price"].fillna(frame["now_cost"] / 10)
    frame["season_week"] = target

    single = features(rows, settings)
    single = single[(single["fixture_count"] == 1) & (single["kickoff"] + match.RESULT_DELAY_DAYS < now)]
    minutes = predict_minutes(fit_minutes(single), frame)
    prior = priors(rows, now, settings)
    rates = shrunk_rates(frame, prior, settings)

    entries = []
    clubs = frame["club"].to_numpy()
    for i, (home, away) in zip(index, zip(home_rate, away_rate)):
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
    known = rows.loc[rows["kickoff"] + match.RESULT_DELAY_DAYS < now].drop(columns="fixtures")
    known = known.sort_values(["season", "gameweek", "player_code"])
    fingerprint = hashlib.sha256(pd.util.hash_pandas_object(known, index=False).to_numpy().tobytes())
    fingerprint.update(match.training_fingerprint(matches, now).encode())
    return {"season": season, "target": target, "last": last, "now": now, "players": frame, "rows": rows,
            "trained_through": conn.execute(LATEST_COMPLETED, (season,)).fetchone()[0], "inputs": inputs,
            "information_cutoff": cutoff, "odds_mode": matches.odds_mode,
            "fixtures": match.fixture_inputs(matches, index, match.CONFIG["odds_weight"], now),
            "configuration": {"components": asdict(settings), "match": match.CONFIG},
            "artifact": fingerprint.hexdigest()}


def forecast(conn, settings: Settings | None = None, now: float | None = None,
             horizon: int = HORIZON) -> dict:
    """Expected points per player for the open deadline and the gameweeks after.

    Doubles sum, blanks are zero. These are raw forecasts: availability
    (injury flags) is applied when scoring.
    """
    state = upcoming(conn, settings, now, horizon)
    if state["target"] is None:
        return {"season": state["season"], "target": None, "players": {}}
    return {key: state[key] for key in ("season", "target", "last", "trained_through", "odds_mode", "fixtures",
                                       "information_cutoff", "configuration", "artifact")} | {
        "players": per_player(state)}


def per_player(state: dict) -> dict:
    """Expected points by gameweek per player code from `upcoming` inputs."""
    inputs, frame = state["inputs"], state["players"]
    target, last = state["target"], state["last"]
    parts = expected_points(inputs.entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)
    parts["gameweek"] = inputs.entries["gameweek"].to_numpy()
    totals = parts.groupby([parts.index, "gameweek"])["points"].sum()
    counts = parts.groupby([parts.index, "gameweek"]).size()
    p_full = dict(zip(inputs.entries.index, inputs.minutes[:, 2]))
    result = {}
    for i, player in frame.iterrows():
        points = {gw: 0.0 for gw in range(target, last + 1)}
        p60 = {}
        for gw in range(target, last + 1):
            if (i, gw) in totals.index:
                points[gw] = float(totals[(i, gw)])
                if counts[(i, gw)] == 1:
                    p60[gw] = float(p_full[i])
        result[int(player["player_code"])] = {"name": player["name"], "position": int(player["position"]),
                                              "points": points, "p60": p60}
    return result


def record_forecast(conn, result: dict) -> dict:
    """Write the forecast to the prediction ledger as source "nexus" (shadow)."""
    from fpl_nexus.evaluate import ledger

    if not result["players"]:
        return {"recorded": 0, "reason": "no open deadline"}
    players = result["players"]
    return ledger.record(
        conn, result["season"], "nexus",
        {code: row["points"] for code, row in players.items()},
        p60={code: row["p60"] for code, row in players.items()},
        availability=ledger.forecast_availability(conn, result["season"], result["target"], result["last"]),
        model_version=MODEL_NAME, trained_through=result["trained_through"], gate_passed=None,
        target=result["target"], configuration=result["configuration"], fixtures=result["fixtures"],
        information_cutoff=result["information_cutoff"], odds_mode=result["odds_mode"],
        artifact_version=result["artifact"], input_details={"training_data_fingerprint": result["artifact"]},
    )


# --- evaluation --------------------------------------------------------------


def _poisson_deviance(actual, mean) -> float:
    actual, mean = np.asarray(actual, float), np.clip(np.asarray(mean, float), 1e-9, None)
    term = np.where(actual > 0, actual * np.log(np.where(actual > 0, actual, 1) / mean), 0.0)
    return float(2 * np.mean(term - (actual - mean)))


def _log_loss(probabilities: np.ndarray, labels: np.ndarray) -> float:
    chosen = probabilities[np.arange(len(labels)), labels]
    return float(-np.mean(np.log(np.clip(chosen, 1e-12, 1))))


def components_report(target: pd.DataFrame, parts: pd.DataFrame) -> dict:
    """Calibration of each part on single-fixture rows: totals and losses."""
    single = (target["fixture_count"] == 1) & parts["points"].notna()
    t, p = target[single], parts[single]
    labels = minutes_class(t["minutes"])
    probabilities = p[["p_none", "p_short", "p_full"]].to_numpy()
    played = t["minutes"] > 0
    full = t["minutes"] >= 60
    report = {
        "rows": len(t),
        "minutes": {
            "log_loss": round(_log_loss(probabilities, labels), 4),
            "naive_log_loss": round(_log_loss(naive_minutes(t), labels), 4),
            "predicted_60_share": round(float(p["p_full"].mean()), 4),
            "actual_60_share": round(float(full.mean()), 4),
        },
    }
    for name, column in (("goals", "goals"), ("assists", "assists")):
        report[name] = {
            "predicted": round(float(p[f"expected_{name}"].sum()), 1),
            "actual": round(float(t[column].sum()), 1),
            "deviance": round(_poisson_deviance(t[column], p[f"expected_{name}"]), 4),
        }
    report["clean_sheets"] = {
        "predicted": round(float(p["clean_sheet_chance"].sum()), 1),
        "actual": round(float(t["clean_sheets"].sum()), 1),
        "brier": round(float(np.mean((p["clean_sheet_chance"] - (t["clean_sheets"] > 0)) ** 2)), 4),
    }
    known = t["defensive"].notna() & (t["position"] != GKP)
    if known.any():
        threshold = np.where(t.loc[known, "position"] == DEF, 10, 12)
        hit = (t.loc[known, "defensive"] >= threshold).astype(float)
        report["defensive"] = {
            "predicted": round(float(p.loc[known, "defensive_chance"].sum()), 1),
            "actual": round(float(hit.sum()), 1),
            "brier": round(float(np.mean((p.loc[known, "defensive_chance"] - hit) ** 2)), 4),
        }
    keepers = t["position"] == GKP
    report["save_points"] = {
        "predicted": round(float(p.loc[keepers, "saves"].sum()), 1),
        "actual": round(float((t.loc[keepers, "saves"] // 3).sum()), 1),
    }
    report["bonus"] = {
        "predicted": round(float(p["bonus"].sum()), 1),
        "actual": round(float(t["bonus"].sum()), 1),
        "mae_played": round(float((p.loc[played, "bonus"] - t.loc[played, "bonus"]).abs().mean()), 4),
    }
    report["points"] = {
        "predicted": round(float(p["points"].sum()), 1),
        "actual": round(float(t["points"].sum()), 1),
    }
    return report


def _errors(actual: np.ndarray, predicted: np.ndarray) -> dict:
    difference = predicted - actual
    return {
        "mae": round(float(np.abs(difference).mean()), 4),
        "rmse": round(float(np.sqrt((difference**2).mean())), 4),
        "bias": round(float(difference.mean()), 4),
    }


def _ranking_by_week(rows: list[dict], predictions: dict) -> dict:
    from fpl_nexus.advisor.evaluation import evaluate_rankings

    report = evaluate_rankings(rows, scorer=lambda row, _: predictions.get((row["player_code"], row["gameweek"])))
    return {w["gameweek"]: w for w in report["weeks"]}


def head_to_head(examples: list[dict], rows: list[dict], nexus: dict, learned: dict) -> dict:
    """Points errors and top-five ranking returns on identical examples."""
    from fpl_nexus.advisor.learned import ranking_interval

    keys = [(e["player_code"], e["gameweek"]) for e in examples]
    shared = [i for i, k in enumerate(keys) if k in nexus and k in learned]
    actual = np.array([examples[i]["target_points"] for i in shared])
    form = np.array([0.0 if np.isnan(examples[i]["points_5"]) else examples[i]["points_5"] for i in shared])
    regular = np.array([examples[i]["minutes_5"] >= 60 for i in shared])
    result = {"examples": len(shared), "missing_nexus": sum(k not in nexus for k in keys), "errors": {}}
    for name, values in (("nexus", np.array([nexus[keys[i]] for i in shared])),
                         ("learned", np.array([learned[keys[i]] for i in shared])), ("form", form)):
        result["errors"][name] = {"all": _errors(actual, values), "regular": _errors(actual[regular], values[regular])}
    shared_keys = {keys[i] for i in shared}
    nexus_weeks = _ranking_by_week(rows, {k: v for k, v in nexus.items() if k in shared_keys})
    learned_weeks = _ranking_by_week(rows, {k: v for k, v in learned.items() if k in shared_keys})
    weeks = sorted(set(nexus_weeks) & set(learned_weeks))
    paired = [{"selected": nexus_weeks[w]["selected"], "model_return": nexus_weeks[w]["model_return"],
               "baseline_return": learned_weeks[w]["model_return"]} for w in weeks]
    count = sum(p["selected"] for p in paired) or 1

    def mean(key, table):
        return round(sum(table[w][key] * table[w]["selected"] for w in weeks) / count, 3)

    result["ranking"] = {
        "weeks": len(weeks),
        "nexus_return": mean("model_return", nexus_weeks),
        "learned_return": mean("model_return", learned_weeks),
        "form_return": mean("baseline_return", nexus_weeks),
        "nexus_minus_learned_interval_95": ranking_interval(paired),
        "method": "Top five per position each gameweek, same eligible pool as the learned gate; "
                  "actual points per fixture; paired bootstrap of whole gameweeks.",
    }
    return result


def learned_predictions(learned_data: dict, holdout: str, current: str) -> dict[str, dict]:
    """learned-hgb-v3 with its selected configuration and evaluation protocol."""
    from fpl_nexus.advisor import learned
    from fpl_nexus.advisor.features import known_before

    config, _ = learned.select_config(learned_data, holdout)
    seasons = sorted(learned_data)
    train = [e for s in seasons if s < holdout for e in learned_data[s]["examples"]]
    test = learned_data[holdout]["examples"]
    bundle = learned.fit(train, config)
    result = {holdout: {(e["player_code"], e["gameweek"]): p for e, (p, _) in zip(test, learned.predict(bundle, test))}}
    past = [e for s in seasons if s < current for e in learned_data[s]["examples"]]
    examples = learned_data[current]["examples"]
    walk = {}
    for gameweek in sorted({e["gameweek"] for e in examples}):
        week = [e for e in examples if e["gameweek"] == gameweek]
        cutoff = week[0].get("deadline_time")
        before = [e for e in examples if e["gameweek"] < gameweek and known_before(e, cutoff)]
        predictions = learned.predict(learned.fit(past + before, config), week)
        walk.update({(e["player_code"], gameweek): p for e, (p, _) in zip(week, predictions)})
    result[current] = walk
    return {"config": config, **result}


def evaluate(conn, settings: Settings | None = None) -> dict:
    """Nexus against learned-hgb-v3 and form on the held-out and current seasons."""
    from fpl_nexus.advisor.features import load_dataset

    settings = settings or Settings()
    started = time.time()
    learned_data = load_dataset(conn)
    seasons = sorted(learned_data)
    current, holdout = seasons[-1], seasons[-2]
    data = prepare(conn, settings, seasons=[holdout, current])
    learned = learned_predictions(learned_data, holdout, current)
    report = {
        "model": MODEL_NAME, "settings": asdict(settings), "match_model": match.CONFIG,
        "learned_config": learned["config"]["name"], "seasons": {},
    }
    for season, walk_forward in ((holdout, False), (current, True)):
        target = data.frame[(data.frame["season"] == season) & data.frame.index.isin(data.fixtures.index)]
        parts = predict_season(data, season, settings, walk_forward)
        nexus = {(c, g): float(p) for c, g, p in zip(target["player_code"], target["gameweek"], parts["points"])
                 if not np.isnan(p)}
        report["seasons"][season] = {
            "protocol": "walk-forward, refit before every gameweek" if walk_forward else "one fit on earlier seasons",
            "components": components_report(target, parts),
            "head_to_head": head_to_head(learned_data[season]["examples"], learned_data[season]["rows"],
                                         nexus, learned[season]),
        }
    report["seconds"] = round(time.time() - started, 1)
    return report


def _print(report: dict) -> None:
    print(f"{report['model']} vs learned-hgb-v3 ({report['learned_config']}) and five-week form")
    for season, part in report["seasons"].items():
        h = part["head_to_head"]
        print(f"\n{season} ({part['protocol']}), {h['examples']} examples:")
        for group in ("all", "regular"):
            line = "  ".join(f"{name} {h['errors'][name][group]['mae']:.3f}" for name in ("nexus", "learned", "form"))
            print(f"  MAE {group:<8} {line}")
        r = h["ranking"]
        print(f"  top-5 return over {r['weeks']} weeks: nexus {r['nexus_return']}, learned {r['learned_return']}, "
              f"form {r['form_return']}; nexus - learned 95% {r['nexus_minus_learned_interval_95']}")
        c = part["components"]
        print(f"  minutes log loss {c['minutes']['log_loss']} (naive {c['minutes']['naive_log_loss']}); "
              f"60+ predicted {c['minutes']['predicted_60_share']:.1%}, actual {c['minutes']['actual_60_share']:.1%}")
        for name in ("goals", "assists", "clean_sheets", "defensive", "save_points", "bonus", "points"):
            if name in c:
                print(f"  {name:<13} predicted {c[name]['predicted']:>8}  actual {c[name]['actual']:>8}")


def _print_forecast(result: dict, top: int) -> None:
    target = result["target"]
    print(f"{MODEL_NAME}: GW{target} expected points (before availability), "
          f"results through GW{result['trained_through']}")
    ranked = sorted(result["players"].values(), key=lambda row: -row["points"][target])
    for position, name in POSITION_NAMES.items():
        best = [row for row in ranked if row["position"] == position][:top]
        line = ", ".join(f"{row['name']} {row['points'][target]:.2f}" for row in best)
        print(f"  {name}: {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("evaluate", help="compare with learned-hgb-v3 and form; saves the report")
    show = commands.add_parser("predict", help="forecast the open deadline and the gameweeks after")
    show.add_argument("--top", type=int, default=5, help="players shown per position")
    show.add_argument("--save", action="store_true",
                      help=f"record the next {HORIZON} gameweeks in the prediction ledger as source 'nexus'")
    args = parser.parse_args()
    from fpl_nexus.db.connection import get_connection

    if args.command == "predict":
        with get_connection() as conn:
            result = forecast(conn)
            if result["target"] is None:
                print("No upcoming deadline.")
                return
            _print_forecast(result, args.top)
            if args.save:
                print(f"Ledger: {record_forecast(conn, result)}")
                conn.commit()
        return

    if args.command == "evaluate":
        with get_connection() as conn:
            report = evaluate(conn)
        path = Path(MODEL_DIR) / REPORT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        _print(report)
        print(f"\nReport saved to {path}")


if __name__ == "__main__":
    main()
