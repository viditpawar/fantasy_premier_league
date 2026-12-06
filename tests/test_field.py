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


class _Rows:
    """A stand-in connection: answers by the first table named in the query."""

    def __init__(self, leagues, standings):
        self.leagues, self.standings = leagues, standings

    def execute(self, sql, params):
        self._rows = ([(league,) for league in self.leagues] if "manager_leagues" in sql
                      else self.standings.get(params[1], []))
        return self

    def fetchall(self):
        return self._rows


def test_league_rivals_take_small_leagues_whole_and_a_window_of_big_ones():
    small = [(10, 1), (99, 2), (11, 3)]
    big = [(entry, entry) for entry in range(1, 61)]          # 60 members, the manager (99) not among them
    big_with_me = [(entry, entry) for entry in range(1, 61) if entry != 30] + [(99, 30)]
    conn = _Rows([1, 2, 3], {1: small, 2: big, 3: big_with_me})
    rivals = field.league_rivals(conn, "2026-27", 99)
    assert rivals[1] == [10, 11]
    assert 2 not in rivals
    assert sorted(rivals[3]) == list(range(20, 30)) + list(range(31, 41))


def test_captain_share_counts_double_and_triple_multipliers():
    picks = [{"multipliers": {1: 2, 2: 1}, "chip": None}, {"multipliers": {1: 3, 2: 1}, "chip": "3xc"},
             {"multipliers": {2: 2}, "chip": None}, {"multipliers": {3: 1}, "chip": None}]
    assert field.captain_share(picks) == {1: 50.0, 2: 25.0}
    assert field.captain_share([]) == {}
