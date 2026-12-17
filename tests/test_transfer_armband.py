"""Single transfers are valued with the captain's second score, as FPL scores them and as squad plans are."""

import pytest

from fpl_nexus.advisor.model import captain_order, decision_context

POSITIONS = ["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3


def player(pid, position, rating):
    return {"player_id": pid, "player_code": pid, "player": f"P{pid}", "position": position, "status": "a",
            "chance_of_playing_next_round": 100, "team_id": pid, "price": 5, "now_cost": 50, "selling_price": 50,
            "recent_form": [], "upcoming_fixtures": [{"gameweek": gw, "difficulty": 3} for gw in range(6, 10)],
            "performance": {"rating": rating, "recent_minutes": 90, "sample_matches": 5}}


def squad(captain_rating=5.0):
    players = [player(i, position, 5.0) for i, position in enumerate(POSITIONS, start=1)]
    players[14]["performance"]["rating"] = captain_rating        # the best forward wears the armband
    return players


def option(decision, out_id, in_id):
    return next(o for o in decision["transfer_options"] if o["out_id"] == out_id and o["in_id"] == in_id)


def test_buying_a_better_captain_counts_his_armband():
    # A 9-point midfielder for a 5: +4 in the XI and +4 on the armband, each of four weeks.
    decision = decision_context(squad(), {"MID": [player(100, "MID", 9.0)]}, 6, 0)
    assert option(decision, 8, 100)["horizon_gain"] == pytest.approx(32.0)
    assert option(decision, 8, 100)["next_gameweek_gain"] == pytest.approx(8.0)


def test_selling_the_captain_loses_his_armband():
    # The 10-point captain out for a 6: -4 in the XI and his second 10 becomes a 6, each of four weeks.
    decision = decision_context(squad(captain_rating=10.0), {"FWD": [player(100, "FWD", 6.0)]}, 6, 0)
    assert option(decision, 15, 100)["horizon_gain"] == pytest.approx(-32.0)


def test_a_move_away_from_the_armband_is_unchanged():
    decision = decision_context(squad(captain_rating=10.0), {"MID": [player(100, "MID", 6.0)]}, 6, 0)
    assert option(decision, 8, 100)["horizon_gain"] == pytest.approx(4.0)


def test_captain_preference_changes_both_the_pick_and_the_transfer_gain():
    owned = squad(captain_rating=7.0)
    owned[-1]["preferred_captain"] = True
    bruno = player(100, "MID", 7.25)
    result = decision_context(owned, {"MID": [bruno]}, 6, 0)
    move = option(result, 8, 100)
    assert move["captain_candidates"][:2] == [15, 100]
    assert move["next_gameweek_gain"] == pytest.approx(2.25)
    bruno["performance"]["rating"] = 8.25
    assert captain_order([*owned, bruno], {15, 100}, 6)[0]["player_id"] == 100
