"""Backfill historical seasons from the community-maintained vaastav/Fantasy-Premier-League
archive, since FPL's own API only exposes the current season.
"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import psycopg

from fpl_nexus.config import completed_seasons
from fpl_nexus.db.connection import get_connection
from fpl_nexus.ingest.stats import (
    ADDITIVE_STATS,
    COLUMNS,
    SNAPSHOT_COLUMNS,
    UNDERLYING_STATS,
    as_tuple,
    upsert_sql,
)

DATA_BASE_URL = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data"

# The archive's `xP` is FPL's expected points as recorded after the gameweek:
# it includes that week's result (correlation 0.60-0.66 with the week's points,
# 0.23-0.25 with the next week's, checked December 2026). Never use it as a
# pre-deadline forecast; the ledger's `fpl-ep` is the real one.
ARCHIVE_SUMMED = (*ADDITIVE_STATS, *UNDERLYING_STATS, "xP")
HISTORICAL_COLUMNS = (*COLUMNS, "fpl_xp")


# Stats FPL began publishing part-way through a season. Before that, the
# archive stores 0 for every player (2022-23 GW1-15 for expected stats and
# starts), which must not be read as "no chances created".
LATE_STATS = ("expected_goals", "expected_assists", *UNDERLYING_STATS)


def blank_unrecorded(frame: pd.DataFrame) -> pd.DataFrame:
    """Mark a late-introduced stat unknown in gameweeks where it was not recorded.

    A gameweek in which matches were played but a stat totals exactly zero
    across every player did not record it: no real gameweek has zero starts
    or zero expected goals.
    """
    frame = frame.copy()
    played = pd.to_numeric(frame["minutes"], errors="coerce").groupby(frame["GW"]).transform("sum") > 0
    for name in LATE_STATS:
        if name not in frame:
            continue
        values = pd.to_numeric(frame[name], errors="coerce")
        total = values.fillna(0).groupby(frame["GW"]).transform("sum")
        frame[name] = frame[name].astype(object).where(~(played & (total == 0)), None)
    return frame


def aggregate_gameweeks(frame: pd.DataFrame) -> list[SimpleNamespace]:
    """The archive is per fixture; our fact table is per gameweek.

    Upserting each match independently used to overwrite the first half of a
    double. Sum match facts and retain the last snapshot for price/ownership.
    """
    frame = blank_unrecorded(frame)
    records = frame.drop_duplicates(subset=["element", "GW", "fixture"], keep="last")
    if "kickoff_time" in records.columns:
        records = records.sort_values("kickoff_time")
    result = []
    for _, group in records.groupby(["element", "GW"], sort=False):
        row = group.iloc[-1].to_dict()
        for name in ARCHIVE_SUMMED:
            if name not in group or group[name].isna().any():
                row[name] = None
            else:
                row[name] = float(pd.to_numeric(group[name]).sum())
        row["fixture_count"] = len(group)
        if len(group) > 1:
            row.update(fixture=None, opponent_team=None, was_home=None)
        result.append(SimpleNamespace(**row))
    return result


def _fetch_csv(season: str, path: str) -> pd.DataFrame:
    df = pd.read_csv(f"{DATA_BASE_URL}/{season}/{path}")
    return df.replace({np.nan: None})


def ingest_teams_historical(conn: psycopg.Connection, season: str, teams_df: pd.DataFrame) -> None:
    rows = [
        (
            season,
            r.id,
            r.code,
            r.name,
            r.short_name,
            r.strength_overall_home,
            r.strength_overall_away,
            r.strength_attack_home,
            r.strength_attack_away,
            r.strength_defence_home,
            r.strength_defence_away,
        )
        for r in teams_df.itertuples()
    ]
    conn.cursor().executemany(
        """
        INSERT INTO teams (season, id, code, name, short_name, strength_overall_home,
            strength_overall_away, strength_attack_home, strength_attack_away,
            strength_defence_home, strength_defence_away)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            code = EXCLUDED.code,
            name = EXCLUDED.name,
            short_name = EXCLUDED.short_name,
            strength_overall_home = EXCLUDED.strength_overall_home,
            strength_overall_away = EXCLUDED.strength_overall_away,
            strength_attack_home = EXCLUDED.strength_attack_home,
            strength_attack_away = EXCLUDED.strength_attack_away,
            strength_defence_home = EXCLUDED.strength_defence_home,
            strength_defence_away = EXCLUDED.strength_defence_away
        """,
        rows,
    )


def ingest_players_historical(
    conn: psycopg.Connection, season: str, players_df: pd.DataFrame
) -> None:
    rows = [
        (
            season,
            r.id,
            r.code,
            r.first_name,
            r.second_name,
            r.web_name,
            r.team,
            r.element_type,
            r.now_cost,
            r.status,
            r.news,
            r.chance_of_playing_next_round,
        )
        for r in players_df.itertuples()
    ]
    conn.cursor().executemany(
        """
        INSERT INTO players (season, id, code, first_name, second_name, web_name,
            team_id, element_type, now_cost, status, news, chance_of_playing_next_round)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            code = EXCLUDED.code,
            first_name = EXCLUDED.first_name,
            second_name = EXCLUDED.second_name,
            web_name = EXCLUDED.web_name,
            team_id = EXCLUDED.team_id,
            element_type = EXCLUDED.element_type,
            now_cost = EXCLUDED.now_cost,
            status = EXCLUDED.status,
            news = EXCLUDED.news,
            chance_of_playing_next_round = EXCLUDED.chance_of_playing_next_round
        """,
        rows,
    )


def ingest_fixtures_historical(
    conn: psycopg.Connection, season: str, fixtures_df: pd.DataFrame
) -> None:
    rows = [
        (
            season,
            r.id,
            int(r.event) if r.event is not None else None,
            r.team_h,
            r.team_a,
            r.team_h_score,
            r.team_a_score,
            r.kickoff_time,
            bool(r.finished),
            r.team_h_difficulty,
            r.team_a_difficulty,
        )
        for r in fixtures_df.itertuples()
    ]
    conn.cursor().executemany(
        """
        INSERT INTO fixtures (season, id, gameweek, team_h, team_a, team_h_score,
            team_a_score, kickoff_time, finished, team_h_difficulty, team_a_difficulty)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            gameweek = EXCLUDED.gameweek,
            team_h = EXCLUDED.team_h,
            team_a = EXCLUDED.team_a,
            team_h_score = EXCLUDED.team_h_score,
            team_a_score = EXCLUDED.team_a_score,
            kickoff_time = EXCLUDED.kickoff_time,
            finished = EXCLUDED.finished,
            team_h_difficulty = EXCLUDED.team_h_difficulty,
            team_a_difficulty = EXCLUDED.team_a_difficulty
        """,
        rows,
    )


def ingest_gameweeks_historical(
    conn: psycopg.Connection, season: str, fixtures_df: pd.DataFrame
) -> None:
    gameweek_numbers = sorted({int(e) for e in fixtures_df["event"] if e is not None})
    rows = [(season, gw, f"Gameweek {gw}", True, False, False) for gw in gameweek_numbers]
    conn.cursor().executemany(
        """
        INSERT INTO gameweeks (season, id, name, finished, is_current, is_next)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO NOTHING
        """,
        rows,
    )


def ingest_player_gameweek_stats_historical(
    conn: psycopg.Connection,
    season: str,
    merged_gw_df: pd.DataFrame,
    players_df: pd.DataFrame,
) -> None:
    player_code_by_id = dict(zip(players_df["id"], players_df["code"]))
    player_team_by_id = dict(zip(players_df["id"], players_df["team"]))

    rows = []
    skipped = 0
    for r in aggregate_gameweeks(merged_gw_df):
        player_code = player_code_by_id.get(r.element)
        if player_code is None:
            skipped += 1
            continue
        row = {
            "season": season,
            "player_code": player_code,
            "player_id": r.element,
            "gameweek": int(r.GW),
            "fixture_id": r.fixture,
            "team_id": player_team_by_id.get(r.element),
            "opponent_team_id": r.opponent_team,
            "was_home": r.was_home,
            **{name: getattr(r, name) for name in ADDITIVE_STATS},
            **{name: getattr(r, name) for name in SNAPSHOT_COLUMNS},
            "fixture_count": r.fixture_count,
            **{name: getattr(r, name) for name in UNDERLYING_STATS},
            "fpl_xp": r.xP,
        }
        rows.append(as_tuple(row, HISTORICAL_COLUMNS))

    if skipped:
        print(f"  [{season}] skipped {skipped} gameweek rows with no matching player code")

    conn.cursor().executemany(upsert_sql(HISTORICAL_COLUMNS), rows)


def backfill_season(conn: psycopg.Connection, season: str) -> None:
    print(f"Backfilling {season}...")
    teams_df = _fetch_csv(season, "teams.csv")
    players_df = _fetch_csv(season, "players_raw.csv")
    fixtures_df = _fetch_csv(season, "fixtures.csv")
    merged_gw_df = _fetch_csv(season, "gws/merged_gw.csv")

    ingest_teams_historical(conn, season, teams_df)
    ingest_players_historical(conn, season, players_df)
    ingest_gameweeks_historical(conn, season, fixtures_df)
    ingest_fixtures_historical(conn, season, fixtures_df)
    ingest_player_gameweek_stats_historical(conn, season, merged_gw_df, players_df)
    conn.commit()


def run_historical_backfill(n_seasons: int = 5) -> None:
    with get_connection() as conn:
        for season in completed_seasons(n_seasons):
            backfill_season(conn, season)


if __name__ == "__main__":
    run_historical_backfill()
    print("Historical backfill complete.")
