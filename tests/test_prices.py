import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import numpy as np
import pandas as pd
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.models import prices


def season_rows(values, code=1, season="2023-24", selected=1000.0, tin=None, tout=None, gameweeks=None):
    gameweeks = gameweeks or list(range(1, len(values) + 1))
    tin = tin or [0.0] * len(values)
    tout = tout or [0.0] * len(values)
    return pd.DataFrame({"season": season, "player_code": code, "gameweek": gameweeks, "value": values,
                         "selected": selected, "transfers_in": tin, "transfers_out": tout,
                         "minutes": 90.0, "points": [float(g) for g in gameweeks]})


def test_label_is_the_next_change_and_inputs_never_use_this_weeks_price():
    frame = pd.concat([season_rows([50, 50, 51, 51, 50]), season_rows([60] * 5, code=2, selected=14000.0)])
    out = prices.build(frame)
    one = out[out["player_code"] == 1].set_index("gameweek")
    assert list(one.index) == [2, 3, 4]                          # GW1 and the last week have no label
    assert one.loc[2, "label"] == prices.RISE                     # 50 -> 51
    assert one.loc[3, "label"] == prices.NONE and one.loc[4, "label"] == prices.FALL
    # GW3's recorded price (51) is after its deadline: the inputs only see GW2's price.
    assert one.loc[3, "price_prev"] == 50 and one.loc[3, "dprice_prev"] == 0
    assert one.loc[4, "price_prev"] == 51 and one.loc[4, "dprice_prev"] == 1
    assert one.loc[4, "dprice_season"] == 1
    assert one.loc[3, "points_last"] == 2.0 and one.loc[4, "points_4"] == 1 + 2 + 3


def test_shares_use_all_managers_from_total_ownership():
    frame = pd.concat([season_rows([50] * 3, selected=1000.0, tin=[0, 300, 0], tout=[0, 0, 150]),
                       season_rows([60] * 3, code=2, selected=14000.0)])
    out = prices.build(frame).set_index(["player_code", "gameweek"])
    managers = (1000 + 14000) / 15
    assert out.loc[(1, 2), "own_share"] == pytest.approx(1000 / managers)
    assert out.loc[(1, 2), "net_share"] == pytest.approx(300 / managers)
    assert out.loc[(1, 2), "net_owner"] == pytest.approx(0.3)


def test_blank_weeks_break_the_chain():
    frame = season_rows([50, 50, 51, 52], gameweeks=[1, 2, 4, 5])
    out = prices.build(frame).set_index("gameweek")
    assert list(out.index) == [4]                                 # GW2 -> GW4 is not consecutive
    assert np.isnan(out.loc[4, "price_prev"]) and out.loc[4, "label"] == prices.RISE


def test_calibration_error_and_rule():
    assert prices.calibration_error(np.array([0.1, 0.1, 0.9, 0.9]), np.array([0, 0, 1, 1.0])) == pytest.approx(0.1)
    good = {"log_loss": {"no_change": 0.3, "transfer_threshold": 0.25, "candidate": 0.2},
            "calibration": {"rise": 0.005, "fall": 0.01}}
    assert prices.rule({"a": good, "b": good})["passed"]
    worse = {**good, "log_loss": {"no_change": 0.3, "transfer_threshold": 0.19, "candidate": 0.2}}
    assert not prices.rule({"a": good, "b": worse})["passed"]
    loose = {**good, "calibration": {"rise": 0.03, "fall": 0.01}}
    assert not prices.rule({"a": good, "b": loose})["passed"]


def match(round_, kickoff, value, minutes=90, points=2, selected=500, tin=10, tout=5):
    return {"round": round_, "kickoff_time": kickoff, "value": value, "selected": selected, "transfers_in": tin,
            "transfers_out": tout, "minutes": minutes, "total_points": points}


def test_history_rows_keep_the_last_snapshot_and_sum_a_double():
    history = [match(2, "2026-08-23T14:00:00Z", 50), match(1, "2026-08-16T14:00:00Z", 50),
               match(2, "2026-08-27T19:00:00Z", 51, minutes=30, points=1, selected=700, tin=40)]
    rows = prices.history_rows("2026-27", 9, history)
    assert [r["gameweek"] for r in rows] == [1, 2]
    double = rows[1]
    assert double["value"] == 51 and double["selected"] == 700 and double["transfers_in"] == 40
    assert double["minutes"] == 120 and double["points"] == 3


def test_open_window_rows_are_inputs_only():
    element = {"code": 9, "selected_by_percent": "12.5", "transfers_in_event": 3000, "transfers_out_event": 1000}
    row = prices.open_window_rows("2026-27", 15, [element], managers=1_000_000)[0]
    assert row["gameweek"] == 15 and np.isnan(row["value"]) and row["selected"] == pytest.approx(125_000)
    frame = pd.DataFrame(prices.history_rows("2026-27", 9, [match(14, "2026-12-05T15:00:00Z", 55)]) + [row])
    out = prices.features(frame).set_index("gameweek")
    assert out.loc[15, "price_prev"] == 55 and np.isnan(out.loc[14, "change"])
    assert out.loc[15, "net_owner"] == pytest.approx(2000 / 125_000)


def test_open_window_ownership_uses_the_exact_count_not_the_rounded_percentage():
    element = {"code": 9, "selected_by_percent": "0.0", "transfers_in_event": 2, "transfers_out_event": 41}
    row = prices.open_window_rows("2026-27", 15, [element], managers=12_000_000, previous_selected={9: 5000.0})[0]
    assert row["selected"] == pytest.approx(5000 - 39)
    fallback = prices.open_window_rows("2026-27", 15, [element], managers=12_000_000)[0]
    assert fallback["selected"] == 0.0


@pytest.mark.skipif(not os.environ.get("FPL_TEST_DATABASE_URL"), reason="Isolated Postgres test URL not provided")
def test_price_outcomes_require_observed_snapshots_on_the_original_deadlines():
    url = os.environ["FPL_TEST_DATABASE_URL"]
    assert conninfo_to_dict(url)["dbname"].endswith("_test")
    with psycopg.connect(url) as conn:
        conn.execute(resources.files("fpl_nexus.db").joinpath("schema.sql").read_text(encoding="utf-8"))
        observed = datetime.now(UTC)
        start = (observed + timedelta(days=1)).replace(hour=12, minute=30, second=0, microsecond=0)
        end = start + timedelta(days=7)
        result = {"deadline": (8, start), "end_at": end, "observed": observed, "artifact": "backtest",
                  "training_data_fingerprint": "sha", "rows": [[101, 50, 0.1, 0.2, 0.7]], "features": [{"player_code": 101}]}
        first = prices.publish(conn, "2099-00", result)
        second = prices.publish(conn, "2099-00", result)
        assert first != second
        incomplete = prices.score(conn, "2099-00", end + timedelta(hours=1))
        assert all(row["status"] == "missing deadline observations" for row in incomplete)
        for week, deadline, cost in [(8, start, 50), (9, end, 51)]:
            taken = deadline - timedelta(minutes=20)
            recorded = taken + timedelta(seconds=1)
            conn.execute("insert into transfer_flow_batches values (%s,%s,%s,%s,%s,1)",
                         ("2099-00", taken, recorded, week, deadline))
            conn.execute("""insert into player_transfer_flow (season, taken_at, player_code, now_cost, transfers_in, transfers_out)
                            values (%s,%s,101,%s,0,0)""", ("2099-00", taken, cost))
        scores = prices.score(conn, "2099-00", end + timedelta(hours=1))
        assert {row["id"] for row in scores} == {first, second}
        assert all(row["coverage"] == 1 and row["log_loss"] == pytest.approx(-np.log(0.7)) for row in scores)
        assert conn.execute("select count(distinct actual_digest) from price_outcomes").fetchone() == (1,)
        conn.rollback()
