"""The prediction ledger keeps pre-deadline forecasts and scores them fairly."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from fpl_nexus.evaluate import ledger


def test_rows_drop_gameweeks_before_the_deadline_and_keep_availability():
    rows = ledger.ledger_rows(
        "2026-27", 15, "learned",
        {100: {14: 9.0, 15: 4.123456, 16: 3.0}},
        p60={100: {15: 0.91}},
        availability={100: 0.75},
    )
    assert [row[3] for row in rows] == [15, 16]
    assert rows[0] == ("2026-27", 15, "learned", 15, 100, 4.1235, 0.91, 0.75)
    assert rows[1][6] is None  # no playing-time chance for that week
    assert rows[1][7] is None  # the scalar next-round flag has no information about GW16


def test_forecast_availability_distinguishes_a_doubt_from_a_confirmed_absence():
    conn = MagicMock()
    fixtures = [(15, 1, 2, "2026-12-12"), (16, 2, 1, "2026-12-19"), (16, 1, 3, "2026-12-22")]
    players = [(10, "d", 50, "Knock - 50% chance of playing", 1),
               (20, "s", 0, "Suspended until 20 Dec", 1),
               (30, "i", 0, "Unknown return date", 2),
               (40, "d", 25, "", 3)]
    conn.execute.return_value.fetchall.side_effect = [fixtures, players]
    availability = ledger.forecast_availability(conn, "2026-27", 15, 16)
    assert availability == {
        10: {15: 0.5, 16: 1.0},
        20: {15: 0.0, 16: 0.5},  # back for the second fixture only
        30: {15: 0.0, 16: 0.0},
        40: {15: 0.25, 16: 1.0},  # the club's blank cannot extend a doubt
    }


def test_rows_reject_non_finite_predictions():
    with pytest.raises(ValueError):
        ledger.ledger_rows("2026-27", 15, "learned", {100: {15: float("nan")}})


def _conn_with_deadline(deadline_gw, deadline_time):
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (deadline_gw, deadline_time)
    return conn


def test_record_writes_nothing_after_the_deadline():
    conn = _conn_with_deadline(15, datetime.now(UTC) - timedelta(minutes=1))
    result = ledger.record(conn, "2026-27", "learned", {100: {15: 4.0}})
    assert result["recorded"] == 0
    conn.cursor.return_value.executemany.assert_not_called()


def test_record_replaces_the_source_forecast_for_the_open_deadline():
    conn = _conn_with_deadline(15, datetime.now(UTC) + timedelta(days=1))
    result = ledger.record(
        conn, "2026-27", "learned", {100: {15: 4.0, 16: 3.5}}, model_version="v", gate_passed=True
    )
    assert result["recorded"] == 2 and result["deadline_gw"] == 15 and result["forecast_run_id"]
    statements = [call.args[0] for call in conn.execute.call_args_list]
    assert any("delete from ledger_runs" in sql for sql in statements)
    _, rows = conn.cursor.return_value.executemany.call_args.args
    assert {row[3] for row in rows} == {15, 16}


def test_fpl_expected_points_need_matching_next_event():
    conn = _conn_with_deadline(15, datetime.now(UTC) + timedelta(days=1))
    bootstrap = {
        "events": [{"id": 16, "is_next": True}],
        "elements": [{"code": 100, "ep_next": "4.5"}],
    }
    assert ledger.record_fpl_expected_points(conn, "2026-27", bootstrap)["recorded"] == 0
    bootstrap["events"] = [{"id": 15, "is_next": True}]
    result = ledger.record_fpl_expected_points(conn, "2026-27", bootstrap)
    assert result["recorded"] == 1
    _, rows = conn.cursor.return_value.executemany.call_args.args
    assert rows == [("2026-27", 15, "fpl-ep", 15, 100, 4.5, None, None)]


def test_availability_scales_the_forecast():
    assert ledger.adjusted(6.0, 0.5) == 3.0
    assert ledger.adjusted(6.0, None) == 6.0


def _entry(code, position, predicted, actual, minutes=90):
    return {"code": code, "position": position, "predicted": predicted, "actual": actual, "minutes": minutes}


def test_metrics_measure_error_ranking_and_captain():
    entries = [
        _entry(1, 4, 8.0, 2.0),
        _entry(2, 4, 3.0, 13.0),
        _entry(3, 3, 5.0, 5.0),
        _entry(4, 2, 1.0, 0.0, minutes=0),
    ]
    result = ledger.metrics(entries, top_k=1)
    assert result["players"] == 4
    assert result["mae"] == pytest.approx((6 + 10 + 0 + 1) / 4, abs=1e-3)
    assert result["mae_played"] == pytest.approx(16 / 3, abs=1e-3)
    assert result["captain"] == {"player_code": 1, "player": None, "predicted": 8.0, "actual": 2.0}
    # Top predicted forward scored 2; the best forward scored 13.
    assert result["top_pick_points"] == pytest.approx((2 + 5 + 0) / 3, abs=1e-3)
    assert result["best_possible_points"] == pytest.approx((13 + 5 + 0) / 3, abs=1e-3)


def test_metrics_handle_an_empty_source():
    assert ledger.metrics([]) == {"players": 0}


def test_published_forecast_is_recorded_only_for_the_open_deadline():
    deadline = (15, datetime.now(UTC) + timedelta(days=1))

    def fake(run_from):
        conn = MagicMock()

        def execute(sql, params=None):
            result = MagicMock()
            if "from prediction_runs" in sql:
                result.fetchone.return_value = ("learned-hgb-v3", 13, True, run_from, deadline[1] - timedelta(days=1))
            elif "from gameweeks" in sql:
                result.fetchone.return_value = deadline
            elif "from player_predictions" in sql:
                result.__iter__.return_value = iter([(100, 15, 4.0, 0.9), (100, 16, 3.0, None)])
            elif "from players" in sql:
                result.fetchall.return_value = [(100, "d", 50, "Knock", 1)]
            elif "from forecast_runs" in sql:
                result.fetchone.return_value = None
            elif "returning id" in sql:
                result.fetchone.return_value = ("archive-id",)
            return result

        conn.execute.side_effect = execute
        return conn

    assert ledger.record_published(fake(16), "2026-27")["recorded"] == 0
    conn = fake(15)
    assert ledger.record_published(conn, "2026-27")["recorded"] == 2
    _, rows = conn.cursor.return_value.executemany.call_args.args
    assert rows[0] == ("2026-27", 15, "learned", 15, 100, 4.0, 0.9, 0.5)
    assert rows[1] == ("2026-27", 15, "learned", 16, 100, 3.0, None, 1.0)
