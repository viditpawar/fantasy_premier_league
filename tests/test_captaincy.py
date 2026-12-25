"""The preferred captain keeps the armband unless every model, or a clear edge, says otherwise."""

import pytest

from fpl_nexus.advisor.model import captain_order
from fpl_nexus.agents import brief, captaincy

HIS, RIVAL = 1, 2


def player(pid, points, **extra):
    return {"player_id": pid, "player_code": pid, "player": f"P{pid}", "status": "a", "chance_of_playing_next_round": None,
            "performance": {"predicted_points": {17: points}, "sample_matches": 9, "recent_minutes": 90}, **extra}


def test_captain_margin_is_read_from_the_player():
    squad = [player(HIS, 5.4, preferred_captain=True), player(RIVAL, 6.5)]
    assert captain_order(squad, {1, 2}, 17)[0]["player_id"] == RIVAL          # 1.1 is over the default margin
    squad[0]["captain_margin"] = 2.0
    assert captain_order(squad, {1, 2}, 17)[0]["player_id"] == HIS


@pytest.mark.parametrize(("others", "expected"), [
    ({"nexus": {1: 5.7, 2: 6.4}, "ensemble": {1: 6.2, 2: 6.0}}, 2.0),        # split: he keeps it
    ({"nexus": {1: 5.7, 2: 6.4}, "ensemble": {1: 5.8, 2: 6.0}}, None),       # unanimous: the rival takes it
    ({}, 2.0)])                                                             # nothing to confirm the rival
def test_a_rival_needs_every_other_model(others, expected):
    assert captaincy.held_margin(others, HIS, RIVAL) == expected


@pytest.mark.parametrize(("rival", "margin", "words"), [(6.5, 2.0, "keeps the armband"), (7.6, None, "takes the armband")])
def test_a_clear_edge_still_moves_the_armband(monkeypatch, rival, margin, words):
    squad = [player(HIS, 5.4, preferred_captain=True), player(RIVAL, rival)]
    decision = {"transfer_options": [], "lineup": {}, "captain_candidates": [RIVAL, HIS]}
    monkeypatch.setattr(captaincy, "forecasts", lambda *_: {})
    found, note = brief.captain_margin(None, {"decision": decision, "squad": squad, "season": "s", "for_gameweek": 17})
    assert found == margin and words in note


def test_no_preference_or_an_agreed_captain_needs_no_margin():
    decision = {"transfer_options": [], "lineup": {}, "captain_candidates": [HIS, RIVAL]}
    context = {"decision": decision, "season": "s", "for_gameweek": 17}
    assert brief.captain_margin(None, {**context, "squad": [player(HIS, 6, preferred_captain=True), player(RIVAL, 5)]}) == (None, None)
    assert brief.captain_margin(None, {**context, "squad": [player(HIS, 6), player(RIVAL, 5)]}) == (None, None)
