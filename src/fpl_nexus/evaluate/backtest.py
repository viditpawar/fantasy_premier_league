"""FPL Nexus phase 5: deadline-by-deadline backtest of every points source.

Each source forecasts every gameweek of the replayed seasons (2025-26 and the
finished weeks of this season) from what was known at that deadline:

- ``nexus``: nexus-components-v1 as deployed, its minutes classifier refitted
  before every gameweek and the match model fitted at each deadline;
- ``learned``: learned-hgb-v3 refitted before every gameweek on earlier seasons
  plus the season's finished weeks, with the configuration live training would
  have chosen (from seasons before the replayed one);
- ``blend``: the mean of the two, with no tuned weight;
- ``form``: points per match over the last five gameweeks;
- ``season``: points per match so far this season (the highest scorers);
- ``ensemble``: nexus-ensemble-v1 (`models.ensemble`), gradient boosting over the
  Nexus components and the learned model's features, refitted before every
  gameweek with the settings chosen on 2023-24 and 2024-25. Added after the
  first run, with the promotion rule unchanged.

FPL's own expected points are not a source here. The archive's values were
recorded after each gameweek and include its result: they correlate 0.60-0.66
with that week's points and 0.23-0.25 with the next week's. FPL's real
pre-deadline forecast is in the prediction ledger (``fpl-ep``) from GW15 of
2026-27.

Two kinds of test follow. Forecasts: error, top five per position, rank
correlation, captaincy and the 60-minute chance. Decisions: each source plays
each season through one identical rule (the advisor's squad optimizer, one free
transfer a week, banking up to five, no hits or chips) and is scored on actual
points, with and without transfers.

The promotion rule (`promotion`) was fixed in docs/nexus-roadmap.md before the
first run. Forecasts are cached per season in the model directory, so a rerun
only rebuilds a season with newly finished gameweeks.

    python -m fpl_nexus.evaluate.backtest            # build what is missing, then report
    python -m fpl_nexus.evaluate.backtest --rebuild  # refit every forecast
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR

INCUMBENT = "learned"
CANDIDATES = ("nexus", "blend", "ensemble")
SOURCES = ("nexus", "learned", "blend", "form", "season", "ensemble")
REPLAYED = ("nexus", "learned", "blend", "form", "season", "ensemble")
MAE_MARGIN = 0.01
TOP = 5
REGULAR_MINUTES = 60   # average minutes over the last five gameweeks
BUY_MINUTES = 60       # replay: average minutes over the last three before a purchase
START_BUDGET = 1000    # tenths of a million
REPORT = "nexus-backtest.json"
CACHE = "backtest-{season}-{kind}.pkl"
POSITIONS = ("GKP", "DEF", "MID", "FWD")


# --- forecasts ---------------------------------------------------------------


def learned_forecasts(learned_data: dict, season: str) -> tuple[pd.DataFrame, str]:
    """learned-hgb-v3 refitted before every gameweek of `season`."""
    from fpl_nexus.advisor import learned
    from fpl_nexus.advisor.features import known_before

    earlier = [s for s in sorted(learned_data) if s < season]
    # Live training picks its configuration with the season before its holdout.
    config, _ = learned.select_config(learned_data, earlier[-1])
    past = [e for s in earlier for e in learned_data[s]["examples"]]
    examples = learned_data[season]["examples"]
    records = []
    for gameweek in sorted({e["gameweek"] for e in examples}):
        week = [e for e in examples if e["gameweek"] == gameweek]
        cutoff = week[0].get("deadline_time")
        before = [e for e in examples if e["gameweek"] < gameweek and known_before(e, cutoff)]
        bundle = learned.fit(past + before, config)
        for example, (points, p60) in zip(week, learned.predict(bundle, week)):
            records.append((example["player_code"], gameweek, points, p60))
    frame = pd.DataFrame(records, columns=["player_code", "gameweek", "learned", "p60_learned"])
    return frame, config["name"]


def nexus_forecasts(conn, season: str) -> pd.DataFrame:
    """nexus-components-v1, walk-forward through `season`, with its components as `nx_*`."""
    from fpl_nexus.models import nexus
    from fpl_nexus.models.components import Settings
    from fpl_nexus.models.ensemble import COMPONENTS

    settings = Settings()
    data = nexus.prepare(conn, settings, seasons=[season])
    parts = nexus.predict_season(data, season, settings, walk_forward=True)
    rows = data.frame.loc[parts.index]
    frame = pd.DataFrame({
        "player_code": rows["player_code"].astype(int).to_numpy(),
        "gameweek": rows["gameweek"].astype(int).to_numpy(),
        **{f"nx_{name}": parts[name].to_numpy(dtype=float) for name in COMPONENTS},
    })
    return frame.assign(nexus=frame["nx_points"], p60_nexus=frame["nx_p_full"])


ROW_FIELDS = ("player_code", "gameweek", "position", "team_id", "value", "total_points", "minutes", "fixture_count")
EXAMPLE_FIELDS = {
    "points_5": "points_5", "points_season": "points_season", "prev_points": "prev_points_per_fixture",
    "minutes_3": "minutes_3", "minutes_5": "minutes_5", "target_points": "target_points", "target_60": "target_60",
}


def season_table(season_data: dict, nexus_frame: pd.DataFrame, learned_frame: pd.DataFrame,
                 extra: tuple[pd.DataFrame, ...] = ()) -> pd.DataFrame:
    """Every player row of a season (blanks included) with each source's forecast per fixture.

    `core` marks the rows both models forecast: the shared ground for every
    comparison and the pool the replays buy from.
    """
    rows = pd.DataFrame([{k: r[k] for k in ROW_FIELDS} for r in season_data["rows"]])
    features = pd.DataFrame([{"player_code": e["player_code"], "gameweek": e["gameweek"],
                              **{k: e[v] for k, v in EXAMPLE_FIELDS.items()}} for e in season_data["examples"]])
    table = rows.merge(features, on=["player_code", "gameweek"], how="left")
    for frame in (nexus_frame, learned_frame, *extra):
        table = table.merge(frame, on=["player_code", "gameweek"], how="left")
    if len(table) != len(rows):
        raise ValueError("A forecast matched a player-gameweek more than once.")
    for column in ("value", "total_points", "minutes", "fixture_count"):
        table[column] = table[column].astype(int)
    for column in ("points_5", "points_season", "prev_points", "minutes_3", "minutes_5", "target_points",
                   "target_60", "nexus", "p60_nexus", "learned", "p60_learned"):
        table[column] = pd.to_numeric(table[column], errors="coerce").astype(float)
    # Before a player's first match of the season, the baselines use last season's average.
    table["form"] = table["points_5"].fillna(table["prev_points"]).fillna(0.0)
    table["season"] = table["points_season"].fillna(table["prev_points"]).fillna(0.0)
    table["blend"] = (table["nexus"] + table["learned"]) / 2
    table["core"] = table["nexus"].notna() & table["learned"].notna() & (table["fixture_count"] > 0)
    return table


# --- forecast metrics --------------------------------------------------------


def errors(actual, predicted) -> dict:
    difference = np.asarray(predicted, float) - np.asarray(actual, float)
    return {"mae": round(float(np.abs(difference).mean()), 4),
            "rmse": round(float(np.sqrt((difference**2).mean())), 4),
            "bias": round(float(difference.mean()), 4)}


def accuracy(table: pd.DataFrame, sources) -> dict:
    """Error per fixture on the given rows: everyone, and regular starters."""
    regular = table["minutes_5"] >= REGULAR_MINUTES
    result = {"examples": len(table), "regular_examples": int(regular.sum())}
    for source in sources:
        result[source] = {"all": errors(table["target_points"], table[source]),
                          "regular": errors(table.loc[regular, "target_points"], table.loc[regular, source])}
    return result


def paired_interval(differences, weights=None, scale: float = 1.0, seed: int = 0) -> list[float] | None:
    """95% interval of a (weighted) mean difference, resampling whole gameweeks."""
    differences = np.asarray(differences, float)
    if len(differences) < 2:
        return None
    weights = np.ones(len(differences)) if weights is None else np.asarray(weights, float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(differences), size=(2000, len(differences)))
    boot = (differences[picks] * weights[picks]).sum(axis=1) / weights[picks].sum(axis=1)
    return [round(float(q) * scale, 3) for q in np.quantile(boot, [0.025, 0.975])]


def ranking(rows: list[dict], table: pd.DataFrame, sources) -> dict:
    """Top five per position each gameweek: the learned gate's pool and method.

    Every source ranks the same players (those in `table`), so the pools match.
    Returns per source the average actual points per pick, and per gameweek
    the picks made and their return, for pooling across seasons.
    """
    from fpl_nexus.advisor.evaluation import evaluate_rankings

    keys = list(zip(table["player_code"], table["gameweek"]))
    result = {}
    for source in sources:
        forecast = dict(zip(keys, table[source]))
        report = evaluate_rankings(rows, top_n=TOP, scorer=lambda row, _p, f=forecast: f.get(
            (row["player_code"], row["gameweek"])))
        result[source] = {"return": report["model_return"],
                          "weeks": {w["gameweek"]: (w["selected"], w["model_return"]) for w in report["weeks"]}}
    return result


def ranking_summary(parts: dict, incumbent: str = INCUMBENT) -> dict:
    """Pooled top-five return per source and its paired interval against the incumbent."""
    base = parts[incumbent]["weeks"]
    summary = {}
    for source, part in parts.items():
        weeks = sorted(set(part["weeks"]) & set(base))
        selected = np.array([part["weeks"][w][0] for w in weeks], float)
        own = np.array([part["weeks"][w][1] for w in weeks], float)
        other = np.array([base[w][1] for w in weeks], float)
        summary[source] = {
            "return": round(float((own * selected).sum() / selected.sum()), 3) if weeks else None,
            "weeks": len(weeks),
            "minus_incumbent_95": None if source == incumbent else paired_interval(own - other, selected),
        }
    return summary


def rank_correlation(table: pd.DataFrame, sources) -> dict:
    """Mean Spearman correlation per gameweek among regular starters."""
    from scipy.stats import spearmanr

    regular = table[table["minutes_5"] >= REGULAR_MINUTES]
    result = {}
    for source in sources:
        values = [spearmanr(week[source], week["target_points"]).statistic
                  for _, week in regular.groupby("gameweek") if len(week) >= 20]
        result[source] = round(float(np.nanmean(values)), 4) if values else None
    return result


def captaincy(table: pd.DataFrame, sources, incumbent: str = INCUMBENT) -> dict:
    """Actual gameweek points of each source's top pick among regular starters.

    Picks use the forecast for the whole gameweek (a double counts twice); the
    best actual score in the same pool is shown for scale.
    """
    regular = table[table["minutes_5"] >= REGULAR_MINUTES]
    picks = {source: {} for source in sources}
    best = {}
    for gameweek, week in regular.groupby("gameweek"):
        best[gameweek] = int(week["total_points"].max())
        for source in sources:
            score = week[source] * week["fixture_count"]
            order = np.lexsort((week["player_code"].to_numpy(), -score.to_numpy()))
            picks[source][gameweek] = int(week["total_points"].to_numpy()[order[0]])
    weeks = sorted(best)
    result = {"weeks": len(weeks), "best_possible": round(float(np.mean([best[w] for w in weeks])), 3)}
    base = np.array([picks[incumbent][w] for w in weeks], float)
    for source in sources:
        own = np.array([picks[source][w] for w in weeks], float)
        result[source] = {"mean": round(float(own.mean()), 3),
                          "minus_incumbent_95": None if source == incumbent else paired_interval(own - base)}
    return result


def minutes_check(table: pd.DataFrame) -> dict:
    """The 60-minute chance from each model on single-fixture rows: Brier, log loss, calibration."""
    rows = table[(table["fixture_count"] == 1) & table["target_60"].notna()
                 & table["p60_nexus"].notna() & table["p60_learned"].notna()]
    if rows.empty:
        return {}
    actual = rows["target_60"].to_numpy()
    base = actual.mean()
    result = {"examples": len(rows), "observed_rate": round(float(base), 4),
              "base_rate_brier": round(float(((base - actual) ** 2).mean()), 4)}
    for name in ("nexus", "learned"):
        p = np.clip(rows[f"p60_{name}"].to_numpy(), 1e-6, 1 - 1e-6)
        bins = np.minimum((p * 10).astype(int), 9)
        gap = sum(abs(p[bins == b].mean() - actual[bins == b].mean()) * (bins == b).sum()
                  for b in range(10) if (bins == b).any())
        result[name] = {
            "brier": round(float(((p - actual) ** 2).mean()), 4),
            "log_loss": round(float(-(actual * np.log(p) + (1 - actual) * np.log(1 - p)).mean()), 4),
            "calibration_error": round(float(gap / len(p)), 4),
        }
    return result


# --- decision replay ---------------------------------------------------------


def selling_price(bought: int, now: int) -> int:
    """FPL keeps half of any rise (rounded down to £0.1m) and passes on every fall."""
    return bought + (now - bought) // 2 if now > bought else now


def legal_formation(starters: list[int], position: dict[int, str]) -> bool:
    counts = {p: 0 for p in POSITIONS}
    for code in starters:
        counts[position[code]] += 1
    return counts["GKP"] == 1 and counts["DEF"] >= 3 and counts["MID"] >= 2 and counts["FWD"] >= 1


def pick_lineup(squad: list[int], position: dict[int, str], forecast: dict[int, float]) -> dict:
    """Best XI by forecast over legal formations; captain and vice the top two.

    The bench lists outfield players in forecast order; the reserve keeper is
    kept apart because he can only replace the keeper.
    """
    from fpl_nexus.advisor.model import FORMATIONS

    order = sorted(squad, key=lambda c: (-forecast.get(c, 0.0), c))
    groups = {p: [c for c in order if position[c] == p] for p in POSITIONS}
    best = None
    for defenders, midfielders, forwards in FORMATIONS:
        if (not groups["GKP"] or len(groups["DEF"]) < defenders or len(groups["MID"]) < midfielders
                or len(groups["FWD"]) < forwards):
            continue
        starters = (groups["GKP"][:1] + groups["DEF"][:defenders] + groups["MID"][:midfielders]
                    + groups["FWD"][:forwards])
        total = sum(forecast.get(c, 0.0) for c in starters)
        if best is None or total > best[0] + 1e-9:
            best = (total, starters)
    starters = best[1]
    bench = [c for c in order if c not in starters]
    ranked = sorted(starters, key=lambda c: (-forecast.get(c, 0.0), c))
    return {"starters": starters, "bench": [c for c in bench if position[c] != "GKP"],
            "keeper": next((c for c in bench if position[c] == "GKP"), None),
            "captain": ranked[0], "vice": ranked[1]}


def week_points(lineup: dict, position: dict[int, str], points: dict[int, int],
                minutes: dict[int, int]) -> tuple[int, int | None, list[int]]:
    """Actual points with automatic substitutions and the armband.

    Bench players come on in order for starters who did not play, when the
    formation stays legal; only the reserve keeper replaces the keeper. The
    vice takes the armband when the captain does not play.
    """
    def played(code):
        return code is not None and minutes.get(code, 0) > 0

    starters = list(lineup["starters"])
    keeper_slot = next(i for i, c in enumerate(starters) if position[c] == "GKP")
    if not played(starters[keeper_slot]) and played(lineup["keeper"]):
        starters[keeper_slot] = lineup["keeper"]
    for substitute in lineup["bench"]:
        if not played(substitute):
            continue
        for i, starter in enumerate(starters):
            if position[starter] == "GKP" or played(starter):
                continue
            trial = starters[:i] + [substitute] + starters[i + 1:]
            if legal_formation(trial, position):
                starters = trial
                break
    total = sum(points.get(c, 0) for c in starters)
    armband = (lineup["captain"] if played(lineup["captain"])
               else lineup["vice"] if played(lineup["vice"]) else None)
    if armband is not None:
        total += points.get(armband, 0)
    return total, armband, starters


def _player(row, forecast: float, gameweek: int, selling: int | None = None) -> dict:
    return {"player_id": int(row["player_code"]), "position": row["position"], "team_id": int(row["team_id"]),
            "now_cost": int(row["value"]), "selling_price": selling,
            "performance": {"predicted_points": {gameweek: float(forecast)}}}


def buy_pool(week: pd.DataFrame, forecast: pd.Series, owned, first: bool) -> list[dict]:
    """The advisor's pool: per position the best by forecast plus the cheapest.

    Only players both models forecast can be bought; after the first week a
    player also needs 60 minutes a match over his last three (the advisor's
    minutes bar for purchases).
    """
    from fpl_nexus.advisor.optimizer import POOL_BY_SCORE, POOL_CHEAPEST

    candidates = week[week["core"] & ~week["player_code"].isin(owned)]
    if not first:
        candidates = candidates[candidates["minutes_3"] >= BUY_MINUTES]
    gameweek = int(week["gameweek"].iloc[0])
    pool = []
    for position in POSITIONS:
        group = candidates[candidates["position"] == position]
        score = forecast.loc[group.index]
        by_score = group.iloc[np.lexsort((group["player_code"].to_numpy(), -score.to_numpy()))[:POOL_BY_SCORE]]
        cheapest = group.sort_values(["value", "player_code"]).head(POOL_CHEAPEST)
        for index in dict.fromkeys([*by_score.index, *cheapest.index]):
            pool.append(_player(group.loc[index], forecast.loc[index], gameweek))
    return pool


def replay(table: pd.DataFrame, source: str, transfers: bool = True) -> dict:
    """One season managed on `source`'s forecasts, scored on actual points.

    GW1 builds a £100m squad with the advisor's optimizer; each later week
    adds a free transfer (up to five banked) and the optimizer may use them.
    No hits, no chips. A player who leaves the league scores 0 and can still
    be sold at his last price.
    """
    from fpl_nexus.advisor.optimizer import solve_squad
    from fpl_nexus.advisor.rules import MAX_FREE_TRANSFERS

    squad: dict[int, int] = {}          # player code -> purchase price
    last: dict[int, dict] = {}          # player code -> last price, club and position seen
    bank, free, log = START_BUDGET, 0, []
    for gameweek, week in table.groupby("gameweek", sort=True):
        for row in week[["player_code", "value", "team_id", "position"]].to_dict("records"):
            last[row["player_code"]] = row
        forecast = (week[source].fillna(0.0) * week["fixture_count"]).where(week["core"], 0.0)
        by_code = dict(zip(week["player_code"], forecast))
        moves = 0
        if not squad:
            chosen = solve_squad([], buy_pool(week, forecast, (), first=True), [gameweek], bank, None)
            if chosen is None:
                raise RuntimeError(f"No legal opening squad for {source} in GW{gameweek}.")
            for player in chosen:
                squad[player["player_id"]] = player["now_cost"]
                bank -= player["now_cost"]
        elif transfers:
            free = min(free + 1, MAX_FREE_TRANSFERS)
            current = [_player(last[c], by_code.get(c, 0.0), gameweek, selling_price(bought, last[c]["value"]))
                       for c, bought in squad.items()]
            chosen = solve_squad(current, buy_pool(week, forecast, set(squad), first=False),
                                 [gameweek], bank, free)
            if chosen is not None:
                kept = {p["player_id"] for p in chosen}
                for code in [c for c in squad if c not in kept]:
                    bank += selling_price(squad.pop(code), last[code]["value"])
                for player in chosen:
                    if player["player_id"] not in squad:
                        squad[player["player_id"]] = player["now_cost"]
                        bank -= player["now_cost"]
                        moves += 1
                free -= moves
        position = {c: last[c]["position"] for c in squad}
        lineup = pick_lineup(list(squad), position, by_code)
        points, armband, _ = week_points(lineup, position, dict(zip(week["player_code"], week["total_points"])),
                                         dict(zip(week["player_code"], week["minutes"])))
        log.append({"gameweek": int(gameweek), "points": int(points), "transfers": moves, "free_after": free,
                    "bank": bank, "captain": lineup["captain"], "armband": armband, "squad": sorted(squad)})
    value = sum(selling_price(bought, last[c]["value"]) for c, bought in squad.items())
    return {"source": source, "transfers": transfers, "points": sum(w["points"] for w in log),
            "transfers_made": sum(w["transfers"] for w in log), "final_value": value + bank, "weeks": log}


# --- report ------------------------------------------------------------------


def season_report(table: pd.DataFrame, rows: list[dict], average: dict[int, float]) -> dict:
    core = table[table["core"]]
    sources = available(table)
    report = {
        "gameweeks": int(table["gameweek"].nunique()),
        "accuracy": accuracy(core, sources),
        "rank_correlation": rank_correlation(core, sources),
        "captaincy": captaincy(core, sources),
        "minutes": minutes_check(core),
    }
    parts = ranking(rows, core, sources)
    report["ranking"] = ranking_summary(parts)
    report["_ranking_weeks"] = {s: p["weeks"] for s, p in parts.items()}
    replays = {}
    for source in [s for s in REPLAYED if s in sources]:
        played = replay(table, source)
        kept = replay(table, source, transfers=False)
        replays[source] = {**{k: played[k] for k in ("points", "transfers_made", "final_value")},
                           "no_transfer_points": kept["points"],
                           "transfer_gain": played["points"] - kept["points"],
                           "weekly": [w["points"] for w in played["weeks"]],
                           "captains": [w["captain"] for w in played["weeks"]]}
    base = np.array(replays[INCUMBENT]["weekly"], float)
    for source, replayed in replays.items():
        if source != INCUMBENT:
            own = np.array(replayed["weekly"], float)
            replayed["minus_incumbent_95"] = paired_interval(own - base, scale=len(base))
    report["replay"] = replays
    weeks = [int(w) for w in sorted(table["gameweek"].unique())]
    if average and all(w in average for w in weeks):
        report["average_manager"] = round(sum(average[w] for w in weeks))
    return report


def available(table: pd.DataFrame) -> list[str]:
    """Sources with forecasts in this table (the ensemble appears once its settings are chosen)."""
    return [s for s in SOURCES if s in table.columns and table.loc[table["core"], s].notna().all()]


def pooled(seasons: dict) -> dict:
    """Top-five return and replay points over every replayed season."""
    sources = [s for s in SOURCES if all(s in part["replay"] for part in seasons.values())]
    weeks = {s: {} for s in sources}
    for name, part in seasons.items():
        for source in sources:
            weeks[source].update({(name, w): v for w, v in part["_ranking_weeks"][source].items()})
    ranking_part = ranking_summary({s: {"weeks": weeks[s]} for s in sources})
    replay_points = {s: sum(part["replay"][s]["points"] for part in seasons.values()) for s in sources}
    base = np.concatenate([part["replay"][INCUMBENT]["weekly"] for part in seasons.values()]).astype(float)
    intervals = {}
    for source in sources:
        if source != INCUMBENT:
            own = np.concatenate([part["replay"][source]["weekly"] for part in seasons.values()]).astype(float)
            intervals[source] = paired_interval(own - base, scale=len(base))
    return {"ranking": ranking_part, "replay_points": replay_points, "replay_minus_incumbent_95": intervals}


def promotion(seasons: dict, pooled_part: dict) -> dict:
    """The rule fixed before the first run (docs/nexus-roadmap.md, phase 5).

    A candidate replaces the incumbent only if, over the replayed seasons:
    1. its season replays score more points in total;
    2. its top five per position return at least as much, pooled;
    3. its average error is at most MAE_MARGIN worse in every season.
    """
    replay_points = pooled_part["replay_points"]
    top_five = {s: v["return"] for s, v in pooled_part["ranking"].items()}
    checks = {}
    for candidate in [c for c in CANDIDATES if c in replay_points]:
        checks[candidate] = {
            "replay_points": replay_points[candidate] > replay_points[INCUMBENT],
            "top_five": top_five[candidate] >= top_five[INCUMBENT],
            "error": all(part["accuracy"][candidate]["all"]["mae"]
                         <= part["accuracy"][INCUMBENT]["all"]["mae"] + MAE_MARGIN for part in seasons.values()),
        }
    qualified = [c for c in checks if all(checks[c].values())]
    winner = max(qualified, key=lambda c: replay_points[c]) if qualified else None
    return {"switch": winner is not None, "advises": winner or INCUMBENT, "checks": checks,
            "rule": "More replay points in total, a top-five return at least as high (pooled), and average error "
                    f"no more than {MAE_MARGIN} worse in any season, all against {INCUMBENT}."}


# --- running -----------------------------------------------------------------


# --- cache validity (audit V4) ---------------------------------------------------------------------------
# A cached walk-forward frame is reused only if it was built from the same code,
# the same data and the same settings. Bump a version when the forecast
# function itself changes in a way the files below do not show.
FORECAST_VERSIONS = {"learned": 1, "nexus": 1, "ensemble": 1}
CODE_FILES = {
    "learned": ("advisor/learned.py", "advisor/features.py"),
    "nexus": ("models/components.py", "models/players.py", "models/match.py", "models/nexus.py", "models/scoring.py"),
    "ensemble": ("models/ensemble.py", "advisor/learned.py", "advisor/features.py", "models/components.py",
                 "models/players.py", "models/match.py", "models/nexus.py", "models/scoring.py"),
}
_digests: dict[tuple, tuple[object, str]] = {}   # key -> (the object hashed, digest); ids can be reused


def code_hash(base: str) -> str:
    """The source files a kind of forecast depends on (line endings normalised)."""
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for name in CODE_FILES[base]:
        digest.update(name.encode())
        digest.update((root / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def learned_digest(learned_data: dict, season: str) -> str:
    """The learned examples of `season` and every earlier season (Nexus columns `nx_*` excluded)."""
    key = ("learned", id(learned_data), season)
    if key not in _digests or _digests[key][0] is not learned_data:
        digest = hashlib.sha256()
        for name in sorted(s for s in learned_data if s <= season):
            examples = sorted(learned_data[name]["examples"], key=lambda e: (e["gameweek"], e["player_code"]))
            for example in examples:
                digest.update(repr(sorted((k, v) for k, v in example.items() if not k.startswith("nx_"))).encode())
        _digests[key] = (learned_data, digest.hexdigest()[:16])
    return _digests[key][1]


def results_digest(conn, season: str) -> str:
    """Finished gameweeks' stats, fixtures, odds and deadlines for `season` and every earlier season.

    Only finished gameweeks count, so live points during a gameweek and odds for
    coming fixtures do not invalidate walk-forward frames of past gameweeks.
    """
    key = ("results", id(conn), season)
    if key not in _digests or _digests[key][0] is not conn:
        queries = (
            """select s.season, count(*), sum(s.total_points), sum(s.minutes), sum(coalesce(s.expected_goals, 0)),
                      sum(coalesce(s.starts, 0)), sum(coalesce(s.bonus, 0))
               from player_gameweek_stats s join gameweeks g on g.season = s.season and g.id = s.gameweek
               where s.season <= %s and g.finished group by s.season order by s.season""",
            """select f.season, count(*), sum(f.team_h_score), sum(f.team_a_score), max(f.kickoff_time)
               from fixtures f join gameweeks g on g.season = f.season and g.id = f.gameweek
               where f.season <= %s and g.finished group by f.season order by f.season""",
            """select o.season, count(*), sum(o.home_goals), sum(o.away_goals), max(o.collected_at)
               from fixture_odds o join fixtures f on f.season = o.season and f.id = o.fixture_id
               join gameweeks g on g.season = f.season and g.id = f.gameweek
               where o.season <= %s and g.finished group by o.season order by o.season""",
            """select season, count(*), max(deadline_time) from gameweeks where season <= %s and finished
               group by season order by season""",
        )
        digest = hashlib.sha256()
        for query in queries:
            digest.update(repr(conn.execute(query, (season,)).fetchall()).encode())
        _digests[key] = (conn, digest.hexdigest()[:16])
    return _digests[key][1]


def fingerprint(kind: str, season: str, *, conn=None, learned_data: dict | None = None,
                config: dict | None = None) -> str:
    """What a cached frame of this kind and season must have been built from to be reused."""
    base = kind.split("-")[0]
    parts = [kind, str(FORECAST_VERSIONS[base]), code_hash(base)]
    if base in ("learned", "ensemble"):
        parts.append(learned_digest(learned_data, season))
    if base in ("nexus", "ensemble"):
        parts.append(results_digest(conn, season))
    if config is not None:
        parts.append(json.dumps(config, sort_keys=True, default=str))
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def cached(kind: str, season: str, weeks: set[int], build, rebuild: bool = False, log=print, *,
           fingerprint: str) -> dict:
    """{"frame", "config"} for one source and season.

    Rebuilt when missing, short of `weeks`, or built from different code, data
    or settings (its stored fingerprint differs).
    """
    path = Path(MODEL_DIR) / CACHE.format(season=season, kind=kind)
    if path.exists() and not rebuild:
        value = pd.read_pickle(path)
        if value.get("fingerprint") == fingerprint and set(value["frame"]["gameweek"].unique()) >= weeks:
            return value
        if value.get("fingerprint") != fingerprint:
            log(f"{season}: cached {kind} forecasts were built from other code, data or settings; rebuilding")
    started = time.time()
    log(f"{season}: building {kind} forecasts...")
    frame, config = build()
    value = {"frame": frame, "config": config, "fingerprint": fingerprint}
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.to_pickle(value, path)
    log(f"{season}: {kind} built in {time.time() - started:.0f} s")
    return value


def load_tables(conn, learned_data: dict, seasons: list[str], rebuild: bool = False,
                log=print) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Season tables from cached forecasts, rebuilding a source that is missing or has new gameweeks.

    The ensemble is included only once `python -m fpl_nexus.models.ensemble select`
    has chosen its settings on the tuning seasons.
    """
    from fpl_nexus.models import ensemble

    config = ensemble.chosen_config()
    frames = ensemble.with_components(conn, learned_data, rebuild, log) if config else {}
    tables, configs = {}, {}
    for season in seasons:
        weeks = {e["gameweek"] for e in learned_data[season]["examples"]}
        nexus_part = cached("nexus", season, weeks, lambda s=season: (nexus_forecasts(conn, s), None), rebuild, log,
                            fingerprint=fingerprint("nexus", season, conn=conn))
        learned_part = cached("learned", season, weeks, lambda s=season: learned_forecasts(learned_data, s),
                              rebuild, log, fingerprint=fingerprint("learned", season, learned_data=learned_data))
        extra = ()
        if config and season in frames:
            ensemble_part = cached(f"ensemble-{config['name']}", season, weeks,
                                   lambda s=season: (ensemble.walk_forward(learned_data, s, config), config["name"]),
                                   rebuild, log, fingerprint=fingerprint(f"ensemble-{config['name']}", season, conn=conn,
                                                                         learned_data=learned_data, config=config))
            extra = (ensemble_part["frame"],)
        tables[season] = season_table(learned_data[season], nexus_part["frame"], learned_part["frame"], extra)
        configs[season] = learned_part["config"]
    return tables, configs


def average_scores(conn, season: str) -> dict[int, float]:
    return {int(gw): float(score) for gw, score in conn.execute(
        "select id, average_entry_score from gameweeks where season = %s and average_entry_score is not null",
        (season,)).fetchall()}


def replayed_seasons(learned_data: dict) -> list[str]:
    """The backtest seasons: the latest complete season and the current one."""
    return [s for s in sorted(learned_data) if learned_data[s]["examples"]][-2:]


def run(conn, rebuild: bool = False, log=print) -> dict:
    from fpl_nexus.advisor.features import load_dataset

    started = time.time()
    learned_data = load_dataset(conn)
    seasons = replayed_seasons(learned_data)
    tables, configs = load_tables(conn, learned_data, seasons, rebuild, log)
    parts = {}
    for season in seasons:
        log(f"{season}: scoring forecasts and replaying the season...")
        parts[season] = season_report(tables[season], learned_data[season]["rows"], average_scores(conn, season))
        parts[season]["learned_config"] = configs[season]
    pooled_part = pooled(parts)
    for part in parts.values():
        part.pop("_ranking_weeks")
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "incumbent": INCUMBENT,
            "candidates": list(CANDIDATES), "seasons": parts, "pooled": pooled_part,
            "promotion": promotion(parts, pooled_part), "seconds": round(time.time() - started, 1)}


def _print(report: dict) -> None:
    for season, part in report["seasons"].items():
        print(f"\n{season}: {part['gameweeks']} gameweeks (learned config {part['learned_config']})")
        acc, rank, cap = part["accuracy"], part["ranking"], part["captaincy"]
        print(f"  {'source':<9} {'MAE':>6} {'reg MAE':>8} {'top-5':>6} {'rho':>6} {'captain':>8} "
              f"{'replay':>7} {'no-moves':>8} {'moves':>6}")
        for source in [s for s in SOURCES if s in acc]:
            replayed = part["replay"].get(source)
            tail = (f"{replayed['points']:>7} {replayed['no_transfer_points']:>8} {replayed['transfers_made']:>6}"
                    if replayed else "")
            print(f"  {source:<9} {acc[source]['all']['mae']:>6.3f} {acc[source]['regular']['mae']:>8.3f} "
                  f"{rank[source]['return']:>6.2f} {part['rank_correlation'][source]:>6.3f} "
                  f"{cap[source]['mean']:>8.2f} {tail}")
        if "average_manager" in part:
            print(f"  average manager over the same gameweeks: {part['average_manager']}")
        for source in part["replay"]:
            interval = part["replay"][source].get("minus_incumbent_95")
            if interval:
                print(f"  replay {source} - {INCUMBENT}: "
                      f"{part['replay'][source]['points'] - part['replay'][INCUMBENT]['points']:+d} (95% {interval})")
        minutes = part["minutes"]
        if minutes:
            print(f"  60-minute chance, Brier: nexus {minutes['nexus']['brier']}, learned {minutes['learned']['brier']}"
                  f" (base rate {minutes['base_rate_brier']}); calibration error nexus "
                  f"{minutes['nexus']['calibration_error']}, learned {minutes['learned']['calibration_error']}")
    p = report["pooled"]
    print("\nBoth seasons:")
    print("  replay points: " + ", ".join(f"{s} {v}" for s, v in p["replay_points"].items()))
    print("  top-5 return:  " + ", ".join(f"{s} {v['return']:.3f}" for s, v in p["ranking"].items()))
    for source, interval in p["replay_minus_incumbent_95"].items():
        print(f"  replay {source} - {INCUMBENT} 95%: {interval}")
    decision = report["promotion"]
    print(f"\nPromotion rule: {decision['rule']}")
    for candidate, checks in decision["checks"].items():
        print(f"  {candidate}: " + ", ".join(f"{k} {'pass' if v else 'fail'}" for k, v in checks.items()))
    print(f"  => {decision['advises']} advises" + (" (switch)" if decision["switch"] else " (no change)"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rebuild", action="store_true", help="refit every forecast instead of using the cache")
    args = parser.parse_args()
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        report = run(conn, rebuild=args.rebuild)
    path = Path(MODEL_DIR) / REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    _print(report)
    print(f"\nReport saved to {path} ({report['seconds']} s)")


if __name__ == "__main__":
    main()
