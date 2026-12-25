"""Flagged targets are shown for a late check, never recommended; predictions refresh before they expire."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from fpl_nexus.advisor import learned
from fpl_nexus.advisor.optimizer import doubtful_targets, squad_plans

WEEKS = list(range(6, 10))
POSITIONS = ["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3


def make(code, position, points, chance=None, cost=50):
    predicted = dict.fromkeys(WEEKS, points)
    if chance is not None:
        predicted[6] = points * chance / 100      # as apply_ranking_policy discounts the coming week
    return {
        "player_id": code, "player_code": code, "player": f"P{code}", "position": position,
        "status": "a" if chance is None else "d", "chance_of_playing_next_round": chance,
        "team_id": code, "now_cost": cost, "price": cost / 10, "selling_price": cost, "for_gameweek": 6,
        "next_gameweek_fixture_count": 1, "ownership": 10.0,
        "performance": {"rating": points, "recent_minutes": 90, "sample_matches": 6, "predicted_points": predicted},
        "upcoming_fixtures": [{"gameweek": gw, "difficulty": 3} for gw in WEEKS],
    }


def squad():
    return [make(i, pos, 4.0) for i, pos in enumerate(POSITIONS, 1)]


def test_a_flagged_upgrade_is_reported_with_both_gains_but_never_planned():
    owned, target = squad(), make(100, "FWD", 6.0, chance=75)
    [row] = doubtful_targets(owned, [*owned, target], WEEKS, 0)
    assert (row["player_in"], row["chance"]) == ("P100", 75)
    # Two more points a week, and the armband's two more. Flagged, he sits out the first week:
    # half a point is inside the lineup margin, which prefers regular minutes.
    assert row["gain_if_fit"] == pytest.approx(16.0)
    assert row["gain_with_flag"] == pytest.approx(12.0)
    assert not squad_plans(owned, [*owned, target], 6, 4, 0, 1, False)["plans"]


@pytest.mark.parametrize("change", [
    {"chance_of_playing_next_round": 25}, {"status": "i", "chance_of_playing_next_round": 0},
    {"now_cost": 90, "price": 9.0}, {"news_override": {"availability": 0.5}}, {"evidence": {"supported": False}},
    {"team_id": 3, "player_code": 3}])
def test_unlikely_unaffordable_or_unsupported_targets_stay_hidden(change):
    owned = squad()
    assert doubtful_targets(owned, [*owned, {**make(100, "FWD", 6.0, chance=75), **change}], WEEKS, 0) == []


def test_a_marginal_flagged_target_is_not_worth_a_warning():
    owned = squad()
    assert doubtful_targets(owned, [*owned, make(100, "FWD", 4.1, chance=75)], WEEKS, 0) == []


@pytest.mark.parametrize(("hours", "fresh"), [(11, True), (13, False), (23, False)])
def test_predictions_are_refreshed_long_before_they_expire(monkeypatch, hours, fresh):
    signature = learned.outcome_digest([(100, 8, 90)])
    conn = MagicMock()
    monkeypatch.setattr(learned, "next_gameweek", lambda *_: 17)
    monkeypatch.setattr(learned, "schedule_is_current", lambda *_: True)
    generated = datetime.now(UTC) - timedelta(hours=hours)
    conn.execute.return_value.fetchone.side_effect = [
        ("2026-27",), (16,), (learned.LEARNED_VERSION, 16, 17, generated, True, signature, True), (True,)]
    conn.execute.return_value.fetchall.return_value = [(100, 8, 90)]
    assert learned.published_is_current(conn)[0] is fresh
    assert learned.REFRESH_AGE_HOURS <= learned.MAX_PREDICTION_AGE_HOURS / 2
