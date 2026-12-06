"""Effective ownership and rank odds against the field."""

import numpy as np

from fpl_nexus.advisor import field


def test_effective_ownership_counts_multipliers():
    picks = [{"multipliers": {1: 2, 2: 1, 3: 0}, "chip": None},
             {"multipliers": {1: 3, 2: 1, 4: 1}, "chip": "3xc"}]
    result = field.effective_ownership(picks)
    assert result["eo"] == {1: 250.0, 2: 100.0, 3: 0.0, 4: 50.0}
    assert result["owned"][3] == 50.0 and result["chips"] == {"3xc": 1}


def test_compare_scores_only_players_the_field_owns():
    result = field.compare({1: 140.0, 2: 30.0}, {1: 150.0, 2: 20.0, 3: 5.0})
    assert result["players"] == 2 and result["mae"] == 10.0 and result["max_error"] == 10.0


def test_rank_odds_against_the_field():
    points = np.array([[10.0] * 100, [2.0] * 100, [6.0] * 100])   # three players, constant draws
    ids = [7, 8, 9]
    eo = {7: 150.0, 8: 100.0}                                       # the field captains 7 half the time
    odds = field.rank_odds(points, ids, {7: 2, 9: 1}, eo)
    assert odds["own_mean"] == 26.0 and odds["field_mean"] == 17.0 and odds["beat_field"] == 1.0
    assert odds["exposure"][8] == -2.0 and odds["exposure"][9] == 6.0
