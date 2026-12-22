"""Decision scoring (audit V5): chips, hits, validity and the options a brief rejected."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources
from unittest.mock import MagicMock

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.evaluate import monitor, team_points

# Squad: 1-2 GKP, 3-7 DEF, 8-12 MID, 13-15 FWD. Starters 4-4-2; bench keeper 2, then 12 (MID), 7 (DEF), 15 (FWD).
POSITION = {i: "GKP" for i in (1, 2)} | {i: "DEF" for i in range(3, 8)} | {i: "MID" for i in range(8, 13)} \
    | {i: "FWD" for i in (13, 14, 15)}
STARTERS = [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14]
BENCH = [2, 12, 7, 15]
ALL = {i: 90 for i in POSITION}


def player(i):
    return {"player_id": i, "player": f"P{i}", "position": POSITION[i]}


def brief(chips=None, transfers=0, free=1, status="check", captain=13, vice=14, roll=None, alternatives=()):
    return {"status": status, "steps": {"champion": {
        "starters": [player(i) for i in STARTERS], "bench": [player(i) for i in BENCH],
        "captain": player(captain), "vice_captain": player(vice), "moves": [], "chips": chips or {},
        "transfers": transfers, "free_transfers": free, "roll": roll, "alternatives": list(alternatives)}}}


def test_bench_boost_counts_all_fifteen_without_substitutions():
    points = {i: 2 for i in POSITION} | {12: 9}
    out = monitor.score_brief(brief({"bench_boost": "x"}), points, ALL)
    assert out["recommended_points"] == 15 * 2 + 7 + 2           # all 15 (MID 12 scored 9), captain 13's 2 doubled
    assert out["autosubs"] == []
    assert out["chip_hindsight"]["bench_boost"]["bench_points"] == 2 + 9 + 2 + 2
    plain = monitor.score_brief(brief(), points, ALL)
    assert plain["recommended_points"] == 11 * 2 + 2
    assert plain["chip_hindsight"]["bench_boost"]["bench_points"] == 2 + 9 + 2 + 2


def test_triple_captain_and_vice_fallback():
    points = {i: 2 for i in POSITION} | {13: 0, 14: 8}
    minutes = ALL | {13: 0}                                      # captain does not play: vice 14 takes the armband
    out = monitor.score_brief(brief({"triple_captain": "x"}), points, minutes)
    assert out["armband"] == "P14"
    # 13 is replaced by the first reserve who keeps the XI legal (MID 12): nine 2s, the vice's 8, 12's 2,
    # and the vice's armband tripled (+16)
    assert out["recommended_points"] == 9 * 2 + 8 + 2 + 16
    assert out["chip_hindsight"]["triple_captain"]["extra_points"] == 8


def test_negative_captain_points_are_multiplied_too():
    points = {i: 2 for i in POSITION} | {13: -1}
    out = monitor.score_brief(brief(), points, ALL)
    assert out["recommended_points"] == 10 * 2 - 1 - 1


def test_several_absences_and_a_keeper_change():
    minutes = ALL | {1: 0, 3: 0, 13: 0, 14: 0}                  # keeper, a defender and both forwards out
    xi = team_points.autosub(STARTERS, BENCH, POSITION, minutes)
    assert xi[0] == 2                                            # only the reserve keeper replaces the keeper
    assert 15 in xi and sum(POSITION[i] == "FWD" for i in xi) == 1
    assert team_points.valid_xi([POSITION[i] for i in xi])
    one_minute = ALL | {13: 1}                                   # one minute counts as playing
    assert team_points.autosub(STARTERS, BENCH, POSITION, one_minute) == STARTERS


def test_blank_player_without_a_row_is_substituted():
    minutes = {i: m for i, m in ALL.items() if i != 13}          # no fixture: no row at all
    assert 13 not in team_points.autosub(STARTERS, BENCH, POSITION, minutes)


def test_hits_are_deducted_and_net_is_separate():
    points = {i: 2 for i in POSITION}
    out = monitor.score_brief(brief(transfers=3, free=1), points, ALL)
    assert out["recommended_hit_cost"] == 8
    assert out["recommended_net_points"] == out["recommended_points"] - 8
    unknown = monitor.score_brief(brief(transfers=2, free=None), points, ALL)
    assert unknown["recommended_hit_cost"] is None and unknown["recommended_net_points"] is None
    assert team_points.hit_cost(5, 1, chip="wildcard") == 0 and team_points.hit_cost(0, None) == 0


def test_blocked_briefs_and_squad_chips_are_not_scored():
    points = {i: 2 for i in POSITION}
    assert monitor.score_brief(brief(status="blocked"), points, ALL)["status"] == "unavailable"
    free_hit = monitor.score_brief(brief({"free_hit": "x"}), points, ALL)
    assert free_hit["status"] == "unavailable" and "free hit" in free_hit["reason"]


def test_roll_and_rejected_options_are_scored_on_actual_points():
    points = {i: 2 for i in POSITION} | {12: 10}
    roll = {"kind": "roll", "transfers": 0, "horizon_gain": 0.0, "next_gameweek_gain": 0.0, "moves": [],
            "starters": [1, 3, 4, 5, 6, 8, 9, 10, 12, 13, 14], "bench": [2, 11, 7, 15], "captain": 12, "vice": 13,
            "positions": {str(i): POSITION[i] for i in POSITION}}
    alternative = {**roll, "kind": "transfer", "transfers": 2, "horizon_gain": 3.1,
                   "moves": [{"player_out": "A", "player_in": "B"}], "captain": 13, "vice": 14}
    out = monitor.score_brief(brief(transfers=1, free=1, roll=roll, alternatives=[alternative]), points, ALL)
    options = {o["kind"]: o for o in out["options_before_deadline"]}
    assert options["roll"]["gross"] == 10 * 2 + 10 + 10 and options["roll"]["hit_cost"] == 0
    assert options["transfer"]["hit_cost"] == 4                    # 2 transfers with 1 free
    assert out["recommended_net_points"] == 11 * 2 + 2
    assert out["transfer_regret"] == options["roll"]["net"] - out["recommended_net_points"]


def test_captain_regret_is_within_the_fielded_xi():
    points = {i: 2 for i in POSITION} | {12: 12, 9: 7}           # 12 is on the bench; 9 is the best in the XI
    out = monitor.score_brief(brief(), points, ALL)
    assert out["captain_regret"] == 7 - 2 and out["best_captain_in_xi"] == "P9"
    assert out["best_captain"] == "P12"                          # hindsight over all 15


def test_matched_captain_preserves_vice_fallback_hits_and_chip_and_requires_a_starter():
    points = {i: 2 for i in POSITION} | {13: 0, 14: 8, 9: 5}
    minutes = ALL | {13: 0}
    option = {"kind": "roll", "starters": STARTERS, "bench": BENCH, "captain": 9, "vice": 14}
    value = brief({"triple_captain": "x"}, transfers=2, free=1, roll=option)
    out = monitor.score_brief(value, points, minutes, actual_captain=9)
    # P14 inherits the armband. Keep the hit for the plan and the same chip in both lineups.
    assert out["recommended_net_points"] == 9 * 2 + 5 + 3 * 8 - 4
    assert out["net_with_actual_captain"] == 9 * 2 + 3 * 5 + 8 - 4
    roll = out["options_before_deadline"][0]
    assert roll["net_with_actual_captain"] == roll["net"] == out["net_with_actual_captain"] + 4
    # P12 came on, but could not have been named captain on the bench. P13 never played.
    for player_id in (12, 13, 100):
        out = monitor.score_brief(value, points, minutes, actual_captain=player_id)
        assert out["net_with_actual_captain"] is None
        assert out["options_before_deadline"][0]["net_with_actual_captain"] is None


def test_autosub_and_bench_boost_reserves_cannot_be_named_captain_without_changing_the_xi():
    points = {i: 2 for i in POSITION} | {13: 0, 12: 11}
    for chips in ({}, {"bench_boost": "x"}):
        out = monitor.score_brief(brief(chips), points, ALL | {13: 0})
        assert out["best_captain"] == "P12"
        assert out["best_captain_in_xi"] != "P12" and out["captain_regret"] == 0


def test_hindsight_cannot_dodge_a_negative_auto_sub_or_suggest_unnecessary_changes():
    points = {i: 2 for i in POSITION} | {1: 0, 2: -2}
    out = team_points.best_xi(list(POSITION), POSITION, points, minutes=ALL | {1: 0}, preferred=tuple(STARTERS))
    assert out["points"] == 10 * 2 + 2 - 2
    assert set(out["xi"]) == set(STARTERS) - {1} | {2}


def manager_picks(starters=STARTERS, captain=14):
    roles = {name: role for role, name in monitor.POSITIONS.items()}
    return [(i, 2 if i == captain else int(i in starters), roles[POSITION[i]], f"P{i}") for i in POSITION]


def test_actual_lineup_separates_defender_and_captain_gains_and_checks_the_official_score():
    starters = [1, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14]
    points = dict(zip(starters, (1, 8, 3, 2, 3, 3, 3, 10, 2, 4, 6))) | {2: 0, 6: 6, 7: 4, 15: 2}
    picks = manager_picks(starters)
    out = monitor.actual_lineup(picks, points, ALL, 51)
    assert out["base_points"] == 45 and out["armband_bonus"] == 6
    assert out["hindsight_in"] == ["P6", "P7"] and out["hindsight_out"] == ["P5", "P12"]
    assert out["hindsight_base_points"] == 51
    assert out["hindsight_armband"] == "P11" and out["hindsight_armband_bonus"] == 10
    assert out["hindsight_points"] == 61
    assert monitor.actual_lineup(picks, points, ALL, 50)["status"] == "unavailable"
    assert monitor.actual_lineup(picks[:-1], points, ALL, 51)["status"] == "unavailable"


def test_review_keeps_conditional_results_separate_and_read_only(monkeypatch, capsys):
    monkeypatch.setattr("fpl_nexus.advisor.context.get_team_id", lambda conn: 1)
    roll = {"kind": "roll", "starters": STARTERS, "bench": BENCH, "captain": 14, "vice": 9}
    value = brief(roll=roll)
    value["steps"]["champion"].update(next_gameweek_gain=1.78, horizon_gain=9.66, horizon=4)
    conn = MagicMock()
    rows = [MagicMock() for _ in range(4)]
    rows[0].fetchall.return_value = [(20, DEADLINE, value, None, DEADLINE, True)]
    rows[1].fetchall.return_value = [(i, 6 if i == 14 else 2, 90) for i in POSITION]
    rows[2].fetchone.return_value = (32, 0)
    rows[3].fetchall.return_value = manager_picks()
    conn.execute.side_effect = rows
    result, = monitor.review_decisions(conn, "2099-00", 20)
    assert result["status"] == "unavailable" and "recommended_points" not in result
    assert result["actual_net_points"] == 32
    score = result["last_technically_valid"]["score"]
    assert score["recommended_net_points"] == 28 and score["net_with_actual_captain"] == 32
    assert all(call.args[0].strip().startswith("select") for call in conn.execute.call_args_list)
    conn.commit.assert_not_called()
    monitor.print_review(result)
    report = capsys.readouterr().out
    assert "Conditional brief (counterfactual only)" in report
    assert "+1.78 this week" in report and "+9.66 over 4 weeks" in report
    assert "-4 with the saved captains, +0 with P14 captaining both" in report
    assert "28 | 32 with P14 as captain" in report


@pytest.mark.parametrize(("season", "expected_ft"), [("2023-24", 1), ("2024-25", 2)])
def test_squad_chip_scores_without_hits_and_reports_the_season_specific_reversion(season, expected_ft):
    value = brief(chips={"free_hit": "select a temporary squad"}, transfers=8, free=2)
    value["season"] = season
    snapshot = [{"player_id": i, "position": POSITION[i]} for i in POSITION]
    value["steps"]["champion"]["chip_squad"] = {
        "kind": "free_hit", "playing_squad": snapshot, "original_squad": snapshot,
        "post_chip_squad": snapshot, "post_chip_bank": 7, "free_transfers_before": 2,
    }
    out = monitor.score_brief(value, {i: 2 for i in POSITION}, ALL)
    assert out["status"] == "scored" and out["recommended_net_points"] == 24
    assert out["recommended_hit_cost"] == 0
    assert out["chip_effect"]["next_free_transfers"] == expected_ft
    assert out["chip_effect"]["post_chip_bank"] == 7


# --- database ---------------------------------------------------------------------------------------------

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
DEADLINE = datetime(2099, 1, 9, 18, 30, tzinfo=UTC)


@pytest.fixture
def conn(monkeypatch):
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    monkeypatch.setattr("fpl_nexus.advisor.context.get_team_id", lambda conn: 1)
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        connection.execute("insert into gameweeks (season, id, name, deadline_time, finished) values "
                           "('2099-00', 20, 'GW20', %s, true), ('2099-00', 21, 'GW21', %s, true)",
                           (DEADLINE, DEADLINE + timedelta(days=7)))
        for gw in (20, 21):
            connection.cursor().executemany(
                "insert into player_gameweek_stats (season, player_code, player_id, gameweek, minutes, total_points) "
                "values ('2099-00', %s, %s, %s, 90, %s)", [(i, i, gw, 2) for i in POSITION])
        yield connection
        connection.rollback()


def save(conn, gameweek, when, value):
    import json

    conn.execute("insert into gameweek_briefs (season, gameweek, generated_at, status, headline, brief) "
                 "values ('2099-00', %s, %s, %s, 'h', %s)", (gameweek, when, value["status"], json.dumps(value)))


@needs_db
def test_a_blocked_final_brief_cannot_promote_an_earlier_valid_brief(conn):
    save(conn, 20, DEADLINE - timedelta(days=1), brief(captain=13))                 # valid, earlier
    save(conn, 20, DEADLINE - timedelta(hours=1), brief(status="blocked", captain=14))  # later but blocked
    save(conn, 20, DEADLINE + timedelta(hours=1), brief(captain=14))                # after the deadline: ignored
    save(conn, 21, DEADLINE + timedelta(days=6), brief(status="blocked"))           # only a blocked brief
    conn.commit = lambda: None                                   # score_decisions commits; keep the test isolated
    conn.execute("insert into managers (team_id) values (1) on conflict do nothing")
    conn.execute("insert into manager_gameweek_history (team_id, season, gameweek, points, total_points, "
                 "event_transfers_cost) values (1, '2099-00', 20, 60, 600, 4)")
    scored = {r["gameweek"]: r for r in monitor.score_decisions(conn, "2099-00")}
    assert scored[20]["status"] == "unavailable" and "captain" not in scored[20]
    assert [r["status"] for r in scored[20]["revisions"]] == ["blocked", "superseded"]
    assert scored[20]["last_technically_valid"]["score"]["captain"] == "P13"
    assert scored[20]["actual_net_points"] == 56 and scored[20]["actual_points"] == 60
    assert scored[21]["status"] == "unavailable"
    rows = dict(conn.execute("select gameweek, status from decision_scores where season = '2099-00'").fetchall())
    assert rows == {20: "unavailable", 21: "unavailable"}


def test_policy_review_scores_only_the_preselected_date_and_finalized_prefix():
    week = {"positions": POSITION, "starters": STARTERS, "bench": BENCH, "captain": 13, "vice": 14,
            "chip": None, "hits": 0}
    path = [dict(week, gameweek=gw) for gw in range(17, 21)]
    policy = {"confirmed": False, "selected_dates": {"roll": 19}, "scenarios": [
        {"free_hit": 18, "policy": "roll", "weeks": [dict(w, chip="3xc") for w in path]},
        {"free_hit": 19, "policy": "roll", "weeks": path}]}
    conn = MagicMock()
    conn.execute.return_value = [(gw, pid, 2, 90) for gw in (17, 19) for pid in POSITION]
    out = monitor.score_transfer_policy(conn, "2026-27", policy)
    assert "g.finished" in conn.execute.call_args.args[0]
    assert out["paths"]["roll"] == {"weekly_net": [24], "first_week": 24, "four_weeks": None}
