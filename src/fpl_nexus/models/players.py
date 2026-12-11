"""Player component models (FPL Nexus phase 2): expected points by part.

For every player and fixture, expected points are assembled from separate
parts, each scored by the season's FPL rules (`scoring.py`):

- minutes: chances of not playing, 1-59 and 60+ minutes (a gradient-boosted
  classifier on recent minutes, starts and price);
- goals and assists: the player's share of his club's goals, times the match
  model's expected goals for his club, times his expected minutes;
- clean sheets and goals conceded: from the match model's expected goals
  against, over his expected minutes;
- saves (goalkeepers), defensive contributions (from 2025-26), bonus and
  cards: per-90 rates, shrunk towards the position average.

Shares and rates use only matches known before the deadline, weighted by
recency, and are shrunk towards the position average so a few matches cannot
dominate. This module holds the data and history features; `components.py`
holds the estimators and `evaluate` in `nexus.py` the comparisons.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import exp, log

import numpy as np
import pandas as pd

from fpl_nexus.db import cache as query_cache
from fpl_nexus.models.match import RESULT_DELAY_DAYS, Matches

LN2 = log(2)

ROWS_QUERY = """
select s.season, s.player_code, s.gameweek, s.fixture_id, s.was_home,
    coalesce(s.fixture_count, 1) as fixture_count, s.minutes, s.starts, s.goals_scored,
    s.assists, s.clean_sheets, s.goals_conceded, s.saves, s.bonus, s.bps, s.yellow_cards,
    s.red_cards, s.own_goals, s.penalties_saved, s.penalties_missed,
    s.defensive_contribution, s.expected_goals, s.expected_assists, s.total_points, s.value,
    p.element_type as position, p.team_id as season_team, p.web_name
from player_gameweek_stats s
join players p on p.season = s.season and p.code = s.player_code
where p.element_type between 1 and 4 and s.season = %s
"""


def load_rows(conn, matches: Matches) -> pd.DataFrame:
    """One row per player and gameweek, with his club, kickoff and team context.

    A single-fixture row takes its club from the fixture; a double (stats are
    gameweek totals) uses his season club, its last kickoff that week, and
    both fixtures' team totals.
    """
    # One query per season: a finished season's copy stays valid (db.cache).
    seasons = [season for (season,) in conn.execute(
        "select distinct season from player_gameweek_stats order by season").fetchall()]
    rows = [row for season in seasons for row in query_cache.fetch(conn, ROWS_QUERY, (season,))[1]]
    frame = pd.DataFrame(rows, columns=[
        "season", "player_code", "gameweek", "fixture_id", "was_home", "fixture_count", "minutes",
        "starts", "goals", "assists", "clean_sheets", "goals_conceded", "saves", "bonus", "bps",
        "yellow", "red", "own_goals", "penalties_saved", "penalties_missed", "defensive",
        "xg", "xa", "points", "value", "position", "season_team", "name",
    ])
    frame = frame[frame["fixture_count"] > 0].copy()
    teams = {
        (season, team_id): code
        for season, team_id, code in conn.execute("select season, id, code from teams")
    }
    numeric = ["minutes", "starts", "goals", "assists", "clean_sheets", "goals_conceded", "saves",
               "bonus", "bps", "yellow", "red", "own_goals", "penalties_saved", "penalties_missed",
               "defensive", "xg", "xa", "points", "value"]
    for column in numeric:
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype(float)

    # Fixture lookup from the match model's arrays (club codes, kickoff, totals).
    fixture_info = {}
    for i in range(len(matches)):
        fixture_info[(matches.season[i], int(matches.fixture[i]))] = i
    by_club_week: dict[tuple, list[int]] = {}
    for i in range(len(matches)):
        key_home = (matches.season[i], int(matches.gameweek[i]), matches.codes[matches.home[i]])
        key_away = (matches.season[i], int(matches.gameweek[i]), matches.codes[matches.away[i]])
        by_club_week.setdefault(key_home, []).append(i)
        by_club_week.setdefault(key_away, []).append(i)

    club, kickoff = [], []
    team_goals, team_xg, against_goals, against_xg = [], [], [], []
    fixtures = []
    for season, fixture, was_home, gameweek, season_team in zip(
        frame["season"], frame["fixture_id"], frame["was_home"], frame["gameweek"], frame["season_team"]
    ):
        if fixture is not None and not pd.isna(fixture) and (season, int(fixture)) in fixture_info:
            i = fixture_info[(season, int(fixture))]
            home = bool(was_home)
            own = matches.home[i] if home else matches.away[i]
            indices, sides = [i], [home]
            club.append(matches.codes[own])
        else:
            code = teams.get((season, season_team))
            indices = by_club_week.get((season, int(gameweek), code), [])
            sides = [matches.codes[matches.home[i]] == code for i in indices]
            club.append(code)
        fixtures.append(tuple(int(matches.fixture[i]) for i in indices))
        kickoff.append(max((matches.kickoff[i] for i in indices), default=np.nan))
        tg = [matches.home_goals[i] if s else matches.away_goals[i] for i, s in zip(indices, sides)]
        tx = [matches.home_xg[i] if s else matches.away_xg[i] for i, s in zip(indices, sides)]
        ag = [matches.away_goals[i] if s else matches.home_goals[i] for i, s in zip(indices, sides)]
        ax = [matches.away_xg[i] if s else matches.home_xg[i] for i, s in zip(indices, sides)]
        team_goals.append(sum(tg) if tg else np.nan)
        team_xg.append(sum(tx) if tx else np.nan)
        against_goals.append(sum(ag) if ag else np.nan)
        against_xg.append(sum(ax) if ax else np.nan)
    frame["club"] = club
    frame["fixtures"] = fixtures
    frame["kickoff"] = kickoff
    frame["team_goals"] = team_goals
    frame["team_xg"] = team_xg
    frame["against_goals"] = against_goals
    frame["against_xg"] = against_xg
    frame = frame[~frame["kickoff"].isna()]
    # Starts were not recorded before 2022-23: 60+ minutes stands in.
    frame["started"] = np.where(frame["starts"].isna(), (frame["minutes"] >= 60).astype(float),
                                (frame["starts"] > 0).astype(float))
    frame["deadline"] = [
        matches.deadlines.get((s, int(g)), np.nan) for s, g in zip(frame["season"], frame["gameweek"])
    ]
    return frame.sort_values(["player_code", "kickoff"]).reset_index(drop=True)


# --- history features --------------------------------------------------------


@dataclass(frozen=True)
class HistorySettings:
    half_life: float = 180.0        # days, for shares and per-90 rates
    xg_weight: float = 0.75         # blend of expected and actual goals/assists


MINUTES_FEATURES = [
    "m_last1", "m_last3", "m_last5", "m_last10", "start_last1", "start_last3", "start_last5",
    "start_last10", "full_last5", "sub_last5", "dnp_last5", "days_since_app", "entries",
    "share_30", "share_180", "price", "position", "season_week",
]


# Actual event counts (decayed like the rest), for the bonus-points model:
# a player's own BPS rate is what his BPS total leaves after these events.
EVENT_COLUMNS = {
    "goals_count": "goals", "assists_count": "assists", "cs_count": "clean_sheets",
    "conceded_count": "goals_conceded", "red_sum": "red", "own_goals_sum": "own_goals",
    "pen_missed_sum": "penalties_missed", "pen_saved_sum": "penalties_saved",
}
EVENT_COUNTS = (*EVENT_COLUMNS, "short_count", "team_goals_on")


def _blend(actual: float, expected: float, weight: float) -> float:
    return actual if np.isnan(expected) else weight * expected + (1 - weight) * actual


def history_features(rows: pd.DataFrame, queries: pd.DataFrame, settings: HistorySettings) -> pd.DataFrame:
    """Features for each query (player_code, time) from that player's earlier rows.

    `queries` has player_code, time (days; the deadline) and a query_id. A row
    counts only once its result is known: kickoff plus three hours before the
    query time. Decayed sums are kept per player and aged to the query time.
    """
    weight = settings.xg_weight
    tau = settings.half_life
    out: dict[int, dict] = {}
    row_groups = {code: group for code, group in rows.groupby("player_code", sort=False)}
    for code, group in queries.sort_values("time").groupby("player_code", sort=False):
        history = row_groups.get(code)
        records = [] if history is None else list(history.itertuples(index=False))
        pointer = 0
        state = {name: 0.0 for name in (
            "exposure", "goals", "assists", "min90", "saves", "yellow", "bonus", "bps",
            "def_min90", "defensive", "full", "full_minutes", "share30_num", "share30_den",
            "share180_num", "share180_den", "against", "count", *EVENT_COUNTS,
        )}
        last_time = None
        recent: deque = deque(maxlen=10)
        last_app = None
        price = np.nan
        for query in group.itertuples(index=False):
            while pointer < len(records) and records[pointer].kickoff + RESULT_DELAY_DAYS < query.time:
                r = records[pointer]
                pointer += 1
                if last_time is not None:
                    age = r.kickoff - last_time
                    decay, d30, d180 = exp(-LN2 * age / tau), exp(-LN2 * age / 30), exp(-LN2 * age / 180)
                    for name in ("exposure", "goals", "assists", "min90", "saves", "yellow", "bonus",
                                 "bps", "def_min90", "defensive", "full", "full_minutes", "against", "count",
                                 *EVENT_COUNTS):
                        state[name] *= decay
                    state["share30_num"] *= d30
                    state["share30_den"] *= d30
                    state["share180_num"] *= d180
                    state["share180_den"] *= d180
                last_time = r.kickoff
                fixtures = max(r.fixture_count, 1)
                minutes = 0.0 if np.isnan(r.minutes) else r.minutes
                min90 = minutes / 90
                team = _blend(r.team_goals, r.team_xg, weight)
                if not np.isnan(team):
                    state["exposure"] += team * min90 / fixtures
                state["goals"] += _blend(r.goals, r.xg, weight)
                state["assists"] += _blend(r.assists, r.xa, weight)
                state["min90"] += min90
                state["saves"] += r.saves
                state["yellow"] += r.yellow
                state["bonus"] += r.bonus
                state["bps"] += r.bps
                against = _blend(r.against_goals, r.against_xg, weight)
                if not np.isnan(against):
                    state["against"] += against / fixtures
                state["count"] += 1
                if not np.isnan(r.defensive):
                    state["def_min90"] += min90
                    state["defensive"] += r.defensive
                if minutes / fixtures >= 60:
                    state["full"] += fixtures
                    state["full_minutes"] += minutes
                elif minutes > 0:
                    state["short_count"] += fixtures
                for name, column in EVENT_COLUMNS.items():
                    value = getattr(r, column)
                    if not np.isnan(value):
                        state[name] += value
                # His club's goals while he played, if spread evenly over the match.
                if not np.isnan(r.team_goals):
                    state["team_goals_on"] += r.team_goals * min90 / fixtures
                state["share30_num"] += min90
                state["share30_den"] += fixtures
                state["share180_num"] += min90
                state["share180_den"] += fixtures
                recent.append((minutes / fixtures, r.started, fixtures))
                if minutes > 0:
                    last_app = r.kickoff
                if not np.isnan(r.value):
                    price = r.value / 10
            age = 0.0 if last_time is None else query.time - last_time
            decay, d30, d180 = exp(-LN2 * age / tau), exp(-LN2 * age / 30), exp(-LN2 * age / 180)
            s = {name: value * decay for name, value in state.items()}
            entries = list(recent)

            def mean_minutes(k, entries=entries):
                window = entries[-k:]
                return sum(m for m, _, _ in window) / (90 * len(window)) if window else np.nan

            def start_rate(k, entries=entries):
                window = entries[-k:]
                return sum(st for _, st, _ in window) / len(window) if window else np.nan

            last5 = entries[-5:]
            out[query.query_id] = {
                "exposure": s["exposure"], "goals_sum": s["goals"], "assists_sum": s["assists"],
                "min90": s["min90"], "saves_sum": s["saves"], "yellow_sum": s["yellow"],
                "bonus_sum": s["bonus"], "bps_sum": s["bps"], "def_min90": s["def_min90"],
                "defensive_sum": s["defensive"], "full_count": s["full"],
                "full_minutes": s["full_minutes"], "against_sum": s["against"], "count": s["count"],
                **{name: s[name] for name in EVENT_COUNTS},
                "m_last1": mean_minutes(1), "m_last3": mean_minutes(3), "m_last5": mean_minutes(5),
                "m_last10": mean_minutes(10), "start_last1": start_rate(1), "start_last3": start_rate(3),
                "start_last5": start_rate(5), "start_last10": start_rate(10),
                "full_last5": sum(m >= 60 for m, _, _ in last5) / len(last5) if last5 else np.nan,
                "sub_last5": sum(0 < m < 60 for m, _, _ in last5) / len(last5) if last5 else np.nan,
                "dnp_last5": sum(m == 0 for m, _, _ in last5) / len(last5) if last5 else np.nan,
                "days_since_app": min(query.time - last_app, 400.0) if last_app is not None else 400.0,
                "entries": min(pointer, 38),
                "share_30": (state["share30_num"] * d30) / (state["share30_den"] * d30)
                if state["share30_den"] > 0 else np.nan,
                "share_180": (state["share180_num"] * d180) / (state["share180_den"] * d180)
                if state["share180_den"] > 0 else np.nan,
                "price": price,
            }
    return pd.DataFrame.from_dict(out, orient="index")


def queries_for_rows(rows: pd.DataFrame, seasons) -> pd.DataFrame:
    """One query per player row of the given seasons, at that gameweek's deadline."""
    chosen = rows[rows["season"].isin(seasons) & ~rows["deadline"].isna()]
    return pd.DataFrame({
        "query_id": chosen.index,
        "player_code": chosen["player_code"].values,
        "time": chosen["deadline"].values,
    })

