"""FPL Nexus phase 5: the backtest's replay follows FPL's rules and the promotion rule is applied as written."""

import numpy as np
import pandas as pd
import pytest

from fpl_nexus.advisor.optimizer import CLUB_LIMIT, SQUAD_SHAPE
from fpl_nexus.evaluate import backtest
from fpl_nexus.evaluate.backtest import (
    captaincy,
    paired_interval,
    pick_lineup,
    promotion,
    replay,
    selling_price,
    week_points,
)

SHAPE = ["GKP"] * 4 + ["DEF"] * 10 + ["MID"] * 10 + ["FWD"] * 6


def table(weeks=4, seed=0, drop=None, steady=False) -> pd.DataFrame:
    """30 players on 10 clubs with random points.

    Forecasts are random each week, or fixed per player with `steady`;
    `drop` = (code, from_week) makes a player leave the league.
    """
    rng = np.random.default_rng(seed)
    fixed = rng.uniform(1, 6, len(SHAPE))
    records = []
    for gameweek in range(1, weeks + 1):
        for i, position in enumerate(SHAPE):
            code = 100 + i
            if drop and code == drop[0] and gameweek >= drop[1]:
                continue
            forecast = float(fixed[i]) if steady else float(rng.uniform(1, 6))
            minutes = int(rng.choice([0, 90], p=[0.15, 0.85]))
            records.append({
                "player_code": code, "gameweek": gameweek, "position": position, "team_id": i % 10 + 1,
                "value": 45 + (i * 7) % 20 + gameweek, "total_points": int(rng.integers(0, 12)) if minutes else 0,
                "minutes": minutes, "fixture_count": 1, "minutes_3": 90.0 if gameweek > 1 else np.nan,
                "minutes_5": 90.0, "target_points": 0.0, "nexus": forecast, "learned": forecast + 0.3,
                "core": True,
            })
    return pd.DataFrame(records)


def test_selling_price_keeps_half_of_a_rise_and_all_of_a_fall():
    assert selling_price(50, 53) == 51
    assert selling_price(50, 54) == 52
    assert selling_price(50, 50) == 50
    assert selling_price(50, 47) == 47


def squad_positions():
    position = {}
    for code, pos in enumerate(["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3):
        position[code] = pos
    return position


def test_lineup_is_the_best_legal_xi_with_captain_and_vice_on_top():
    position = squad_positions()
    forecast = {code: float(code) for code in position}   # forwards highest, keepers lowest
    lineup = pick_lineup(list(position), position, forecast)
    starters = lineup["starters"]
    # 3-4-3 (92) beats 3-5-2 and 4-3-3 (87 each).
    assert sorted(starters) == [1, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14]
    assert backtest.legal_formation(starters, position)
    assert lineup["captain"] == 14 and lineup["vice"] == 13
    assert lineup["keeper"] == 0
    assert lineup["bench"] == [7, 3, 2]


def test_substitutes_keep_the_formation_and_the_vice_takes_the_armband():
    position = squad_positions()
    lineup = {"starters": [1, 2, 3, 4, 7, 8, 9, 10, 12, 13, 14], "bench": [11, 5, 6], "keeper": 0,
              "captain": 14, "vice": 13}
    points = {code: 2 for code in position} | {13: 10, 11: 7, 5: 3, 0: 6}
    minutes = {code: 90 for code in position} | {14: 0, 2: 0, 1: 0}
    total, armband, starters = week_points(lineup, position, points, minutes)
    # Keeper 1 did not play: only reserve keeper 0 may replace him. Defender 2 did not play
    # with three defenders: midfielder 11 cannot replace him, defender 5 does. Forward 14
    # did not play: midfielder 11 replaces him (two forwards remain).
    assert 0 in starters and 1 not in starters
    assert 5 in starters and 2 not in starters
    assert 11 in starters and 14 not in starters
    assert armband == 13
    assert total == sum(points[c] for c in starters) + points[13]


def test_no_armband_when_captain_and_vice_both_miss_out():
    position = squad_positions()
    lineup = {"starters": [1, 2, 3, 4, 7, 8, 9, 10, 12, 13, 14], "bench": [11, 5, 6], "keeper": 0,
              "captain": 14, "vice": 13}
    points = {code: 2 for code in position}
    minutes = {code: 90 for code in position} | {14: 0, 13: 0}
    total, armband, _ = week_points(lineup, position, points, minutes)
    assert armband is None
    assert total == 22


def check_legal(log_week, frame):
    week = frame[frame["gameweek"] == log_week["gameweek"]]
    info = frame.drop_duplicates("player_code", keep="last").set_index("player_code")
    squad = log_week["squad"]
    assert len(squad) == 15
    counts = info.loc[squad, "position"].value_counts().to_dict()
    assert counts == SQUAD_SHAPE
    clubs = week.set_index("player_code").reindex(squad)["team_id"].dropna().value_counts()
    assert (clubs <= CLUB_LIMIT).all()
    assert log_week["bank"] >= 0


def test_replay_stays_legal_and_banks_at_most_five_transfers():
    frame = table(weeks=8)
    result = replay(frame, "nexus")
    free = 0
    for i, week in enumerate(result["weeks"]):
        check_legal(week, frame)
        if i:
            free = min(free + 1, 5)
            assert week["transfers"] <= free
            free -= week["transfers"]
            assert week["free_after"] == free <= 5
    assert result["points"] == sum(w["points"] for w in result["weeks"])
    assert result["transfers_made"] == sum(w["transfers"] for w in result["weeks"])


def test_replay_without_transfers_keeps_the_opening_squad():
    frame = table(weeks=5)
    kept = replay(frame, "learned", transfers=False)
    moved = replay(frame, "learned")
    assert all(w["squad"] == kept["weeks"][0]["squad"] for w in kept["weeks"])
    assert kept["weeks"][0]["squad"] == moved["weeks"][0]["squad"]
    assert kept["transfers_made"] == 0


def test_replay_scores_lineups_from_the_source_forecast():
    frame = table(weeks=3)
    result = replay(frame, "nexus", transfers=False)
    for week in result["weeks"]:
        rows = frame[frame["gameweek"] == week["gameweek"]].set_index("player_code")
        position = rows["position"].to_dict()
        lineup = pick_lineup(week["squad"], position, (rows["nexus"] * rows["fixture_count"]).to_dict())
        expected, _, _ = week_points(lineup, position, rows["total_points"].to_dict(), rows["minutes"].to_dict())
        assert week["points"] == expected and week["captain"] == lineup["captain"]


def test_a_player_who_leaves_the_league_is_sold_at_his_last_price(monkeypatch):
    from fpl_nexus.advisor import optimizer

    gone = replay(table(weeks=1, steady=True), "nexus")["weeks"][0]["captain"]
    frame = table(weeks=3, steady=True, drop=(gone, 3))
    real = optimizer.solve_squad

    def sell_him_in_gw3(squad, pool, weeks, bank, max_new, *args, **kwargs):
        if weeks != [3]:
            return real(squad, pool, weeks, bank, max_new, *args, **kwargs)
        leaving = next(p for p in squad if p["player_id"] == gone)
        assert leaving["performance"]["predicted_points"][3] == 0.0
        incoming = min((p for p in pool if p["position"] == leaving["position"]),
                       key=lambda p: (p["now_cost"], p["player_id"]))
        return [p for p in squad if p["player_id"] != gone] + [incoming]

    monkeypatch.setattr(optimizer, "solve_squad", sell_him_in_gw3)
    result = replay(frame, "nexus")
    for week in result["weeks"]:
        check_legal(week, frame)
    before, after = result["weeks"][1], result["weeks"][2]
    rows = frame.set_index(["player_code", "gameweek"])["value"]
    incoming = (set(after["squad"]) - set(before["squad"])).pop()
    assert gone not in after["squad"] and after["transfers"] == 1
    # Bought at his GW1 price; his last price is GW2's, since he has no GW3 row.
    assert after["bank"] == before["bank"] + selling_price(rows[gone, 1], rows[gone, 2]) - rows[incoming, 3]


def test_a_player_who_left_stays_while_he_costs_only_a_bench_spot():
    """The advisor's retain bonus (0.5) outweighs a bench gain (0.1 x forecast) in a one-week replay."""
    gone = replay(table(weeks=1, steady=True), "nexus")["weeks"][0]["captain"]
    frame = table(weeks=4, steady=True, drop=(gone, 3))
    result = replay(frame, "nexus")
    for week in result["weeks"]:
        check_legal(week, frame)
    assert result["weeks"][2]["captain"] != gone
    assert all(gone in week["squad"] for week in result["weeks"])


def test_captaincy_counts_doubles_and_breaks_ties_by_code():
    frame = pd.DataFrame({
        "player_code": [1, 2, 3, 1, 2, 3], "gameweek": [1, 1, 1, 2, 2, 2],
        "minutes_5": [90] * 6, "fixture_count": [1, 2, 1, 1, 1, 1],
        "total_points": [10, 4, 2, 3, 8, 8],
        "learned": [5.0, 3.0, 1.0, 4.0, 4.0, 1.0], "nexus": [3.0, 3.0, 1.0, 1.0, 1.0, 6.0],
    })
    result = captaincy(frame, ["learned", "nexus"])
    # GW1: player 2's double (3 x 2 = 6) tops both forecasts: 4 points each.
    # GW2: learned ties 1 and 2 at 4.0 and takes the lower code (3 points); nexus picks 3 (8 points).
    assert result["learned"]["mean"] == pytest.approx((4 + 3) / 2)
    assert result["nexus"]["mean"] == pytest.approx((4 + 8) / 2)
    assert result["best_possible"] == pytest.approx((10 + 8) / 2)


def test_paired_interval_brackets_a_constant_difference():
    assert paired_interval([2.0, 2.0, 2.0]) == [2.0, 2.0]
    low, high = paired_interval([1.0, -1.0, 3.0, 0.5], scale=4)
    assert low < high
    assert paired_interval([1.0]) is None


def season(mae_nexus, mae_learned, mae_blend):
    return {"accuracy": {"nexus": {"all": {"mae": mae_nexus}}, "learned": {"all": {"mae": mae_learned}},
                         "blend": {"all": {"mae": mae_blend}}}}


def pooled(replay_points, top_five):
    return {"replay_points": replay_points, "ranking": {s: {"return": v} for s, v in top_five.items()}}


def test_promotion_needs_all_three_conditions():
    seasons = {"a": season(1.0, 1.0, 0.99), "b": season(1.02, 1.0, 0.99)}
    # Nexus has more replay points and a better top five, but is 0.02 worse on error in one season.
    decision = promotion(seasons, pooled({"nexus": 2100, "learned": 2000, "blend": 1990},
                                         {"nexus": 4.5, "learned": 4.4, "blend": 4.45}))
    assert decision["checks"]["nexus"] == {"replay_points": True, "top_five": True, "error": False}
    assert decision["checks"]["blend"]["replay_points"] is False
    assert decision["switch"] is False and decision["advises"] == "learned"


def test_promotion_picks_the_qualified_candidate_with_more_replay_points():
    seasons = {"a": season(1.005, 1.0, 0.99), "b": season(1.0, 1.0, 0.99)}
    decision = promotion(seasons, pooled({"nexus": 2050, "learned": 2000, "blend": 2080},
                                         {"nexus": 4.4, "learned": 4.4, "blend": 4.5}))
    assert all(decision["checks"]["nexus"].values()) and all(decision["checks"]["blend"].values())
    assert decision["switch"] is True and decision["advises"] == "blend"


def test_season_table_uses_last_season_before_a_first_match_and_flags_shared_rows():
    data = {
        "rows": [{"player_code": 1, "gameweek": 1, "position": "MID", "team_id": 1, "value": 60,
                  "total_points": 5, "minutes": 90, "fixture_count": 1},
                 {"player_code": 2, "gameweek": 1, "position": "DEF", "team_id": 2, "value": 45,
                  "total_points": 0, "minutes": 0, "fixture_count": 0}],
        "examples": [{"player_code": 1, "gameweek": 1, "points_5": float("nan"), "points_season": float("nan"),
                      "prev_points_per_fixture": 4.2, "minutes_3": float("nan"), "minutes_5": float("nan"),
                      "target_points": 5.0, "target_60": 1.0}],
    }
    nexus = pd.DataFrame({"player_code": [1], "gameweek": [1], "nexus": [4.0], "p60_nexus": [0.8]})
    learned = pd.DataFrame({"player_code": [1], "gameweek": [1], "learned": [5.0], "p60_learned": [0.7]})
    frame = backtest.season_table(data, nexus, learned).set_index("player_code")
    assert frame.loc[1, "form"] == 4.2 and frame.loc[1, "season"] == 4.2
    assert frame.loc[1, "blend"] == 4.5
    assert bool(frame.loc[1, "core"]) and not bool(frame.loc[2, "core"])
    duplicated = pd.concat([nexus, nexus])
    with pytest.raises(ValueError):
        backtest.season_table(data, duplicated, learned)
