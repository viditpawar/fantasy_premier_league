"""A plan can buy a player outside the advisor's candidate lists; the brief keeps his forecast from the plan."""

from fpl_nexus.advisor.model import week_score
from fpl_nexus.agents import brief


def raw(pid, name):
    return {"player_id": pid, "player_code": 1000 + pid, "player": name, "position": "MID", "team": "C1",
            "status": "a", "chance_of_playing_next_round": None}


def test_a_plan_buy_outside_the_candidate_lists_keeps_its_forecast():
    owned = {**raw(1, "Out"), "squad_position": 7, "performance": {"predicted_points": {15: 3.0}}}
    decision = {"squad_plans": {"plans": [{"plan_id": "ft-1", "kind": "free_transfers",
                                          "incoming": [{"player_id": 9, "scores": [6.2, 5.1, 4.0, 4.4], "p60": 0.9,
                                                        "recent_minutes": 270}]}]}}
    context = {"squad": [owned], "transfer_candidates": {"MID": []}, "decision": decision, "for_gameweek": 15}
    pick = {"moves": [{"out_id": 1, "in_id": 9}]}
    squad = brief.new_squad(context, pick, {9: raw(9, "In")})
    bought = squad[0]
    assert bought["player"] == "In" and bought["squad_position"] == 7
    assert week_score(bought, 15) == 6.2 and week_score(bought, 18) == 4.4
    assert bought["performance"]["p60"] == 0.9


def test_a_candidate_keeps_its_own_row_and_an_unknown_buy_has_no_invented_forecast():
    candidate = {**raw(9, "In"), "performance": {"predicted_points": {15: 7.0}}}
    owned = {**raw(1, "Out"), "squad_position": 7}
    context = {"squad": [owned], "transfer_candidates": {"MID": [candidate]}, "decision": {}, "for_gameweek": 15}
    assert brief.new_squad(context, {"moves": [{"out_id": 1, "in_id": 9}]}, {})[0] is not candidate
    assert week_score(brief.new_squad(context, {"moves": [{"out_id": 1, "in_id": 9}]}, {})[0], 15) == 7.0
    context["transfer_candidates"] = {}
    bought = brief.new_squad(context, {"moves": [{"out_id": 1, "in_id": 9}]}, {9: raw(9, "In")})[0]
    assert "performance" not in bought                     # no plan record: shown as unknown, never made up
