"""FPL Nexus phase 2: scoring rules, component estimators, history features."""

import numpy as np
import pandas as pd
import pytest
from scipy.stats import poisson

from fpl_nexus.models import components, nexus, players
from fpl_nexus.models.scoring import (
    DEF,
    FWD,
    GKP,
    MID,
    RULES_2025,
    RULES_BEFORE_2025,
    match_points,
    rules_for,
)

# --- scoring -----------------------------------------------------------------


def test_rules_change_in_2025_26():
    assert rules_for("2025-26") is RULES_2025
    assert rules_for("2024-25") is RULES_BEFORE_2025
    goal = {"minutes": 90, "goals_scored": 1}
    assert match_points(goal, GKP, RULES_2025) == 2 + 10
    assert match_points(goal, GKP, RULES_BEFORE_2025) == 2 + 6


def test_defensive_contribution_thresholds_by_position():
    stats = {"minutes": 90, "defensive_contribution": 10}
    assert match_points(stats, DEF, RULES_2025) == 2 + 2
    assert match_points(stats, MID, RULES_2025) == 2          # midfielders need 12
    assert match_points({**stats, "defensive_contribution": 12}, FWD, RULES_2025) == 2 + 2
    assert match_points(stats, DEF, RULES_BEFORE_2025) == 2   # not scored before 2025-26
    assert match_points({**stats, "defensive_contribution": None}, DEF, RULES_2025) == 2


def test_full_defender_line_and_bench_booking():
    stats = {"minutes": 90, "goals_scored": 1, "assists": 1, "clean_sheets": 0, "goals_conceded": 3,
             "yellow_cards": 1, "bonus": 2}
    assert match_points(stats, DEF, RULES_2025) == 2 + 6 + 3 - 1 - 1 + 2
    # A booking on the bench costs a point without an appearance.
    assert match_points({"minutes": 0, "yellow_cards": 1}, MID, RULES_2025) == -1
    assert match_points({"minutes": 59, "saves": 5}, GKP, RULES_2025) == 1 + 1


# --- component maths -----------------------------------------------------------


def test_expected_floor_matches_the_distribution():
    for mean in (0.3, 1.4, 2.7):
        values = np.arange(60)
        direct = (poisson.pmf(values, mean) * (values // 2)).sum()
        assert components.expected_floor(np.array([mean]), 2)[0] == pytest.approx(direct, rel=1e-9)
    assert components.expected_floor(np.array([0.0]), 3)[0] == 0


def test_defensive_hit_is_a_tail_probability():
    low, high = components.defensive_hit(np.array([5.0, 11.0]), np.array([10, 10]), np.array([6.0, 6.0]))
    assert 0 < low < high < 1
    assert components.defensive_hit(np.array([8.0]), np.array([0]), np.array([6.0]))[0] == 0


def test_minutes_classes():
    assert components.minutes_class(pd.Series([0, 1, 59, 60, 90])).tolist() == [0, 1, 1, 2, 2]


PRIOR = {
    "short_minutes": 20.0,
    "dispersion": {DEF: 6.0, MID: 6.0, FWD: 6.0},
    "per90": {name: {} for name in ("red", "own_goals", "penalties_saved", "penalties_missed")},
    "goal_scale": 1.0,
    "assist_scale": 1.0,
}


def _rates(n, **values):
    base = {"goal_w": 0.0, "assist_w": 0.0, "saves90": 0.0, "yellow90": 0.0, "bonus90": 0.0,
            "bps90": 0.0, "defensive90": 0.0, "defensive_shape": 100.0, "full_minutes": 90.0,
            "against_avg": 1.4}
    return pd.DataFrame({k: [values.get(k, v)] * n for k, v in base.items()})


def test_a_sure_starter_against_a_blunt_attack_keeps_a_clean_sheet():
    fixtures = pd.DataFrame({"position": [GKP, FWD], "team_rate": [2.0, 2.0], "against_rate": [0.0, 0.0]})
    minutes = np.array([[0, 0, 1.0], [0, 0, 1.0]])
    parts = components.expected_points(fixtures, _rates(2), minutes, PRIOR, RULES_2025)
    assert parts["clean_sheet_chance"].tolist() == pytest.approx([1.0, 1.0])
    assert parts["points"].tolist() == pytest.approx([2 + 4, 2])   # forwards get nothing for it


def test_goals_scale_with_share_team_rate_and_minutes():
    fixtures = pd.DataFrame({"position": [FWD] * 3, "team_rate": [2.0, 1.0, 2.0], "against_rate": [1.0] * 3})
    minutes = np.array([[0, 0, 1.0], [0, 0, 1.0], [1.0, 0, 0]])
    parts = components.expected_points(fixtures, _rates(3, goal_w=0.4), minutes, PRIOR, RULES_2025)
    assert parts["expected_goals"].tolist() == pytest.approx([0.8, 0.4, 0.0])
    assert parts["points"].iloc[2] == 0   # a certain absence scores nothing


def test_shrinkage_moves_from_the_prior_to_the_record():
    prior = {
        "goal_share": {FWD: (np.log(0.2), 0.0)}, "assist_share": {FWD: (np.log(0.1), 0.0)},
        "per90": {name: {FWD: 0.1} for name in ("saves", "yellow", "bonus", "bps")},
        "defensive_per90": {FWD: 3.0}, "full_minutes": 88.0, "goals_per_match": 1.4,
        "goal_scale": {FWD: 1.0}, "assist_scale": {FWD: 1.0},
    }
    frame = pd.DataFrame({
        "position": [FWD, FWD], "price": [7.0, 7.0],
        "goals_sum": [0.0, 500.0], "exposure": [0.0, 1000.0], "assists_sum": [0.0, 0.0],
        "saves_sum": [0.0, 0.0], "yellow_sum": [0.0, 0.0], "bonus_sum": [0.0, 0.0], "bps_sum": [0.0, 0.0],
        "min90": [0.0, 100.0], "defensive_sum": [0.0, 0.0], "def_min90": [0.0, 0.0],
        "full_minutes": [0.0, 0.0], "full_count": [0.0, 0.0], "against_sum": [0.0, 0.0], "count": [0.0, 0.0],
    })
    rates = components.shrunk_rates(frame, prior, components.Settings())
    assert rates["goal_share"].iloc[0] == pytest.approx(0.2)            # no record: the prior
    assert rates["goal_share"].iloc[1] == pytest.approx(0.5, abs=0.01)  # long record: his own share


def test_bonus_without_a_record_follows_price():
    prior = {
        "goal_share": {FWD: (np.log(0.2), 0.0)}, "assist_share": {FWD: (np.log(0.1), 0.0)},
        "per90": {name: {FWD: 0.1} for name in ("saves", "yellow", "bonus", "bps")},
        # Bonus per 90 = 0.01 x price^2 for forwards.
        "bonus_price": {FWD: (np.log(0.01), 2.0)},
        "defensive_per90": {FWD: 3.0}, "full_minutes": 88.0, "goals_per_match": 1.4,
        "goal_scale": {FWD: 1.0}, "assist_scale": {FWD: 1.0},
    }
    zeros = [0.0, 0.0]
    frame = pd.DataFrame({
        "position": [FWD, FWD], "price": [5.0, 15.0], "goals_sum": zeros, "exposure": zeros,
        "assists_sum": zeros, "saves_sum": zeros, "yellow_sum": zeros, "bonus_sum": zeros, "bps_sum": zeros,
        "min90": zeros, "defensive_sum": zeros, "def_min90": zeros, "full_minutes": zeros, "full_count": zeros,
        "against_sum": zeros, "count": zeros,
    })
    priced = components.shrunk_rates(frame, prior, components.Settings())
    assert priced["bonus90"].tolist() == pytest.approx([0.25, 2.25])
    flat = components.shrunk_rates(frame, prior, components.Settings(bonus_prior="flat"))
    assert flat["bonus90"].tolist() == pytest.approx([0.1, 0.1])


# --- history features ----------------------------------------------------------


def _history_rows():
    base = {"fixture_count": 1, "team_goals": 2.0, "team_xg": np.nan, "goals": 1.0, "xg": np.nan,
            "assists": 0.0, "xa": np.nan, "saves": 0.0, "yellow": 0.0, "bonus": 0.0, "bps": 10.0,
            "against_goals": 1.0, "against_xg": np.nan, "defensive": np.nan, "started": 1.0, "value": 70.0,
            "clean_sheets": 0.0, "goals_conceded": 1.0, "red": 0.0, "own_goals": 0.0, "penalties_missed": 0.0,
            "penalties_saved": 0.0}
    return pd.DataFrame([
        {**base, "player_code": 7, "kickoff": 0.0, "minutes": 90.0},
        {**base, "player_code": 7, "kickoff": 10.0, "minutes": 30.0, "goals": 0.0},
    ])


def test_history_uses_only_results_known_at_the_query():
    queries = pd.DataFrame({"query_id": [1, 2, 3], "player_code": [7, 7, 7], "time": [5.0, 10.05, 10.2]})
    out = players.history_features(_history_rows(), queries, players.HistorySettings(half_life=1e9))
    # Before the second match's result is known (kickoff + 3 hours), only the first counts.
    assert out.loc[1, "count"] == pytest.approx(1)
    assert out.loc[2, "count"] == pytest.approx(1)
    assert out.loc[3, "count"] == pytest.approx(2)
    assert out.loc[1, "goals_sum"] == pytest.approx(1)
    assert out.loc[3, "m_last1"] == pytest.approx(30 / 90)
    assert out.loc[3, "full_last5"] == pytest.approx(0.5)
    assert out.loc[1, "price"] == pytest.approx(7.0)
    # Actual event counts for the bonus model: one goal, one 60+ and one short appearance.
    assert out.loc[3, "goals_count"] == pytest.approx(1)
    assert out.loc[3, "conceded_count"] == pytest.approx(2)
    assert out.loc[3, "short_count"] == pytest.approx(1)
    assert out.loc[3, "full_count"] == pytest.approx(1)


def test_history_decays_with_age():
    queries = pd.DataFrame({"query_id": [1], "player_code": [7], "time": [5.0]})
    out = players.history_features(_history_rows(), queries, players.HistorySettings(half_life=5.0))
    assert out.loc[1, "goals_sum"] == pytest.approx(0.5)   # one half-life old


# --- assembly ------------------------------------------------------------------


def test_a_double_gameweek_gets_one_entry_per_fixture():
    rows = pd.DataFrame({"season": ["2025-26", "2025-26"], "club": [3, 5], "fixtures": [(11, 12), (11,)]})
    rates = pd.DataFrame({
        "season": ["2025-26", "2025-26"], "fixture": [11, 12], "home_code": [3, 9], "away_code": [5, 3],
        "home_rate": [1.8, 1.1], "away_rate": [0.9, 1.6],
    })
    entries = nexus.fixture_entries(rows, rates)
    assert sorted(entries.loc[0, "fixture"]) == [11, 12]
    first = entries.loc[0].set_index("fixture")
    assert first.loc[11, "team_rate"] == 1.8 and first.loc[11, "against_rate"] == 0.9
    assert first.loc[12, "team_rate"] == 1.6 and first.loc[12, "against_rate"] == 1.1
    away = entries.loc[[1]]
    assert away["team_rate"].iloc[0] == 0.9 and away["against_rate"].iloc[0] == 1.8


def test_walk_forward_minutes_are_matched_by_row_not_position():
    # Walk-forward chances come back grouped by gameweek; the target is in
    # player order. Matching by position put one player's chances on another.
    target = pd.Index([10, 11, 12])
    by_gameweek = pd.DataFrame([[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], index=[12, 10, 11])
    result = nexus.aligned(by_gameweek, target)
    assert result.loc[10].tolist() == [1.0, 0.0, 0.0]
    assert result.loc[12].tolist() == [0.0, 0.0, 1.0]
    with pytest.raises(ValueError):
        nexus.aligned(by_gameweek.drop(index=11), target)
    assert nexus.aligned(np.eye(3), target).loc[11].tolist() == [0.0, 1.0, 0.0]


def test_an_empty_forecast_records_nothing():
    assert nexus.record_forecast(None, {"season": "2026-27", "target": None, "players": {}})["recorded"] == 0
