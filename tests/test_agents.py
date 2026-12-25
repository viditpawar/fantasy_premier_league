"""Gameweek brief: the champion's choice, the legality checks and the flags around them."""

from datetime import UTC, datetime, timedelta

from fpl_nexus.agents import brief
from fpl_nexus.agents.__main__ import render

NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
POSITIONS = ["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3


def squad():
    players = []
    for index, position in enumerate(POSITIONS, start=1):
        players.append({"player_id": index, "player_code": 100 + index, "player": f"P{index}", "position": position,
                        "team_id": index % 8 + 1, "team": f"C{index % 8 + 1}", "status": "a",
                        "chance_of_playing_next_round": None, "ban_risk": None, "evidence": {"supported": True},
                        "performance": {"predicted_points": {15: float(index)}}})
    # Slots 1-11: GKP 1, DEF 3-6, MID 8-11, FWD 13-14 (4-4-2); bench 7, 12, 15, keeper 2 last.
    order = [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14, 7, 12, 15, 2]
    for slot, pid in enumerate(order, start=1):
        players[pid - 1]["squad_position"] = slot
    return players


LINEUP = {"formation": "4-4-2", "starters": [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14], "bench": [7, 12, 15, 2],
          "warnings": []}


def swapped(lineup, out_id, in_id):
    return {**lineup, "starters": [in_id if i == out_id else i for i in lineup["starters"]],
            "bench": [in_id if i == out_id else i for i in lineup["bench"]]}


def option(out_id, in_id, gain, eligible=True, nxt=0.5):
    return {"player_out": f"P{out_id}", "player_in": f"N{in_id}", "out_id": out_id, "in_id": in_id,
            "horizon_gain": gain, "next_gameweek_gain": nxt, "bank_after": 3, "eligible": eligible,
            "lineup": swapped(LINEUP, out_id, in_id), "captain_candidates": [14, 13]}


def plan(gain, transfers, eligible=True):
    moves = [{"player_out": f"P{i}", "player_in": f"M{i}", "out_id": i, "in_id": 200 + i, "position": "MID"}
             for i in range(8, 8 + transfers)]
    return {"plan_id": f"ft-{transfers}", "kind": "free_transfers", "transfers": transfers, "moves": moves,
            "horizon_gain": gain, "next_gameweek_gain": 0.4, "bank_after": 0, "eligible": eligible,
            "lineup": LINEUP, "captain_candidates": [14, 13]}


def decision(options=(), plans=()):
    return {"transfer_options": list(options), "squad_plans": {"plans": list(plans)}, "lineup": LINEUP,
            "captain_candidates": [14, 13], "horizon": 4}


def test_no_eligible_option_means_roll():
    pick = brief.choose(decision([option(3, 50, 3.0, eligible=False)], [plan(9.0, 3, eligible=False)]))
    assert pick["kind"] == "roll" and pick["moves"] == []


def test_near_ties_go_to_fewer_transfers():
    # A two-transfer plan 1.0 better than one transfer is inside the 1.5 tie margin: one transfer wins.
    pick = brief.choose(decision([option(3, 50, 2.0)], [plan(3.0, 2)]))
    assert pick["kind"] == "transfer" and pick["moves"][0]["in_id"] == 50
    assert pick["alternatives"][0]["transfers"] == 2
    # A clear gain takes the plan.
    pick = brief.choose(decision([option(3, 50, 2.0)], [plan(6.0, 2)]))
    assert pick["kind"] == "plan" and pick["transfers"] == 2


def test_each_extra_transfer_has_to_clear_the_tie_margin():
    pick = brief.choose(decision([option(3, 50, 4.0)], [plan(4.8, 2), plan(6.0, 3)]))
    assert pick["transfers"] == 1
    assert {o["transfers"] for o in pick["alternatives"]} == {2, 3}


def test_close_lineup_calls_preserve_formation_and_captain():
    players = [{**p, "predicted": 4.0, "chance": None} for p in squad()]
    starters = [p for p in players if p["player_id"] in LINEUP["starters"]]
    bench = [p for p in players if p["player_id"] in LINEUP["bench"]]
    result = brief.close_calls(starters, bench, 1)
    assert any(row["reserve"] == "P7" for row in result)
    assert all(row["starter"] != "P1" and row["reserve"] != "P2" for row in result)


def context(free=1, deadline=NOW + timedelta(days=2)):
    return {"squad": squad(), "transfer_candidates": {}, "for_gameweek": 15, "free_transfers": free,
            "deadline": deadline.isoformat(), "state_verified": True, "budget": {"bank": 0},
            "decision": decision([option(15, 60, 2.0)]), "chip_advice": {}, "ranking_policy": {}}


def incoming(team_id=2):
    return {60: {"player_id": 60, "player_code": 160, "player": "N60", "position": "FWD", "team_id": team_id,
                 "team": f"C{team_id}", "status": "a", "chance_of_playing_next_round": None, "now_cost": 60}}


def test_a_legal_recommendation_passes_verification():
    ctx = context()
    chosen = brief.champion(ctx, incoming())
    assert chosen["moves"][0]["in_id"] == 60 and chosen["captain"]["player"] == "P14"
    result = brief.verify(ctx, chosen, NOW)
    assert result["status"] == "ok", result


def test_reviewed_hold_keeps_the_model_transfer_as_an_alternative():
    ctx = context()
    chosen = brief.champion(ctx, incoming(), hold_reason="The projected gain is small.")
    assert chosen["action"] == "roll" and not chosen["moves"]
    assert chosen["model_pick"]["moves"][0]["in_id"] == 60
    assert chosen["decision_reason"] == "The projected gain is small."
    assert "+0.50 in GW15, +2.00 over 4 weeks" in chosen["summary"]
    assert chosen["free_transfers_after"] == 1
    assert chosen["alternatives"][0]["moves"][0]["in_id"] == 60
    assert brief.verify(ctx, chosen, NOW)["status"] == "ok"


def test_verification_blocks_hits_bans_and_a_fourth_player_from_a_club():
    ctx = context(free=0)
    chosen = brief.champion(ctx, incoming())
    assert any("points hit" in f for f in brief.verify(ctx, chosen, NOW)["failures"])
    ctx = context()
    # Three players already at club C6 (ids 5 and 13 by construction, plus one more), then a fourth is bought.
    ctx["squad"][2]["team_id"] = 6
    chosen = brief.champion(ctx, incoming(team_id=6))
    assert any("puts 4 players" in f for f in brief.verify(ctx, chosen, NOW)["failures"])
    ctx = context()
    ctx["squad"][8]["status"] = "s"            # P9 starts but is suspended
    chosen = brief.champion(ctx, incoming())
    assert any("unavailable" in f for f in brief.verify(ctx, chosen, NOW)["failures"])
    ctx = context(deadline=NOW - timedelta(minutes=1))
    chosen = brief.champion(ctx, incoming())
    assert any("deadline" in f for f in brief.verify(ctx, chosen, NOW)["failures"])


def test_unconfirmed_free_transfers_and_booking_risk_are_warnings():
    ctx = context()
    ctx["free_transfers_confirmed"] = False
    ctx["squad"][3]["ban_risk"] = {"yellows": 4}
    chosen = brief.champion(ctx, incoming())
    result = brief.verify(ctx, chosen, NOW)
    assert result["status"] == "warn"
    assert any("not confirmed" in w for w in result["warnings"]) and any("booking" in w for w in result["warnings"])


def test_worst_status_and_render():
    assert brief.worst("ok", "warn", "skipped") == "warn" and brief.worst("ok", "fail", "error") == "fail"
    ctx = context()
    chosen = brief.champion(ctx, incoming())
    chosen.pop("squad"), chosen.pop("lineup")
    text = render({"gameweek": 15, "status": "ready", "generated_at": NOW.isoformat(), "headline": chosen["summary"],
                   "steps": {"champion": chosen, "verify": brief.step("ok", "Legal; nothing to check.")}})
    assert "P14 (C)" in text and "P13 (V)" in text and "N60" in text


def test_clean_sheet_from_the_opponents_rate():
    assert round(brief.poisson_clean_sheet(1.0), 3) == 0.368


def test_confirmed_absence_reruns_the_champion_and_keeps_the_original_choice(monkeypatch):
    from fpl_nexus.advisor import context as advisor_context
    from fpl_nexus.agents import captaincy
    from fpl_nexus.news import extract

    report = {"player_code": 114, "status": "out", "kind": "injury", "confirmed": True,
              "official": False, "contradiction": False, "sources": ["club"],
              "quote": "P14 will miss the derby", "url": "https://example.invalid/report"}

    def build(*args, confirmed_out=frozenset(), **kwargs):
        ctx = context()
        ctx["season"] = "2026-27"
        if 114 in confirmed_out:
            ctx["squad"][13]["status"] = "i"
            ctx["decision"] = decision()
            ctx["decision"]["lineup"] = swapped(LINEUP, 14, 15)
            ctx["decision"]["lineup"]["bench"] = [14 if pid == 15 else pid for pid in LINEUP["bench"]]
            ctx["decision"]["captain_candidates"] = [13, 15]
        return ctx

    monkeypatch.setattr(advisor_context, "build_context", build)
    monkeypatch.setattr(extract, "player_signals", lambda *_args, **_kwargs: [report])
    monkeypatch.setattr(brief, "_players", lambda *args: incoming())
    monkeypatch.setattr(brief, "news", lambda *args: brief.step("ok", "club report", signals=[report]))
    for name in ("freshness", "challengers", "decisions", "market", "minutes"):
        monkeypatch.setattr(brief, name, lambda *args: brief.step("ok", "covered"))
    monkeypatch.setattr(captaincy, "compare", lambda *args: brief.step("ok", "covered"))
    recovered = brief.build_brief(None, {}, now=NOW, log=lambda *_: None)
    assert recovered["news_recovery"]["status"] == "verified"
    assert recovered["news_recovery"]["original"]["captain"]["player_id"] == 14
    assert recovered["steps"]["champion"]["captain"]["player_id"] == 13
    assert recovered["steps"]["verify"]["status"] == "ok"


def test_fixed_squad_outlook_includes_six_weeks_and_the_chip_only_affects_the_target(monkeypatch):
    from types import SimpleNamespace

    from fpl_nexus.advisor import learned, model

    ctx = context()
    ctx["season"] = "2026-27"
    champion = brief.champion(ctx, incoming())
    champion["chips"] = {"bench_boost": "confirmed"}
    predictions = {p["player_code"]: {"points": dict.fromkeys(range(15, 21), 2.0)}
                   for p in ctx["squad"] + champion["squad"]}
    monkeypatch.setattr(learned, "load_published", lambda *args: (predictions, {}))
    monkeypatch.setattr(model, "best_lineup", lambda *args: {**LINEUP, "score": 22.0})
    monkeypatch.setattr(model, "captain_order", lambda players, *_args: players[:1])
    conn = SimpleNamespace(execute=lambda *_args: SimpleNamespace(fetchone=lambda: (14,)))
    out = brief.fixed_squad_outlook(conn, ctx, champion, ctx["squad"])
    assert [row["gameweek"] for row in out["weeks"]] == list(range(15, 21))
    assert out["weeks"][0]["difference"] == 8
    assert out["weeks"][1]["difference"] == 0
