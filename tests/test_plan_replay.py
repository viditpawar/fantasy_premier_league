"""D1 replay scoring: automatic substitutions, the armband, Bench Boost and Triple Captain."""

from fpl_nexus.evaluate.plan_replay import score_week

POSITION = {1: "GKP", 2: "GKP"} | {i: "DEF" for i in range(3, 8)} | {i: "MID" for i in range(8, 13)} \
    | {i: "FWD" for i in (13, 14, 15)}
SQUAD = list(range(1, 16))
STARTERS = [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14]
BENCH = [12, 7, 15, 2]


def test_plain_week_triple_captain_and_bench_boost():
    points = {i: 2 for i in SQUAD} | {13: 10, 12: 5}
    minutes = {i: 90 for i in SQUAD}
    plain, armband = score_week(SQUAD, STARTERS, BENCH, 13, 14, None, POSITION, points, minutes)
    assert armband == 13 and plain == 10 * 2 + 10 + 10           # ten starters on 2, the captain doubled
    triple, _ = score_week(SQUAD, STARTERS, BENCH, 13, 14, "3xc", POSITION, points, minutes)
    assert triple == plain + 10
    boost, _ = score_week(SQUAD, STARTERS, BENCH, 13, 14, "bboost", POSITION, points, minutes)
    assert boost == sum(points.values()) + 10                     # all fifteen count, plus the armband


def test_a_missing_captain_passes_the_armband_and_the_bench_comes_on():
    points = {i: 2 for i in SQUAD} | {12: 6}
    minutes = {i: 90 for i in SQUAD} | {13: 0}
    points[13] = 0
    total, armband = score_week(SQUAD, STARTERS, BENCH, 13, 14, None, POSITION, points, minutes)
    assert armband == 14 and total == 9 * 2 + 6 + 2 + 2           # first reserve on; the vice's 2 doubled
