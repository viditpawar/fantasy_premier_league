from datetime import UTC, datetime

import pytest

from fpl_nexus.advisor.news import validate_news
from fpl_nexus.agents import sensitivity


def starter(name, pid, predicted, team="ARS"):
    return {"player": name, "player_id": pid, "team": team, "predicted": predicted}


BASE = {
    "starters": [starter("A", 1, 6.0), starter("B", 2, 4.0)],
    "captain": starter("A", 1, 6.0),
    "moves": [{"player_out": "C", "player_in": "D"}],
}


def test_xi_points_counts_the_captain_twice():
    assert sensitivity.xi_points(BASE) == pytest.approx(16.0)
    assert sensitivity.xi_points({"starters": [starter("A", 1, None)]}) == 0.0


def test_differences_name_moves_captain_and_new_starters():
    other = {"starters": [starter("B", 2, 4.0), starter("E", 5, 3.0)], "captain": starter("B", 2, 4.0),
             "moves": [{"player_out": "A", "player_in": "F"}]}
    assert sensitivity.differences(BASE, other) == ["A → F", "captain B", "starts E"]
    assert sensitivity.differences(BASE, {**BASE, "moves": []}) == ["roll instead"]
    assert sensitivity.differences(BASE, BASE) == []


def test_what_if_items_pass_the_advisors_news_check():
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    players = [{"player": "A", "team": "ARS", "player_id": 1}]
    for scenario, spec in sensitivity.SCENARIOS.items():
        checked = validate_news([sensitivity.item(players[0], scenario, now)], players, now)
        assert not checked["rejected"]
        applied = checked["applied"][0]
        assert applied["status"] == spec["status"] and applied["availability"] == spec["availability"]
        assert applied["source"].startswith("https://what-if.invalid/")
    scopes = {s: validate_news([sensitivity.item(players[0], s, now)], players, now)["applied"][0]["scope"]
              for s in sensitivity.SCENARIOS}
    assert scopes == {"misses_week": "next_gameweek", "out_long": "until_return", "rotation": "horizon"}


def test_summary_separates_transfer_changes_from_bench_cover(monkeypatch):
    from fpl_nexus.advisor import context
    from fpl_nexus.agents import brief

    base = {"starters": [starter("A", 1, 6.0, team="ARS"), starter("B", 2, 4.0, team="ARS")],
            "captain": starter("A", 1, 6.0), "moves": []}
    responses = {
        "A": {"starters": [starter("B", 2, 4.0), starter("E", 5, 3.0)], "captain": starter("B", 2, 4.0),
              "moves": [{"player_out": "A", "player_in": "F"}], "action": "transfer"},
        "B": {"starters": [starter("A", 1, 6.0), starter("E", 5, 3.0)], "captain": starter("A", 1, 6.0),
              "moves": [], "action": "roll"},
    }

    def fake_context(conn, state, now=None, news=None):
        return {"team_news": {"applied": news}, "who": news[0]["player"]}

    monkeypatch.setattr(context, "build_context", fake_context)
    monkeypatch.setattr(brief, "champion", lambda ctx, players: responses[ctx["who"]])
    now = datetime(2026, 12, 10, tzinfo=UTC)
    result = sensitivity.what_if(None, None, base, {}, now, scenarios=("misses_week",))
    assert result["status"] == "ok"
    assert result["summary"].startswith("1 of 2 what-ifs change the transfers and 1 the captain")
    by_player = {r["player"]: r for r in result["scenarios"]}
    assert by_player["A"]["loss"] == pytest.approx(16.0 - 11.0)
    assert by_player["B"]["changes"] == ["starts E"] and not by_player["B"]["transfers_change"]
