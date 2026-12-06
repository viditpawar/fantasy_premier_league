import numpy as np
import pytest

from fpl_nexus.models import profiles


def player(code, position="MID", minutes=900, goals=0, assists=0, xg=1.0, xa=1.0, points=40, value=60, **extra):
    base = {"player_code": code, "position": position, "minutes": float(minutes), "goals": float(goals),
            "assists": float(assists), "xg": xg, "xa": xa, "threat": 100.0, "creativity": 100.0, "bps": 100.0,
            "saves": 0.0, "xgc": 5.0, "defcon": None, "points": float(points), "value": value}
    return {**base, **extra}


def test_flag_needs_both_a_two_goal_gap_and_a_small_tail():
    assert profiles.flag(7, 2.0)[0] == "above"
    assert profiles.flag(0, 6.0)[0] == "below"
    assert profiles.flag(3, 1.5)[0] is None            # unlikely-ish, but the gap is under 2
    assert profiles.flag(12, 10.0)[0] is None          # gap of 2, but not unusual at that volume
    assert profiles.flag(3, None) == (None, None)


def test_assists_are_compared_with_scaled_expected_assists():
    one = [player(1, assists=5, xa=1.0)]
    assert profiles.finishing(one, scale=1.0)[1]["assists_flag"] == "above"
    assert profiles.finishing(one, scale=2.0)[1]["assists_flag"] is None
    assert profiles.finishing(one, scale=2.0)[1]["xa"] == pytest.approx(2.0)


def test_nearest_excludes_self_and_orders_by_distance():
    X = np.array([[0.0], [1.0], [3.0], [10.0]])
    assert profiles.nearest(X, k=2).tolist() == [[1, 2], [0, 2], [1, 0], [2, 1]]


def test_feature_matrix_drops_features_never_reported():
    pool = [player(i, xg=float(i)) for i in range(1, 8)]
    X, names = profiles.feature_matrix(pool, "MID")
    assert "defcon" not in names and "xg" in names
    assert np.allclose(X.mean(axis=0), 0)


def test_labels_name_the_strongest_traits():
    names = ("xg", "xa", "bps")
    assert profiles.label(np.array([1.2, 0.8, 0.1]), names) == "High shots on goal and chance creation"
    assert profiles.label(np.array([-0.6, -0.4, -0.9]), names) == "Low involvement"
    assert profiles.label(np.array([0.2, 0.1, -0.1]), names) == "All-round"


def test_similarity_check_prefers_stat_neighbours_when_stats_drive_points():
    rng = np.random.default_rng(0)
    first, second = [], []
    for code in range(60):
        skill = rng.normal()
        first.append(player(code, xg=3 + skill, xa=2 + skill, value=int(rng.integers(45, 120))))
        second.append(player(code, points=60 + 20 * skill))
    result = profiles.similarity_check(first, second)
    assert result["players"] == 60
    assert result["passed"] and result["stat_gap"] < result["price_gap"]


def test_regression_check_measures_cooling_of_flagged_finishers():
    first = [player(1, goals=8, xg=2.0), player(2, goals=1, xg=1.0)]
    second = [player(1, goals=3, xg=2.5), player(2, goals=1, xg=1.0)]
    result = profiles.regression_check(first, second)
    assert result["above"]["players"] == 1
    assert result["above"]["first_half"] == pytest.approx(0.6)
    assert result["above"]["passed"]
    assert result["below"] == {"players": 0, "passed": False}


def test_club_finishing_sums_matches_and_flags_unusual_defence():
    matches = [(1, 0, 3, 1.0, 0.5)] * 6 + [(2, 1, 1, 1.0, 1.0)] * 6
    clubs = profiles.club_finishing(matches)
    assert clubs[1]["matches"] == 6 and clubs[1]["goals_against"] == 18
    assert clubs[1]["against_flag"] == "above" and clubs[1]["for_flag"] == "below"
    assert clubs[2]["for_flag"] is None and clubs[2]["against_flag"] is None
