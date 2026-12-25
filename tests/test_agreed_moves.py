"""Shadow models may settle a near-tie between eligible moves, and nothing else."""

import pytest

from fpl_nexus.advisor import context as advisor_context
from fpl_nexus.advisor.optimizer import ranked_transfers
from fpl_nexus.agents import brief


def option(out_id, in_id, gain):
    return {"player_out": f"P{out_id}", "player_in": f"P{in_id}", "out_id": out_id, "in_id": in_id,
            "horizon_gain": gain, "next_gameweek_gain": 0.5, "eligible": True}


def run(monkeypatch, views, options=((1, 51, 2.17), (2, 52, 2.05)), recorded=True):
    decision = {"transfer_options": [option(*o) for o in options]}
    base = {"decision": decision, "season": "2026-27", "for_gameweek": 17}
    monkeypatch.setattr(brief, "ledger_forecasts", lambda *_: {1: {}} if recorded else {})
    monkeypatch.setattr(advisor_context, "build_context", lambda *_, forecast_source, **__: forecast_source)
    monkeypatch.setattr(brief, "value_moves",
                        lambda source, _players, moves: {"horizon_gain": views[source][moves[0]["in_id"]]})
    return decision, brief.agreed_moves(None, None, base, [], None)


def test_the_move_every_model_backs_goes_first(monkeypatch):
    decision, tie = run(monkeypatch, {"nexus": {51: -1.1, 52: 1.4}, "ensemble": {51: -1.2, 52: 1.2}})
    assert tie["moves"] == [(2, 52)] and "P1 → P51" in tie["note"]
    assert ranked_transfers(decision)[0]["in_id"] == 51
    ranked = ranked_transfers({**decision, "agreed_moves": tie["moves"]})
    assert [o["in_id"] for o in ranked] == [52, 51]


@pytest.mark.parametrize("views", [
    {"nexus": {51: 0.1, 52: 1.4}, "ensemble": {51: -1.2, 52: 1.2}},       # one model likes the first choice
    {"nexus": {51: -1.1, 52: 1.4}, "ensemble": {51: -1.2, 52: -0.1}}])    # one model dislikes the alternative
def test_a_split_changes_nothing(monkeypatch, views):
    assert run(monkeypatch, views)[1] is None


def test_a_clear_favourite_or_a_missing_model_changes_nothing(monkeypatch):
    views = {"nexus": {51: -1.1, 52: 1.4}, "ensemble": {51: -1.2, 52: 1.2}}
    assert run(monkeypatch, views, options=((1, 51, 4.0), (2, 52, 2.05)))[1] is None
    assert run(monkeypatch, views, recorded=False)[1] is None
