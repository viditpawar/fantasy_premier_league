"""Why each forecast is what it is.

- **Champion (`learned-hgb-v3`):** SHAP values (TreeSHAP) for its points model on
  the open gameweek. A player's forecast is the average forecast plus one
  contribution per input. TreeSHAP's sum can differ from the model's own output
  by a few hundredths (missing values and the categorical position split). That
  difference is kept as its own line, so the parts always add up. Global
  importance is the mean absolute contribution over every player.
- **Ensemble (`nexus-ensemble-v1`, shadow):** TreeSHAP for its points model, the
  same way, over the learned inputs plus Nexus's components (`nx_*`). Stored by
  the ensemble's own forecast step (`python -m fpl_nexus.models.ensemble predict
  --save`), which already holds the fitted model.
- **Nexus:** the forecast split into its scoring parts (appearance, goals,
  assists, clean sheet, goals conceded, saves, defensive contributions, bonus,
  cards). These add up to the total by construction.

These explain the models; they are not evidence that a model is right. Accuracy
is in the ledger and the backtest.

    python -m fpl_nexus.evaluate.explain show Haaland   # print one player's explanations
    python -m fpl_nexus.evaluate.explain publish        # store them for the website
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings

import numpy as np

LABELS = {
    "position": "position", "gameweek": "point in the season", "price": "price",
    "prior_fixtures": "matches this season", "minutes_last": "minutes last match", "minutes_3": "minutes, last 3",
    "minutes_5": "minutes, last 5", "minutes_10": "minutes, last 10", "starts_5": "starts, last 5",
    "starts_season": "starts this season", "points_3": "points, last 3", "points_5": "points, last 5",
    "points_10": "points, last 10", "points_season": "points per match this season", "bonus_5": "bonus, last 5",
    "bps_5": "bonus points system, last 5", "ict_5": "ICT index, last 5", "threat_5": "threat, last 5",
    "creativity_5": "creativity, last 5", "saves_5": "saves, last 5", "goal_involvements_5": "goals and assists, last 5",
    "xg_5": "expected goals, last 5", "xa_5": "expected assists, last 5", "xg_10": "expected goals, last 10",
    "xa_10": "expected assists, last 10", "xgi_per90_5": "xG + xA per 90, last 5",
    "prev_points_per_fixture": "points per match last season", "prev_minutes_share": "share of minutes last season",
    "was_home": "home or away", "team_scored_5": "club goals scored, last 5", "team_conceded_5": "club goals conceded, last 5",
    "team_clean_sheets_5": "club clean sheets, last 5", "team_xg_5": "club xG, last 5", "team_xga_5": "club xG against, last 5",
    "opponent_scored_5": "opponent goals scored, last 5", "opponent_conceded_5": "opponent goals conceded, last 5",
    "opponent_clean_sheets_5": "opponent clean sheets, last 5", "opponent_xg_5": "opponent xG, last 5",
    "opponent_xga_5": "opponent xG against, last 5", "team_scored_season": "club goals scored this season",
    "team_conceded_season": "club goals conceded this season", "team_xg_season": "club xG this season",
    "team_xga_season": "club xG against this season", "opponent_scored_season": "opponent goals scored this season",
    "opponent_conceded_season": "opponent goals conceded this season", "opponent_xg_season": "opponent xG this season",
    "opponent_xga_season": "opponent xG against this season", "xg_share_5": "share of club xG, last 5",
    # the ensemble's Nexus inputs
    "nx_points": "Nexus expected points", "nx_p_full": "Nexus chance of 60+ minutes",
    "nx_p_short": "Nexus chance of a short appearance", "nx_appearance": "Nexus appearance points",
    "nx_expected_goals": "Nexus expected goals", "nx_expected_assists": "Nexus expected assists",
    "nx_clean_sheet_chance": "Nexus clean-sheet chance", "nx_conceded": "Nexus goals conceded",
    "nx_saves": "Nexus saves", "nx_defensive_chance": "Nexus defensive-contribution chance",
    "nx_bonus": "Nexus bonus", "nx_cards": "Nexus card points", "nx_team_rate": "club expected goals (match model)",
    "nx_against_rate": "opponent expected goals (match model)",
}
NEXUS_PARTS = ("appearance", "goals", "assists", "clean_sheet", "conceded", "saves", "defensive", "bonus", "cards", "other")
NEXUS_LABELS = {"appearance": "appearance", "goals": "goals", "assists": "assists", "clean_sheet": "clean sheet",
                "conceded": "goals conceded", "saves": "saves", "defensive": "defensive contributions",
                "bonus": "bonus", "cards": "cards", "other": "other"}
TOP = 8
POSITION_NAMES = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}


def tree_contributions(model, X: np.ndarray) -> tuple[float, np.ndarray]:
    """TreeSHAP values for a fitted tree ensemble: (average prediction, one row of contributions per example)."""
    import shap

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        explainer = shap.TreeExplainer(model)
        values = np.asarray(explainer.shap_values(X), dtype=float)
    base = float(np.ravel(explainer.expected_value)[0])
    return base, values


def summarise(features: list[str], row: np.ndarray, values: np.ndarray, base: float, prediction: float,
              scale: float = 1.0, top: int = TOP) -> dict:
    """The largest contributions for one player, the rest pooled, and the residual, adding up to the forecast."""
    order = np.argsort(-np.abs(values))
    shown = order[:top]
    parts = []
    for i in shown:
        name = features[i]
        raw = row[i]
        value = None if np.isnan(raw) else (POSITION_NAMES.get(int(raw), raw) if name == "position" else round(float(raw), 3))
        parts.append({"feature": name, "label": LABELS.get(name, name), "value": value,
                      "points": round(float(values[i]) * scale, 3)})
    rest = float(values[order[top:]].sum()) * scale
    residual = (prediction - (base + float(values.sum()))) * scale
    return {"base": round(base * scale, 3), "prediction": round(prediction * scale, 3), "parts": parts,
            "rest": round(rest, 3), "residual": round(residual, 3)}


def champion(conn, season: str, target: int) -> dict:
    """SHAP explanations of the active learned model for the open gameweek, by player code."""
    from fpl_nexus.advisor import learned
    from fpl_nexus.advisor.gameweeks import LATEST_COMPLETED

    latest = conn.execute(LATEST_COMPLETED, (season,)).fetchone()[0]
    bundle, status = learned.load_active(season, latest)
    if bundle is None:
        return {"status": status, "players": {}, "importance": []}
    rows, fixtures = learned.load_season(conn, season)
    previous_season = conn.execute("select max(season) from gameweeks where season < %s", (season,)).fetchone()[0]
    previous = learned.previous_summaries(learned.load_season(conn, previous_season)[0]) if previous_season else {}
    players = learned.load_players(conn, season)
    examples, keys = learned.upcoming_examples(rows, fixtures, previous, players, target, 1)
    if not examples:
        return {"status": status, "players": {}, "importance": []}
    features = bundle["features"]
    X = learned._matrix(examples, features)
    X[:, bundle.get("empty_features", [])] = 0.0
    predictions = bundle["points"].predict(X)
    base, values = tree_contributions(bundle["points"], X)
    explained = {}
    for (code, _), example, row, contribution, prediction in zip(keys, examples, X, values, predictions):
        explained[code] = summarise(features, row, contribution, base, float(prediction), example["fixture_count"])
    weight = np.abs(values).mean(axis=0)
    importance = [{"feature": features[i], "label": LABELS.get(features[i], features[i]), "mean_abs": round(float(weight[i]), 4)}
                  for i in np.argsort(-weight)]
    return {"status": status, "model": learned.LEARNED_VERSION, "trained_through": bundle["meta"].get("trained_through"),
            "base": round(base, 3), "players": explained, "importance": importance}


def nexus_parts(conn) -> dict:
    """Nexus expected points split into scoring parts for the open gameweek, by player code."""
    from fpl_nexus.models import nexus
    from fpl_nexus.models.components import expected_points

    state = nexus.upcoming(conn)
    if state["target"] is None:
        return {"target": None, "players": {}}
    inputs, frame = state["inputs"], state["players"]
    parts = expected_points(inputs.entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)
    parts["gameweek"] = inputs.entries["gameweek"].to_numpy()
    week = parts[parts["gameweek"] == state["target"]]
    summed = week.groupby(level=0)[[*NEXUS_PARTS, "points"]].sum()
    codes = frame["player_code"].astype(int)
    result = {}
    for index, row in summed.iterrows():
        result[int(codes.loc[index])] = {
            "prediction": round(float(row["points"]), 3),
            "parts": [{"feature": name, "label": NEXUS_LABELS[name], "points": round(float(row[name]), 3)}
                      for name in NEXUS_PARTS if abs(float(row[name])) >= 0.005],
        }
    return {"target": state["target"], "trained_through": state.get("trained_through"), "players": result}


def ensemble(bundle: dict, examples: list[dict], keys: list[tuple[int, int]], target: int) -> dict:
    """SHAP explanations of a fitted ensemble (`models.ensemble.fit`) for the target gameweek's examples."""
    from fpl_nexus.models.ensemble import _matrix

    chosen = [(code, example) for (code, gameweek), example in zip(keys, examples) if gameweek == target]
    if not chosen:
        return {"players": {}, "importance": []}
    columns = bundle["columns"]
    X = _matrix([example for _, example in chosen], columns)
    X[:, bundle["empty"]] = 0.0
    predictions = bundle["model"].predict(X)
    base, values = tree_contributions(bundle["model"], X)
    players = {int(code): summarise(columns, row, contribution, base, float(prediction), example["fixture_count"])
               for (code, example), row, contribution, prediction in zip(chosen, X, values, predictions)}
    weight = np.abs(values).mean(axis=0)
    importance = [{"feature": columns[i], "label": LABELS.get(columns[i], columns[i]), "mean_abs": round(float(weight[i]), 4)}
                  for i in np.argsort(-weight)]
    return {"players": players, "importance": importance}


def store(conn, season: str, target: int, source: str, model: str | None, players: dict,
          importance: list | None = None, trained_through: int | None = None) -> int:
    """Replace one source's explanations (and importance) for a gameweek."""
    conn.execute("delete from player_explanations where season = %s and gameweek = %s and source = %s",
                 (season, target, source))
    for code, item in players.items():
        conn.execute(
            """insert into player_explanations (season, gameweek, player_code, source, model, base, prediction, parts)
               values (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (season, target, code, source, model, item.get("base"), item["prediction"],
             json.dumps({k: item[k] for k in ("parts", "rest", "residual") if k in item})))
    if importance:
        conn.execute(
            """insert into model_importance (season, gameweek, source, model, trained_through, importance)
               values (%s, %s, %s, %s, %s, %s)
               on conflict (season, gameweek, source) do update set model = excluded.model,
                   trained_through = excluded.trained_through, importance = excluded.importance, generated_at = now()""",
            (season, target, source, model, trained_through, json.dumps(importance)))
    return len(players)


def publish(conn, season: str, target: int, champ: dict, parts: dict) -> dict:
    conn.execute("delete from player_explanations where season = %s and gameweek = %s and source in ('learned', 'nexus')",
                 (season, target))
    stored = 0
    for source, players, model in (("learned", champ["players"], champ.get("model")),
                                   ("nexus", parts["players"], "nexus-components-v1")):
        for code, item in players.items():
            conn.execute(
                """insert into player_explanations (season, gameweek, player_code, source, model, base, prediction, parts)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (season, target, code, source, model, item.get("base"), item["prediction"],
                 json.dumps({k: item[k] for k in ("parts", "rest", "residual") if k in item})))
            stored += 1
    if champ.get("importance"):
        conn.execute(
            """insert into model_importance (season, gameweek, source, model, trained_through, importance)
               values (%s, %s, 'learned', %s, %s, %s)
               on conflict (season, gameweek, source) do update set model = excluded.model,
                   trained_through = excluded.trained_through, importance = excluded.importance, generated_at = now()""",
            (season, target, champ.get("model"), champ.get("trained_through"), json.dumps(champ["importance"])))
    conn.commit()
    return {"gameweek": target, "rows": stored}


def main() -> None:
    parser = argparse.ArgumentParser(description="Explain the champion's and Nexus's forecasts.")
    sub = parser.add_subparsers(dest="command", required=True)
    show = sub.add_parser("show", help="print one player's explanations")
    show.add_argument("player", help="web name, e.g. Haaland")
    sub.add_parser("publish", help="store explanations for the open gameweek")
    sub.add_parser("importance", help="print the champion's global importance")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    with get_connection() as conn:
        target = conn.execute("select min(id) from gameweeks where season = %s and deadline_time > now()",
                              (season,)).fetchone()[0]
        champ = champion(conn, season, target)
        if args.command == "importance":
            for rank, item in enumerate(champ["importance"][:20], 1):
                print(f"{rank:>2}. {item['label']:<40} {item['mean_abs']:.3f}")
            return
        parts = nexus_parts(conn)
        if args.command == "publish":
            print(f"  [explain] {publish(conn, season, target, champ, parts)}")
            return
        codes = [code for code, name in conn.execute(
            "select code, web_name from players where season = %s and web_name ilike %s", (season, args.player)).fetchall()]
        for code in codes:
            item = champ["players"].get(code)
            if item:
                print(f"Champion GW{target}: {item['prediction']:.2f} = average {item['base']:.2f}")
                for part in item["parts"]:
                    print(f"  {part['points']:+.2f}  {part['label']} ({part['value']})")
                print(f"  {item['rest']:+.2f}  everything else\n  {item['residual']:+.2f}  TreeSHAP residual")
            nexus = parts["players"].get(code)
            if nexus:
                print(f"Nexus GW{target}: {nexus['prediction']:.2f}")
                for part in nexus["parts"]:
                    print(f"  {part['points']:+.2f}  {part['label']}")


if __name__ == "__main__":
    main()
