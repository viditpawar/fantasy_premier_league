from fpl_nexus.evaluate import decision_ablation
from fpl_nexus.optimize.problem import Start


def test_all_seven_cells_score_the_same_fixed_squad_under_identical_inputs():
    players = [(i, i % 7 + 1, position, 50, i % 7 + 1, i)
               for i, position in enumerate([1] * 2 + [2] * 5 + [3] * 5 + [4] * 3, 1)]
    squad = [row[0] for row in players]
    weeks = [20, 21]
    values = {(i, week): (1.0 + i / 10, 1.0) for i in squad for week in weeks}
    result = decision_ablation.compare_week({
        "weeks": weeks, "players": players, "start": Start(20, squad, dict.fromkeys(squad, 50), 15, 1, {}),
        "values": dict.fromkeys(decision_ablation.SOURCES, values),
        "actual": [(i, 2, 90) for i in squad],
    })
    assert set(result) == set("ABCDEFG")
    assert all(row["net_points"] == 24 and not row["moves"] for row in result.values())
