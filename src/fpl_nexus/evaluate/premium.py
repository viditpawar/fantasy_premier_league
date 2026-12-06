"""Premium-player forecast errors, split by component (audit R2; brief section 13).

Diagnosis only: nothing here changes a forecast. It reuses the backtest's
walk-forward forecasts (fingerprinted caches; a stale cache is skipped, never
silently used) and compares them with what happened, for players priced at
PREMIUM_VALUE or more at the deadline, single-fixture gameweeks only:

- every source's forecast against actual points: all rows, and rows where the
  player appeared, started or played 60 minutes. The forecasts are
  unconditional, so the conditional rows also show "nailed" players (both
  models' 60-minute chance at least NAILED), where a forecast is close to a
  conditional one;
- availability: forecast chances of appearing and of 60 minutes against the
  actual rates;
- Nexus's points by component (appearance, goals, assists, clean sheet,
  bonus, the rest) against the actual points from each;
- the goals chain: the player's team's goals (match model against actual),
  the player's expected goals (Nexus against actual xG), and finishing
  (actual goals against actual xG).

The tuning seasons (2022-23 to 2024-25) are diagnosed for Nexus alone, since a
fix would have to be designed there, never on the test seasons.

    python -m fpl_nexus.evaluate.premium       # report: data/models/premium-diagnosis.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PREMIUM_VALUE = 100          # £10.0m, FPL price in tenths
NAILED = 0.85
SOURCES = ("learned", "nexus", "ensemble")
POSITION = {"GKP": 1, "DEF": 2, "MID": 3, "FWD": 4}
REPORT = Path("data/models/premium-diagnosis.json")


def actual_stats(conn, season: str) -> pd.DataFrame:
    """Goals, assists, xG, bonus, starts, clean sheets and the team's goals per player-gameweek."""
    rows = conn.execute(
        """select s.player_code, s.gameweek, sum(s.goals_scored), sum(s.assists), sum(s.expected_goals),
                  sum(s.bonus), sum(s.starts), sum(s.clean_sheets),
                  sum(case when s.was_home then f.team_h_score else f.team_a_score end)
           from player_gameweek_stats s
           left join fixtures f on f.season = s.season and f.id = s.fixture_id
           where s.season = %s
           group by s.player_code, s.gameweek""", (season,)).fetchall()
    columns = ["player_code", "gameweek", "goals", "assists", "xg", "bonus", "starts", "clean_sheets", "team_goals"]
    frame = pd.DataFrame(rows, columns=columns)
    for column in columns[2:]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype(float)
    return frame


def premium_rows(table: pd.DataFrame, stats: pd.DataFrame) -> pd.DataFrame:
    rows = table[table["core"] & (table["fixture_count"] == 1) & (table["value"] >= PREMIUM_VALUE)]
    return rows.merge(stats, on=["player_code", "gameweek"], how="left")


def _mean(series) -> float | None:
    series = pd.Series(series, dtype=float).dropna()
    return round(float(series.mean()), 3) if len(series) else None


def by_source(rows: pd.DataFrame, sources) -> dict:
    """Forecast against actual points on all rows and on conditional subsets."""
    appeared, started, full = rows["minutes"] > 0, rows["starts"] > 0, rows["minutes"] >= 60
    nailed = (rows["p60_nexus"] >= NAILED) & (rows["p60_learned"] >= NAILED)
    subsets = {"all": rows.index == rows.index, "appeared": appeared, "started": started, "played_60": full,
               "nailed_and_played_60": nailed & full, "nailed_and_missed": nailed & ~appeared}
    out = {}
    for name, mask in subsets.items():
        part = rows[mask]
        entry = {"rows": len(part), "actual": _mean(part["total_points"])}
        for source in sources:
            entry[source] = {"forecast": _mean(part[source]),
                             "bias": _mean(part[source] - part["total_points"]),
                             "mae": _mean((part[source] - part["total_points"]).abs())}
        out[name] = entry
    return out


def availability(rows: pd.DataFrame) -> dict:
    return {"appear": {"nexus": _mean(rows["nx_p_full"] + rows["nx_p_short"]), "actual": _mean(rows["minutes"] > 0)},
            "played_60": {"nexus": _mean(rows["p60_nexus"]), "learned": _mean(rows["p60_learned"]),
                          "actual": _mean(rows["minutes"] >= 60)},
            "started": {"actual": _mean(rows["starts"] > 0)}}


def components(rows: pd.DataFrame, season: str) -> dict:
    """Nexus's expected points by component against the actual points from each, per row."""
    from fpl_nexus.models.scoring import rules_for

    rules = rules_for(season)
    position = rows["position"].map(POSITION)
    goal_points = position.map(rules.goal).astype(float)
    sheet_points = position.map(rules.clean_sheet).astype(float)
    actual_appearance = np.where(rows["minutes"] >= 60, rules.long_play, np.where(rows["minutes"] > 0, rules.short_play, 0))
    parts = {
        "appearance": (rows["nx_appearance"], actual_appearance),
        "goals": (rows["nx_expected_goals"] * goal_points, rows["goals"] * goal_points),
        "assists": (rows["nx_expected_assists"] * rules.assist, rows["assists"] * rules.assist),
        "clean_sheet": (rows["nx_clean_sheet_chance"] * sheet_points, rows["clean_sheets"] * sheet_points),
        "bonus": (rows["nx_bonus"], rows["bonus"]),
    }
    out = {name: {"forecast": _mean(f), "actual": _mean(a), "gap": _mean(pd.Series(a, index=rows.index) - f)}
           for name, (f, a) in parts.items()}
    rest_forecast = rows["nexus"] - sum(f for f, _ in parts.values())
    rest_actual = rows["total_points"] - sum(pd.Series(a, index=rows.index) for _, a in parts.values())
    out["rest"] = {"forecast": _mean(rest_forecast), "actual": _mean(rest_actual), "gap": _mean(rest_actual - rest_forecast)}
    out["total"] = {"forecast": _mean(rows["nexus"]), "actual": _mean(rows["total_points"]),
                    "gap": _mean(rows["total_points"] - rows["nexus"])}
    return out


def goals_chain(rows: pd.DataFrame) -> dict:
    """Team goals, the player's expected goals and finishing, summed over the premium rows."""
    played = rows[rows["minutes"] > 0]
    return {
        "team_goals": {"match_model": round(float(rows["nx_team_rate"].sum()), 1),
                       "actual": round(float(rows["team_goals"].sum()), 1)},
        "player_xg": {"nexus": round(float(rows["nx_expected_goals"].sum()), 1),
                      "actual": round(float(rows["xg"].sum()), 1)},
        "player_goals": {"actual": round(float(rows["goals"].sum()), 1), "actual_xg": round(float(rows["xg"].sum()), 1)},
        "share_of_team_goals_when_playing": {
            "actual_goals": round(float(played["goals"].sum() / max(played["team_goals"].sum(), 1)), 3),
            "actual_xg": round(float(played["xg"].sum() / max(played["team_goals"].sum(), 1)), 3)},
    }


def diagnose(table: pd.DataFrame, stats: pd.DataFrame, season: str) -> dict:
    rows = premium_rows(table, stats)
    sources = [s for s in SOURCES if s in rows]
    return {"rows": len(rows), "players": int(rows["player_code"].nunique()), "sources": sources,
            "points": by_source(rows, sources), "availability": availability(rows),
            "nexus_components": components(rows, season), "goals_chain": goals_chain(rows)}


def load(conn, log=print) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """The backtest's season tables from fingerprinted caches only; a season with a stale cache is skipped."""
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.evaluate import backtest as bt
    from fpl_nexus.models import ensemble

    def refuse():
        raise LookupError("stale")

    data = load_dataset(conn)
    config = ensemble.chosen_config()
    tables, skipped = {}, []
    for season in bt.replayed_seasons(data):
        weeks = {e["gameweek"] for e in data[season]["examples"]}
        try:
            nexus = bt.cached("nexus", season, weeks, refuse, log=log,
                              fingerprint=bt.fingerprint("nexus", season, conn=conn))
            learned = bt.cached("learned", season, weeks, refuse, log=log,
                                fingerprint=bt.fingerprint("learned", season, learned_data=data))
            extra = ()
            if config:
                extra = (bt.cached(f"ensemble-{config['name']}", season, weeks, refuse, log=log,
                                   fingerprint=bt.fingerprint(f"ensemble-{config['name']}", season, conn=conn,
                                                              learned_data=data, config=config))["frame"],)
        except LookupError:
            skipped.append(season)
            continue
        tables[season] = bt.season_table(data[season], nexus["frame"], learned["frame"], extra)
    return tables, skipped


TUNING = ("2022-23", "2023-24", "2024-25")


def tuning_report(conn, log=print) -> dict:
    """Nexus only, on the tuning seasons, where a fix would have to be designed (their learned frames are not kept).

    2022-23's archive lacks xG for part of the season, so its xG figures are not usable.
    """
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.evaluate import backtest as bt

    def refuse():
        raise LookupError("stale")

    data = load_dataset(conn)
    out = {}
    for season in TUNING:
        if not data.get(season, {}).get("examples"):
            continue
        weeks = {e["gameweek"] for e in data[season]["examples"]}
        try:
            nexus = bt.cached("nexus", season, weeks, refuse, log=log,
                              fingerprint=bt.fingerprint("nexus", season, conn=conn))
        except LookupError:
            out[season] = "skipped: stale cache"
            continue
        table = pd.DataFrame([{k: r[k] for k in bt.ROW_FIELDS} for r in data[season]["rows"]])
        table = table.merge(nexus["frame"], on=["player_code", "gameweek"], how="left")
        for column in ("value", "total_points", "minutes", "fixture_count"):
            table[column] = table[column].astype(int)
        table["core"] = table["nexus"].notna() & (table["fixture_count"] > 0)
        rows = premium_rows(table, actual_stats(conn, season))
        out[season] = {"rows": len(rows), "players": int(rows["player_code"].nunique()),
                       "points": {"actual": _mean(rows["total_points"]), "nexus": _mean(rows["nexus"])},
                       "availability": {"appear": {"nexus": _mean(rows["nx_p_full"] + rows["nx_p_short"]),
                                                   "actual": _mean(rows["minutes"] > 0)},
                                        "played_60": {"nexus": _mean(rows["p60_nexus"]),
                                                      "actual": _mean(rows["minutes"] >= 60)}},
                       "nexus_components": components(rows, season), "goals_chain": goals_chain(rows)}
    return out


def run(conn, log=print) -> dict:
    tables, skipped = load(conn, log)
    report = {"premium_value": PREMIUM_VALUE, "nailed": NAILED, "skipped_stale": skipped, "seasons": {}}
    for season, table in tables.items():
        report["seasons"][season] = diagnose(table, actual_stats(conn, season), season)
    report["tuning_seasons_nexus_only"] = tuning_report(conn, log)
    return report


def main() -> None:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        report = run(conn)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
