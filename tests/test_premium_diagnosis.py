"""Premium-player diagnosis (audit R2): the split adds up and the subsets are the right rows."""

import pandas as pd

from fpl_nexus.evaluate import premium


def frame():
    base = {"core": True, "fixture_count": 1, "position": "MID", "p60_learned": 0.9, "p60_nexus": 0.9,
            "nx_p_full": 0.9, "nx_p_short": 0.05, "nx_appearance": 1.85, "nx_expected_goals": 0.5,
            "nx_expected_assists": 0.3, "nx_clean_sheet_chance": 0.3, "nx_bonus": 1.0, "nx_team_rate": 2.0,
            "learned": 6.0, "ensemble": 6.5}
    rows = [
        {**base, "player_code": 1, "gameweek": 1, "value": 120, "minutes": 90, "total_points": 13, "nexus": 7.0},
        {**base, "player_code": 1, "gameweek": 2, "value": 120, "minutes": 0, "total_points": 0, "nexus": 7.0},
        {**base, "player_code": 2, "gameweek": 1, "value": 80, "minutes": 90, "total_points": 2, "nexus": 4.0},
    ]
    stats = pd.DataFrame([
        {"player_code": 1, "gameweek": 1, "goals": 1, "assists": 1, "xg": 0.7, "bonus": 3, "starts": 1, "clean_sheets": 0,
         "team_goals": 3},
        {"player_code": 1, "gameweek": 2, "goals": 0, "assists": 0, "xg": 0, "bonus": 0, "starts": 0, "clean_sheets": 0,
         "team_goals": 1},
        {"player_code": 2, "gameweek": 1, "goals": 0, "assists": 0, "xg": 0, "bonus": 0, "starts": 1, "clean_sheets": 0,
         "team_goals": 0},
    ])
    return pd.DataFrame(rows), stats


def test_only_premium_rows_and_the_conditional_subsets():
    table, stats = frame()
    report = premium.diagnose(table, stats, "2025-26")
    assert report["rows"] == 2 and report["players"] == 1                    # the £8.0m player is out
    points = report["points"]
    assert points["all"]["rows"] == 2 and points["played_60"]["rows"] == 1 and points["nailed_and_missed"]["rows"] == 1
    assert points["played_60"]["learned"]["bias"] == -7.0                     # 6 against 13


def test_the_component_split_adds_up_to_the_total():
    table, stats = frame()
    parts = premium.diagnose(table, stats, "2025-26")["nexus_components"]
    names = ("appearance", "goals", "assists", "clean_sheet", "bonus", "rest")
    assert abs(sum(parts[n]["forecast"] for n in names) - parts["total"]["forecast"]) < 0.01
    assert abs(sum(parts[n]["actual"] for n in names) - parts["total"]["actual"]) < 0.01
    assert parts["bonus"]["gap"] == 0.5                                       # (3 + 0) / 2 - 1.0
