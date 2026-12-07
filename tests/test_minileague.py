"""Mini-league simulation (audit R6): squads scored on shared draws by FPL's rules."""

import numpy as np

from fpl_nexus.advisor import minileague as ml
from fpl_nexus.evaluate.team_points import lineup_points

POSITION = {1: "GKP", 2: "GKP", **{i: "DEF" for i in range(3, 8)}, **{i: "MID" for i in range(8, 13)},
            **{i: "FWD" for i in range(13, 16)}}
STARTERS = [1, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14]
BENCH = [2, 6, 7, 15]


def side(**changes):
    base = {"starters": STARTERS, "bench": BENCH, "captain": 13, "vice": 8, "multiplier": 2, "bench_boost": False,
            "chip": None, "hits": 0, "net": None}
    return {**base, **changes}


def draws(sims=400, seed=0):
    rng = np.random.default_rng(seed)
    minutes = {i: (rng.random(sims) < (0.6 if i in (5, 13, 9) else 0.95)).astype(np.int8) * 2 for i in POSITION}
    points = {i: np.where(minutes[i] > 0, rng.integers(1, 13, sims), 0) for i in POSITION}
    return points, minutes


def test_grouped_scoring_matches_the_shared_rules_draw_by_draw():
    points, minutes = draws()
    for team in (side(), side(multiplier=3), side(bench_boost=True), side(hits=8), side(captain=5, vice=13)):
        total = ml.squad_points(team, POSITION, points, minutes, 400)
        for k in range(400):
            expected = lineup_points(team["starters"], team["bench"], team["captain"], team["vice"], POSITION,
                                     {i: int(points[i][k]) for i in POSITION}, {i: int(minutes[i][k]) for i in POSITION},
                                     team["multiplier"], team["bench_boost"])["points"] - team["hits"]
            assert total[k] == expected


def test_a_player_without_a_fixture_scores_nothing_and_is_substituted():
    points, minutes = draws()
    del points[13], minutes[13]                       # the captain blanks: the vice takes the armband
    total = ml.squad_points(side(), POSITION, points, minutes, 400)
    reference = lineup_points(STARTERS, BENCH, 13, 8, POSITION, {i: int(points[i][0]) for i in points},
                              {i: int(minutes[i][0]) for i in minutes})
    assert total[0] == reference["points"] and 13 not in reference["xi"]


def test_team_reads_chips_hits_and_net_points():
    picks = {"active_chip": "3xc", "entry_history": {"points": 71, "event_transfers_cost": 4},
             "picks": [{"element": e, "position": n, "is_captain": e == 13, "is_vice_captain": e == 8}
                       for n, e in enumerate(STARTERS + BENCH, start=1)]}
    t = ml.team(picks)
    assert t["starters"] == STARTERS and t["bench"] == BENCH and t["captain"] == 13 and t["vice"] == 8
    assert t["multiplier"] == 3 and not t["bench_boost"] and t["hits"] == 4 and t["net"] == 67
    before = ml.before_deadline(t)
    assert before["multiplier"] == 2 and before["hits"] == 0 and before["net"] is None and before["captain"] == 13


def test_a_free_hit_week_is_skipped_for_the_team_taken_forward():
    def picks(captain, chip=None):
        return {"active_chip": chip, "picks": [{"element": e, "position": n, "is_captain": e == captain,
                                                "is_vice_captain": False}
                                               for n, e in enumerate(STARTERS + BENCH, start=1)]}
    stored = {(7, 3): picks(9), (7, 4): picks(14, "freehit")}
    assert ml.previous_team(stored, 7, 5)["captain"] == 9
    assert ml.previous_team(stored, 7, 4)["captain"] == 9
    assert ml.previous_team(stored, 8, 4) is None


def test_uncertain_captain_mixes_last_weeks_captain_and_the_top_mean():
    points, minutes = draws()
    points[12] = points[12] + 20                     # player 12 has the highest mean
    rng = np.random.default_rng(1)
    keep = ml.uncertain_captain(side(captain=13), POSITION, points, minutes, 400, 1.0, rng)
    switch = ml.uncertain_captain(side(captain=13), POSITION, points, minutes, 400, 0.0, rng)
    assert np.array_equal(keep, ml.squad_points(side(captain=13), POSITION, points, minutes, 400))
    assert np.array_equal(switch, ml.squad_points(side(captain=12), POSITION, points, minutes, 400))


def test_chances_count_ties_as_half_and_the_baseline_is_symmetric():
    a, b = np.array([1, 2, 3, 3]), np.array([2, 2, 1, 3])
    assert ml.chance(a, b) == (1 + 0.5 + 0.5) / 4
    assert abs(ml.normal_chance(a, b) + ml.normal_chance(b, a) - 1) < 1e-12
    assert ml.normal_chance(np.array([5, 5]), np.array([5, 5])) == 0.5


def test_a_mode_passes_only_if_it_beats_the_baseline_and_is_calibrated():
    good = [{"p": 0.9, "baseline": 0.6, "outcome": 1.0}] * 27 + [{"p": 0.9, "baseline": 0.6, "outcome": 0.0}] * 3
    result = ml.assess(good)
    assert result["beats_baseline"] and result["calibrated"] and result["passed"]
    off = [{"p": 0.9, "baseline": 0.5, "outcome": 1.0}] * 20 + [{"p": 0.9, "baseline": 0.5, "outcome": 0.0}] * 20
    result = ml.assess(off)
    assert not result["calibrated"] and not result["passed"]
    assert not ml.assess([])["passed"]
