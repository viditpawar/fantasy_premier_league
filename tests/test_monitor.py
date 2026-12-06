"""Monitoring: automatic substitutions, hindsight XI, decision regret and drift."""

from fpl_nexus.evaluate import monitor

# Squad: 1-2 GKP, 3-7 DEF, 8-12 MID, 13-15 FWD. Starters 4-4-2; bench 7 (DEF), 12 (MID), 15 (FWD), keeper 2.
POSITION = {i: "GKP" for i in (1, 2)} | {i: "DEF" for i in range(3, 8)} | {i: "MID" for i in range(8, 13)} \
    | {i: "FWD" for i in (13, 14, 15)}
STARTERS = [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14]
BENCH = [12, 7, 15, 2]


def test_autosubs_follow_bench_order_and_keep_the_formation_legal():
    minutes = {i: 90 for i in POSITION}
    minutes[13] = 0                                   # a forward misses out: first reserve (MID 12) comes on, 4-5-1 is legal
    assert monitor.autosub(STARTERS, BENCH, POSITION, minutes) == [1, 3, 4, 5, 6, 8, 9, 10, 11, 12, 14]
    minutes = {i: 90 for i in POSITION} | {13: 0, 14: 0}   # both forwards out: the XI needs a forward
    xi = monitor.autosub(STARTERS, BENCH, POSITION, minutes)
    assert 15 in xi and 12 in xi and sum(POSITION[p] == "FWD" for p in xi) >= 1
    minutes = {i: 90 for i in POSITION} | {1: 0}     # the keeper is replaced only by the reserve keeper
    assert monitor.autosub(STARTERS, BENCH, POSITION, minutes)[0] == 2


def test_captaincy_falls_to_the_vice_and_hindsight_is_never_worse():
    points = {i: 2 for i in POSITION} | {14: 10, 9: 6, 12: 13}
    minutes = {i: 90 for i in POSITION} | {14: 0}
    points[14] = 0
    result = monitor.lineup_points(STARTERS, BENCH, 14, 9, POSITION, points, minutes)
    assert result["armband"] == 9                     # captain did not play: the vice's 6 doubles
    assert result["points"] == sum(points[p] for p in result["xi"]) + 6
    best = monitor.best_xi(STARTERS + BENCH, POSITION, points)
    assert best["points"] >= result["points"] and 12 in best["xi"]


def test_score_brief_reports_regret():
    def player(i):
        return {"player_id": i, "player": f"P{i}", "position": POSITION[i]}
    brief = {"steps": {"champion": {"starters": [player(i) for i in STARTERS], "bench": [player(i) for i in BENCH],
                                    "captain": player(13), "vice_captain": player(14), "moves": []}}}
    points = {i: 2 for i in POSITION} | {12: 12}
    minutes = {i: 90 for i in POSITION}
    result = monitor.score_brief(brief, points, minutes)
    assert result["recommended_points"] == 11 * 2 + 2   # captain 13 scored 2, doubled
    assert result["best_captain"] == "P12" and result["regret"] > 0
    assert monitor.score_brief({"steps": {}}, points, minutes) is None


def test_psi_is_zero_for_the_same_distribution_and_large_for_a_shift():
    base = [i / 10 for i in range(200)]
    assert monitor.psi(base, base) == 0
    assert monitor.psi(base, [v + 10 for v in base]) > 0.25
    assert monitor.psi(base[:20], base) is None
    assert monitor.level(0.05, (0.1, 0.25)) == "ok" and monitor.level(0.3, (0.1, 0.25)) == "fail"
    assert monitor.worst(["ok", "skipped", "warn"]) == "warn"
    assert monitor.worst(["ok", "skipped"]) == "ok" and monitor.worst(["skipped"]) == "skipped"
