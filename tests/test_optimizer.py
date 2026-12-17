"""Whole-squad plans: legal combinations the single-move search cannot see."""

from collections import Counter

import pytest

from fpl_nexus.advisor.model import week_score
from fpl_nexus.advisor.optimizer import solve_squad, squad_plans
from fpl_nexus.advisor.rules import validate_suggestion

POSITIONS = ["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3


def make(code, position, rating, cost=50, club=None):
    return {
        "player_id": code,
        "player_code": code,
        "player": f"P{code}",
        "position": position,
        "status": "a",
        "chance_of_playing_next_round": None,
        "team_id": club if club is not None else code,
        "now_cost": cost,
        "selling_price": cost,
        "next_gameweek_fixture_count": 1,
        "ownership": 10.0,
        "performance": {"rating": rating, "recent_minutes": 90, "sample_matches": 6},
        "upcoming_fixtures": [{"gameweek": gw, "difficulty": 3} for gw in range(6, 10)],
    }


def squad():
    return [make(i, pos, 4.0) for i, pos in enumerate(POSITIONS, 1)]


def test_two_free_transfers_take_the_two_best_affordable_upgrades():
    owned = squad()
    pool = [make(100, "MID", 9.0), make(101, "FWD", 8.0), make(102, "DEF", 7.0), make(103, "MID", 9.5, cost=80)]
    result = squad_plans(owned, owned + pool, 6, 4, 0, 2, False)
    best = result["plans"][0]
    assert best["plan_id"] == "ft-1" and best["transfers"] == 2
    assert {m["in_id"] for m in best["moves"]} == {100, 101}
    assert best["eligible"] and best["bank_after"] == 0


def test_three_free_transfers_still_compare_a_two_transfer_plan():
    owned = squad()
    pool = [make(100 + i, "MID", 10.0 - i / 10) for i in range(5)]
    plans = squad_plans(owned, owned + pool, 6, 4, 0, 3, False)["plans"]
    assert [p["transfers"] for p in plans[:3]] == [3, 3, 3]
    assert {m["in_id"] for p in plans if p["transfers"] == 2 for m in p["moves"]} == {100, 101}


def test_a_sale_can_fund_a_purchase_that_no_single_move_affords():
    owned = squad()
    owned[14]["selling_price"] = owned[14]["now_cost"] = 70  # pricey, weak forward
    star = make(100, "MID", 10.0, cost=70)
    cheap_fwd = make(101, "FWD", 4.0, cost=50)
    plan = squad_plans(owned, owned + [star, cheap_fwd], 6, 4, 0, 2, False)["plans"][0]
    assert {m["in_id"] for m in plan["moves"]} == {100, 101}
    assert plan["bank_after"] == 0


def test_wildcard_respects_shape_clubs_and_budget():
    owned = squad()
    pool = [make(200 + i, "MID", 9.0, club=99) for i in range(5)]
    pool += [make(300 + i, pos, 6.0, cost=40) for i, pos in enumerate(POSITIONS)]
    new = solve_squad(owned, pool, list(range(6, 10)), 0, None)
    assert Counter(p["position"] for p in new) == Counter(POSITIONS)
    assert sum(p["team_id"] == 99 for p in new) == 3
    assert sum(p["now_cost"] for p in new) <= 50 * 15


def test_unavailable_or_cameo_players_are_never_bought():
    owned = squad()
    hurt = make(100, "MID", 12.0)
    hurt["status"] = "i"
    cameo = make(101, "MID", 12.0)
    cameo["performance"]["recent_minutes"] = 20
    result = squad_plans(owned, owned + [hurt, cameo], 6, 4, 0, 2, False)
    assert not result["plans"]


def test_wildcard_needs_a_clear_margin_over_free_transfers():
    owned = squad()
    pool = [make(100, "MID", 9.0)]
    result = squad_plans(owned, owned + pool, 6, 4, 0, 2, True)
    wildcard = next(p for p in result["plans"] if p["kind"] == "wildcard")
    assert wildcard["gain_over_best_free_plan"] == pytest.approx(0.0)
    assert not wildcard["eligible"]


def legal_order(owned):
    """A 4-4-2 XI first, then the bench, as FPL squad positions."""
    shape = {"GKP": 1, "DEF": 4, "MID": 4, "FWD": 2}
    starters, bench = [], []
    for p in owned:
        target = starters if shape[p["position"]] > 0 else bench
        shape[p["position"]] -= 1
        target.append(p)
    return [{**p, "squad_position": i} for i, p in enumerate(starters + bench, 1)]


def plan_context(owned, plans):
    from fpl_nexus.advisor.rules import context_fingerprint, transfer_state

    context = {
        "context_id": "x",
        "state_verified": True,
        "data_fresh": True,
        "free_transfers": 2,
        "budget": {"bank": 0},
        "transfer_state": transfer_state(2, 0),
        "squad": legal_order(owned),
        "transfer_candidates": {"GKP": [], "DEF": [], "MID": [], "FWD": []},
        "decision": {"transfer_options": [], "squad_plans": {"plans": plans}},
    }
    context["context_id"] = context_fingerprint(context)
    return context


def reply(context, **changes):
    base = {
        "context_id": context["context_id"],
        "recommended_transfers": [],
        "transfer_plan": {"plan_id": "ft-1", "reasoning": "Both moves together."},
        "hit_transfers": [],
        "captain": "P100",
        "vice_captain": "P15",
        "captaincy_reasoning": "Best scores.",
        "lineup_watch": [],
        "summary": "Make both moves.",
    }
    base.update(changes)
    return base


def test_reply_can_adopt_a_plan_and_captain_its_new_signing():
    owned = squad()
    owned[14]["performance"]["rating"] = 6.0
    pool = [make(100, "MID", 9.0), make(101, "FWD", 8.0)]
    plans = squad_plans(owned, owned + pool, 6, 4, 0, 2, False)["plans"]
    context = plan_context(owned, plans)
    assert validate_suggestion(context, reply(context))
    with pytest.raises(ValueError, match="plan_id"):
        validate_suggestion(context, reply(context, transfer_plan={"plan_id": "ft-9", "reasoning": "x"}))
    with pytest.raises(ValueError, match="not both"):
        validate_suggestion(
            context,
            reply(context, recommended_transfers=[{"player_out": "P8", "player_in": "P100", "position": "MID", "reasoning": "x"}]),
        )
    sold = next(m["player_out"] for m in plans[0]["moves"])
    with pytest.raises(ValueError, match="Captain"):
        validate_suggestion(context, reply(context, vice_captain=sold))
    plans[0]["eligible"] = False
    with pytest.raises(ValueError, match="not eligible"):
        validate_suggestion(context, reply(context))


def test_plan_scores_match_the_lineup_scoring():
    owned = squad()
    pool = [make(100, "MID", 9.0)]
    plan = squad_plans(owned, owned + pool, 6, 4, 0, 1, False)["plans"][0]
    starters = set(plan["lineup"]["starters"])
    xi = [week_score(p, 6) for p in owned + pool if p["player_id"] in starters]
    # The best XI plus the captain's second score.
    assert plan["weekly_scores"][0] == pytest.approx(sum(xi) + max(xi), abs=1e-3)


def test_wildcard_keeps_the_premium_captain_the_armband_doubles():
    owned = squad()
    owned[12]["performance"]["rating"] = 12.0  # premium forward
    owned[12]["now_cost"] = owned[12]["selling_price"] = 140
    # Two good mid-priced players together outscore the premium only
    # without the armband: 2 x 8 = 16 > 12, but 12 x 2 + 4 = 28 > 16 + 4.
    pool = [make(100, "FWD", 8.0, cost=70), make(101, "MID", 8.0, cost=70)]
    new = solve_squad(owned, pool, list(range(6, 10)), 0, None)
    assert 13 in {p["player_id"] for p in new}


def test_wildcard_keeps_incumbents_on_near_ties():
    owned = squad()
    twin = make(100, "GKP", 4.05)  # a hair better than the owned keepers
    new = solve_squad(owned, [twin], list(range(6, 10)), 0, None)
    assert {p["player_id"] for p in new} == {p["player_id"] for p in owned}


def test_unsupported_and_avoided_players_are_never_bought():
    owned = squad()
    blocked = make(100, "MID", 12.0)
    blocked["evidence"] = {"supported": False}
    avoided = make(101, "MID", 11.0, club=55)
    fine = make(102, "MID", 6.0)
    pool = opt_pool(owned + [blocked, avoided, fine], frozenset({55}))
    assert {p["player_id"] for p in pool} == {102}


def opt_pool(players, avoid):
    from fpl_nexus.advisor.optimizer import candidate_pool

    return candidate_pool(players, {p["player_id"] for p in squad()}, 6, list(range(6, 10)), avoid)


def test_differential_wildcard_prefers_low_ownership_on_near_ties():
    owned = squad()
    for p in owned[7:11]:  # four strong midfielders; only player 12 is worth replacing
        p["performance"]["rating"] = 9.0
    popular = make(100, "MID", 8.0)
    popular["ownership"] = 80.0
    rare = make(101, "MID", 7.8)
    rare["ownership"] = 2.0
    result = squad_plans(owned, owned + [popular, rare], 6, 4, 0, 1, True, tilt=1.0)
    plans = {p["plan_id"]: p for p in result["plans"]}
    assert 100 in plans["wildcard"]["squad_ids"]
    diff = plans["wildcard-differential"]
    assert 101 in diff["squad_ids"] and 100 not in diff["squad_ids"]
    assert 0 < diff["cost_vs_wildcard"] <= 4.0


def test_active_wildcard_plans_from_the_current_squad():
    from fpl_nexus.advisor.context import compute_chip_advice

    owned = squad()
    pool = [make(100, "MID", 9.0)]
    result = squad_plans(owned, owned + pool, 6, 4, 0, None, False, "wildcard")
    plan = result["plans"][0]
    assert plan["plan_id"] == "wildcard" and plan["eligible"] and plan["chip_already_active"]
    assert 100 in plan["squad_ids"]
    for p in owned:
        p.update(squad_position=p["player_id"], form_score=5, recent_form=[])
    advice = compute_chip_advice(owned, 6, ["freehit"], "wildcard", plans=result["plans"])
    assert "already active" in advice["wildcard"]["reason"]
