"""Decision-level disagreement (audit R9): challengers' forecasts through the champion's own decision rules."""

from datetime import UTC, datetime

import pytest

from fpl_nexus.advisor.context import challenger_predictions
from fpl_nexus.agents import brief

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
POSITIONS = ["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3
WEEKS = (15, 16)


def player(pid, position, points, supported=True):
    return {"player_id": pid, "player_code": 100 + pid, "player": f"P{pid}", "position": position,
            "team_id": pid % 8 + 1, "team": f"C{pid % 8 + 1}", "status": "a", "chance_of_playing_next_round": None,
            "selling_price": 50, "now_cost": 50, "upcoming_fixtures": [], "evidence": {"supported": supported},
            "performance": {"predicted_points": dict.fromkeys(WEEKS, points), "sample_matches": 10,
                            "recent_minutes": 90}}


def context(points=2.0):
    squad = [player(i, position, points) for i, position in enumerate(POSITIONS, start=1)]
    return {"squad": squad, "for_gameweek": 15, "decision": {"horizon": len(WEEKS)}, "budget": {"bank": 10}}


def move(out_id, in_id):
    return {"player_out": f"P{out_id}", "player_in": f"P{in_id}", "out_id": out_id, "in_id": in_id}


def test_moves_are_valued_like_a_plan_with_the_armband():
    ctx = context()
    star = player(50, "FWD", 10.0, supported=False)
    # Before: XI of 2s (22) and a captain's second 2, each week. After: the 10-point forward starts and captains.
    value = brief.value_moves(ctx, [star], [move(15, 50)])
    assert value == {"horizon_gain": 32.0, "next_gameweek_gain": 16.0, "clears_bar": True, "unsupported": ["P50"]}
    assert brief.value_moves(ctx, [star], []) == {"horizon_gain": 0.0, "next_gameweek_gain": 0.0,
                                                  "clears_bar": True, "unsupported": []}
    assert brief.value_moves(ctx, [star], [move(15, 51)]) is None          # unknown to this context
    weak = player(51, "FWD", 2.1)
    assert brief.value_moves(ctx, [weak], [move(15, 51)])["clears_bar"] is False   # +0.2 is under the 1.5 bar


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        self.params = params
        return self

    def fetchall(self):
        return self.rows


def test_ledger_forecasts_keep_every_week_and_the_deadline_weeks_p60():
    conn = Rows([(7, 15, 5.5, 0.9), (7, 16, 4.0, 0.8), (8, 15, 2.0, None)])
    out = brief.ledger_forecasts(conn, "2026-27", 15, "nexus")
    assert out == {7: {"points": {15: 5.5, 16: 4.0}, "p60": 0.9}, 8: {"points": {15: 2.0}, "p60": None}}
    assert conn.params == ("2026-27", 15, "nexus")


def test_incomplete_challenger_forecasts_are_refused_not_read_as_zero():
    full = {1: {"points": {15: 2.0, 16: 2.0}}, 2: {"points": {15: 1.0, 16: 1.0}}}
    predictions, status = challenger_predictions(full, [1, 2], 15, 2, "nexus")
    assert predictions is full and status == {"status": "shadow", "source": "nexus"}
    with pytest.raises(ValueError, match="miss 1 current player"):
        challenger_predictions(full, [1, 2, 3], 15, 2, "nexus")
    with pytest.raises(ValueError, match="for 1"):
        challenger_predictions({**full, 2: {"points": {15: 1.0}}}, [1, 2], 15, 2, "nexus")


def named(name, pid):
    return {"player": name, "player_id": pid, "predicted": 5.0}


BASE = {"action": "transfer", "moves": [move(3, 50)], "captain": named("A", 1), "starters": [named("A", 1)],
        "horizon_gain": 1.76}
SAME = {**BASE, "vice_captain": None}
ROLLS = {"action": "roll", "moves": [], "captain": named("B", 2), "starters": [named("A", 1)],
         "horizon_gain": 0.0, "vice_captain": None}


def run_decisions(monkeypatch, steps, recorded=("nexus", "ensemble"), failing=()):
    from fpl_nexus.advisor import context as advisor_context

    def fake_context(conn, state, now=None, forecasts=None, forecast_source=None, players_out=None):
        if forecast_source in failing:
            raise ValueError(f"{forecast_source} forecasts miss 3 current player(s)")
        return {"source": forecast_source}

    def fake_value(ctx, players, moves):         # +2 for the champion's move under the champion, else +0.6
        source = ctx.get("source", "champion")
        gain = 0.0 if not moves else 2.0 if source == "champion" else 0.6
        return {"horizon_gain": gain, "next_gameweek_gain": 0.5, "clears_bar": gain >= 1.5, "unsupported": []}

    monkeypatch.setattr(advisor_context, "build_context", fake_context)
    monkeypatch.setattr(brief, "ledger_forecasts",
                        lambda conn, season, target, source: {1: {"points": {15: 1.0}}} if source in recorded else {})
    monkeypatch.setattr(brief, "champion", lambda ctx, players: steps[ctx["source"]])
    monkeypatch.setattr(brief, "value_moves", fake_value)
    champion_context = {"season": "2026-27", "for_gameweek": 15}
    return brief.decisions(None, None, champion_context, [], BASE, {}, NOW)


def test_agreement_is_ok_and_a_different_call_is_flagged_with_all_four_valuations(monkeypatch):
    result = run_decisions(monkeypatch, {"nexus": SAME, "ensemble": SAME})
    assert result["status"] == "ok" and "make the same transfers and captain" in result["summary"]

    result = run_decisions(monkeypatch, {"nexus": SAME, "ensemble": ROLLS})
    assert result["status"] == "warn"
    assert result["summary"] == (
        "Same rules, different forecasts: ensemble would roll, captain B (ensemble's forecasts: its pick +0.00, "
        "the champion's +0.60; the champion's forecasts: its pick +0.00, the champion's +2.00).")
    row = {r["source"]: r for r in result["decisions"]}["ensemble"]
    assert row["champion_pick"]["champion"]["horizon_gain"] == 2.0
    assert row["champion_pick"]["challenger"]["clears_bar"] is False
    assert row["changes"] == ["roll instead", "captain B"]


def test_a_pick_the_champion_would_never_buy_is_named():
    value = {"horizon_gain": 3.0, "next_gameweek_gain": 1.0, "clears_bar": True, "unsupported": ["P60"]}
    row = {"source": "nexus", "moves": [move(4, 60)], "captain": "A", "transfers_change": True,
           "captain_change": False, "its_pick": {"champion": value, "challenger": value},
           "champion_pick": {"champion": None, "challenger": value}}
    assert brief._disagreement(row) == (
        "nexus would make P4 → P60 (nexus's forecasts: its pick +3.00, the champion's +3.00; the champion's "
        "forecasts: its pick +3.00, the champion's ?; the champion's evidence check would not buy P60)")


def test_missing_or_refused_forecasts_never_pass_as_agreement(monkeypatch):
    assert run_decisions(monkeypatch, {}, recorded=())["status"] == "skipped"
    result = run_decisions(monkeypatch, {"nexus": SAME}, failing=("ensemble",))
    assert result["status"] == "error"
    assert {r["source"]: r.get("error") for r in result["decisions"]}["ensemble"].startswith("ensemble forecasts miss")
