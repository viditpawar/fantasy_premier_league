"""FPL Nexus phase 4: multi-week plans are legal, bank transfers, play chips and re-score."""

import copy

import numpy as np
import pytest

from fpl_nexus.optimize import legal, plan, rescore
from fpl_nexus.optimize.problem import Problem, Start, start_from_state
from fpl_nexus.optimize.solver import MODES, solve

POSITION = np.array([1] * 4 + [2] * 8 + [3] * 8 + [4] * 5)
OWNED = [0, 1, 4, 5, 6, 7, 8, 12, 13, 14, 15, 16, 20, 21, 22]


def test_next_round_doubt_expires_for_a_club_with_a_blank():
    import pandas as pd

    from fpl_nexus.optimize.problem import entry_availability

    entries = pd.DataFrame({"gameweek": [15, 16, 16], "kickoff": [20000, 20007, 20008]}, index=[0, 0, 1])
    frame = pd.DataFrame({"player_code": [101, 102]})
    info = {code: ("d", "", 50, None) for code in (101, 102)}
    assert entry_availability(entries, frame, info, target=15).tolist() == [0.5, 1.0, 1.0]


def build(weeks=3, free=1, bank=0, chips=None, mean=None, sims=400, seed=0) -> Problem:
    """25 players, 15 owned (owned worth 3 a week, the rest 2), all priced 5.0m."""
    n = len(POSITION)
    owned = np.isin(np.arange(n), OWNED)
    if mean is None:
        mean = np.where(owned[:, None], 3.0, 2.0) * np.ones((1, weeks))
    rng = np.random.default_rng(seed)
    played = rng.random((n, weeks, sims)) < 0.95
    points = np.where(played, rng.poisson(mean[:, :, None], (n, weeks, sims)), 0).astype(np.int16)
    ids = 100 + np.arange(n)
    start = Start(15, [int(ids[j]) for j in OWNED], {int(ids[j]): 50 for j in OWNED}, bank, free, chips or {})
    return Problem(
        weeks=list(range(15, 15 + weeks)), start=start, player_id=ids, name=[f"P{j}" for j in range(n)],
        position=POSITION.copy(), club=np.arange(n) % 10 + 1, price=np.full(n, 50), sell=np.full(n, 50),
        owned=owned, ownership=np.zeros(n), mean=mean, sd=np.ones((n, weeks)), points=points, played=played)


def test_a_clear_upgrade_is_bought_and_the_plan_is_legal():
    mean = build().mean
    mean[23] = 10.0                                  # a forward far better than ours
    problem = build(mean=mean)
    result = solve(problem)
    assert result.weeks[0].buy == [23] and len(result.weeks[0].sell) == 1
    assert problem.position[result.weeks[0].sell[0]] == 4
    assert 23 in result.weeks[0].starters
    assert [w.free_transfers for w in result.weeks] == [1, 1, 2]
    assert legal.check(problem, result) == []


def test_nothing_better_means_rolling_with_banked_transfers_capped_at_five():
    problem = build(free=4)
    result = solve(problem)
    assert all(not w.buy for w in result.weeks)
    assert [w.free_transfers for w in result.weeks] == [4, 5, 5]
    assert legal.check(problem, result) == []


def test_a_transfer_is_banked_for_two_moves_the_week_they_pay():
    mean = build().mean
    mean[[20, 21, 22]] = 4.0                         # our forwards
    mean[[23, 24]] = [0.0, 12.0, 12.0]               # better from next week
    problem = build(mean=mean)
    result = solve(problem)
    assert result.weeks[0].buy == []
    assert sorted(result.weeks[1].buy) == [23, 24]
    assert [w.free_transfers for w in result.weeks] == [1, 2, 1]
    assert [w.hits for w in result.weeks] == [0, 0, 0]
    assert legal.check(problem, result) == []


def test_a_free_hit_squad_reverts_and_keeps_the_banked_transfers():
    mean = build().mean
    mean[OWNED, 1] = 0.0                             # our whole squad blanks in the middle week
    problem = build(mean=mean, chips={"freehit": 17})
    result = solve(problem)
    middle = result.weeks[1]
    assert middle.chip == "freehit" and middle.buy == [] and middle.hits == 0
    assert set(middle.squad) != set(result.weeks[0].squad)
    assert result.weeks[2].squad == result.weeks[0].squad
    assert [w.free_transfers for w in result.weeks] == [1, 2, 2]
    assert legal.check(problem, result) == []


def test_triple_captain_goes_to_the_biggest_captain_week_and_pins_work():
    mean = build().mean
    mean[22] = [6.0, 14.0, 6.0]
    problem = build(mean=mean, chips={"3xc": 17})
    result = solve(problem)
    assert [w.chip for w in result.weeks] == [None, "3xc", None]
    assert result.weeks[1].captain == 22
    pinned = solve(problem, pinned={"3xc": 17})
    assert pinned.weeks[2].chip == "3xc"
    with pytest.raises(ValueError, match="cannot be pinned"):
        solve(problem, pinned={"3xc": 18})


def test_a_chip_whose_window_outlasts_the_horizon_is_only_played_when_pinned():
    mean = build().mean
    mean[22] = [6.0, 14.0, 6.0]
    problem = build(mean=mean, chips={"3xc": 19})     # plan covers GW15-17 only
    assert all(w.chip is None for w in solve(problem).weeks)


def test_hits_are_taken_only_when_allowed_and_worth_it():
    mean = build().mean
    mean[[20, 21]] = 4.0
    mean[[23, 24]] = 12.0
    problem = build(mean=mean)
    result = solve(problem, max_hits=1)
    assert sorted(result.weeks[0].buy) == [23, 24] and result.weeks[0].hits == 1
    assert result.weeks[1].free_transfers == 1
    assert legal.check(problem, result, max_hits=1) == []
    assert any("hit" in issue for issue in legal.check(problem, result, max_hits=0))
    assert solve(problem).weeks[0].hits == 0       # hits off by default


def test_safe_mode_caps_starters_from_one_match():
    mean = build().mean
    group = [4, 5, 6, 7, 12]
    mean[group] = 6.0
    problem = build(mean=mean)
    problem.matches = {t: [group] for t in range(3)}
    balanced = solve(problem, freeze=True)
    safe = solve(problem, MODES["safe"], freeze=True)
    assert all(len(set(w.starters) & set(group)) == 5 for w in balanced.weeks)
    assert all(len(set(w.starters) & set(group)) == 3 for w in safe.weeks)
    assert legal.check(problem, safe) == []


def test_the_legality_check_catches_broken_plans():
    mean = build().mean
    mean[23] = 10.0
    problem = build(mean=mean)
    good = solve(problem)

    def broken(change):
        bad = copy.deepcopy(good)
        change(bad.weeks)
        return legal.check(problem, bad)

    assert any("transfer count" in i for i in broken(lambda w: setattr(w[0], "free_transfers", 3)))
    assert any("bank" in i for i in broken(lambda w: setattr(w[0], "bank", 5)))
    assert any("captain" in i for i in broken(lambda w: setattr(w[0], "captain", w[0].bench[0])))
    assert any("not available" in i for i in broken(lambda w: setattr(w[1], "chip", "wildcard")))

    def sneak_in(weeks):                         # a player picked without being bought
        week = weeks[1]
        out = next(j for j in week.starters if problem.position[j] == 3)
        week.squad = sorted(set(week.squad) - {out} | {17})
        week.starters = [17 if j == out else j for j in week.starters]
    assert any("not the squad" in i for i in broken(sneak_in))

    problem.price[24] = 200                         # unaffordable
    def overspend(weeks):
        weeks[0].buy, weeks[0].sell = [24], [22]
    assert any("overspends" in i for i in broken(overspend))


def test_club_limit_and_free_hit_budget_are_enforced_by_the_check():
    problem = build()
    problem.club[[4, 9]] = problem.club[12]         # we own three of this club; a fourth is illegal
    result = solve(problem, freeze=True)
    bad = copy.deepcopy(result)
    bad.weeks[0].buy, bad.weeks[0].sell = [9], [8]
    bad.weeks[0].squad = sorted(set(bad.weeks[0].squad) - {8} | {9})
    bad.weeks[0].starters = [9 if j == 8 else j for j in bad.weeks[0].starters]
    bad.weeks[0].bench = [9 if j == 8 else j for j in bad.weeks[0].bench]
    assert any("4 players from" in i for i in legal.check(problem, bad))

    mean = build().mean
    mean[OWNED, 1] = 0.0
    problem = build(mean=mean, chips={"freehit": 17})
    result = solve(problem)
    incoming = next(j for j in result.weeks[1].squad if not problem.owned[j])
    problem.price[incoming] = 500
    assert any("over budget" in i for i in legal.check(problem, result))


def _xi_problem():
    problem = build(weeks=1, sims=3)
    points = np.zeros((25, 1, 3), dtype=np.int16)
    played = np.zeros((25, 1, 3), dtype=bool)
    points[OWNED], played[OWNED] = 2, True
    points[4, 0, 1], played[4, 0, 1] = 0, False     # draw 1: a defender misses out
    points[7, 0, 1], points[22, 0, 1] = 5, 9
    for j in (0, 13, 20):                           # draw 2: keeper, a midfielder and the captain miss out
        points[j, 0, 2], played[j, 0, 2] = 0, False
    points[1, 0, 2], points[22, 0, 2] = 4, 9
    problem.points, problem.played = points, played
    week = solve(problem, freeze=True).weeks[0]
    week.starters, week.bench = [0, 4, 5, 6, 12, 13, 14, 15, 16, 20, 21], [22, 7, 8, 1]
    week.captain, week.vice, week.hits = 20, 12, 0
    return problem, week


def test_rescoring_applies_substitutions_formation_rules_and_the_armband():
    problem, week = _xi_problem()
    # Draw 1: the forward on the bench cannot replace a defender (two would be
    # left), so the defender behind him comes on. Draw 2: the reserve keeper
    # plays, the forward replaces the midfielder, the defender the captain,
    # and the vice's points are doubled.
    assert rescore.week_points(problem, week, 0).tolist() == [24, 27, 33]
    week.chip = "3xc"
    assert rescore.week_points(problem, week, 0).tolist() == [26, 29, 35]
    week.chip, week.hits = "bboost", 1
    assert rescore.week_points(problem, week, 0).tolist() == [32 - 4, 40 - 4, 35 - 4]


def test_plans_share_draws_so_the_baseline_against_itself_is_a_tie():
    mean = build().mean
    mean[23] = 10.0
    problem = build(mean=mean)
    plans = plan.candidates(problem, [MODES["balanced"]], alternatives=2)
    results = plan.evaluate(problem, plans)
    assert results[0]["plan"].name == "roll"
    assert results[0]["simulated"]["gain"] == 0 and results[0]["simulated"]["better"] == 0.5
    assert all(r["issues"] == [] for r in results)
    best = plan.choose(results, [MODES["balanced"]])["balanced"]
    assert best["plan"].weeks[0].buy == [23] and best["simulated"]["gain"] > 0
    # The alternative must differ in its first-week purchases.
    assert len({frozenset(r["plan"].weeks[0].buy) for r in results[1:]}) == len(results) - 1


def test_a_state_saved_for_the_last_deadline_rolls_forward():
    state = {"for_gameweek": 14, "picks": [{"element": i, "position": i, "selling_price": 50} for i in range(1, 16)],
             "transfers": {"bank": 3, "limit": 2, "made": 0}, "available_chips": ["freehit", "3xc"]}
    start = start_from_state(state, 15)
    assert (start.free_transfers, start.bank, start.chips) == (3, 3, {"freehit": 19, "3xc": 19})
    assert start.notes
    assert start_from_state({**state, "transfers": {"bank": 0, "limit": 5, "made": 0}}, 15).free_transfers == 5
    assert start_from_state({**state, "for_gameweek": 15, "transfers": {"bank": 0, "limit": 2, "made": 1}},
                            15).free_transfers == 1
    with pytest.raises(ValueError, match="give the free transfers"):
        start_from_state({**state, "for_gameweek": 12}, 15)
    assert start_from_state({**state, "for_gameweek": 12}, 15, free_transfers=2, bank=0).free_transfers == 2


def test_ownership_tilt_chooses_players_but_not_the_armband():
    mean = build().mean
    mean[22], mean[20] = 6.0, 5.5
    problem = build(mean=mean)
    problem.ownership[22] = 100.0                    # the template pick
    result = solve(problem, tilt=1.0, freeze=True)
    assert all(w.captain == 22 for w in result.weeks)
    assert legal.check(problem, result) == []


def test_fixed_first_permanent_squad_with_a_free_hit():
    problem = build(chips={"freehit": 17})
    owned = set(problem.start.squad)
    moved = (owned - {120}) | {123}
    assert solve(problem, first_squad=moved, pinned={"freehit": 15}) is None
    transfer = solve(problem, first_squad=moved, pinned={"freehit": 16})
    assert not legal.check(problem, transfer)
    assert set(problem.player_id[transfer.weeks[0].squad]) == moved
    assert transfer.weeks[1].chip == "freehit" and not transfer.weeks[1].buy
    roll = solve(problem, first_squad=owned, pinned={"freehit": 16})
    assert roll.weeks[1].free_transfers == transfer.weeks[1].free_transfers + 1
