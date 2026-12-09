"""Player snapshots: a row only when a tracked field changes."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from fpl_nexus.evaluate import forecast_runs, ledger
from fpl_nexus.ingest import snapshots
from fpl_nexus.models import prices


def element(code=1, **changes):
    base = {"code": code, "id": code + 100, "status": "a", "news": "", "news_added": None,
            "chance_of_playing_this_round": None, "chance_of_playing_next_round": None,
            "penalties_order": 1, "corners_and_indirect_freekicks_order": None,
            "direct_freekicks_order": 2, "now_cost": 145, "selected_by_percent": "61.3"}
    return {**base, **changes}


def test_rows_carry_every_tracked_field_and_ownership_as_a_number():
    rows = snapshots.snapshot_rows({"elements": [element()]})
    assert rows[0]["player_code"] == 1 and rows[0]["player_id"] == 101
    assert rows[0]["penalties_order"] == 1 and rows[0]["selected_by_percent"] == 61.3
    assert set(snapshots.TRACKED) <= set(rows[0])


def test_only_changed_players_are_recorded():
    first = snapshots.snapshot_rows({"elements": [element(1), element(2)]})
    latest = {row["player_code"]: {n: row[n] for n in snapshots.TRACKED} for row in first}
    # Ownership moves every hour; that alone must not create a row.
    same = snapshots.snapshot_rows({"elements": [element(1, selected_by_percent="70.0"), element(2)]})
    assert snapshots.changed(same, latest) == []
    injured = snapshots.snapshot_rows({"elements": [
        element(1, status="d", news="Knock - 75% chance of playing", chance_of_playing_next_round=75,
                news_added="2026-12-05T10:00:00Z"),
        element(2, penalties_order=None),
        element(3)]})
    assert [row["player_code"] for row in snapshots.changed(injured, latest)] == [1, 2, 3]


def test_news_time_compares_equal_across_string_and_datetime():
    stored = {1: {**{n: None for n in snapshots.TRACKED}, "status": "d", "news": "Knock",
                  "news_added": datetime(2026, 12, 5, 10, tzinfo=UTC), "penalties_order": 1,
                  "direct_freekicks_order": 2, "now_cost": 145}}
    rows = snapshots.snapshot_rows({"elements": [element(1, status="d", news="Knock",
                                                         news_added="2026-12-05T10:00:00Z")]})
    assert snapshots.changed(rows, stored) == []


def test_transfer_flow_keeps_the_biggest_movers_either_way():
    from fpl_nexus.ingest.snapshots import transfer_rows

    elements = [{"code": i, "transfers_in_event": t_in, "transfers_out_event": t_out, "now_cost": 50,
                 "selected_by_percent": "1.0", "cost_change_event": 0}
                for i, (t_in, t_out) in enumerate([(10, 0), (0, 500), (300, 0), (5, 5)])]
    rows = transfer_rows({"elements": elements}, limit=2)
    assert [r["player_code"] for r in rows] == [1, 2]


def test_transfer_flow_keeps_every_player_by_default():
    from fpl_nexus.ingest.snapshots import transfer_rows

    elements = [{"code": c, "transfers_in_event": c, "transfers_out_event": 0, "now_cost": 50,
                 "selected_by_percent": "1.0", "cost_change_event": 0} for c in range(1, 401)]
    rows = transfer_rows({"elements": elements})
    assert len(rows) == 400                                # no sample of the biggest movers (audit V11)
    assert rows[0]["player_code"] == 400


def test_deadline_capture_records_the_completed_official_read(monkeypatch):
    due = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)
    before, observed = due - timedelta(minutes=40), due - timedelta(minutes=39)
    monkeypatch.setattr(ledger, "open_deadline", lambda *_: (15, due))
    monkeypatch.setattr(prices, "endpoint", lambda *_: None)
    rows = {"events": [{"id": 15, "is_next": True, "deadline_time": due.isoformat()}],
            "elements": [element(1), element(2)]}
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = (True,)
    client = Mock()
    client.bootstrap_static.return_value = rows
    record = Mock(return_value=2)
    monkeypatch.setattr(snapshots, "record_transfers", record)
    assert snapshots.capture_deadline_transfers(conn, client, "2026-27", Mock(side_effect=[before, observed]))[0]
    record.assert_called_once_with(conn, "2026-27", rows, observed)


def test_deadline_capture_skips_stale_reads_and_reuses_recent_complete_batches(monkeypatch):
    due = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)
    before = due - timedelta(minutes=1)
    monkeypatch.setattr(ledger, "open_deadline", lambda *_: (15, due))
    endpoint = Mock(return_value=None)
    monkeypatch.setattr(prices, "endpoint", endpoint)
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = (True,)
    client = Mock()
    client.bootstrap_static.return_value = {
        "events": [{"id": 15, "is_next": True, "deadline_time": due.isoformat()}], "elements": [element()]
    }
    record = Mock()
    monkeypatch.setattr(snapshots, "record_transfers", record)
    assert not snapshots.capture_deadline_transfers(conn, client, "2026-27", lambda: due - timedelta(hours=3))[0]
    client.bootstrap_static.assert_not_called()
    assert not snapshots.capture_deadline_transfers(conn, client, "2026-27", Mock(side_effect=[before, due]))[0]
    client.bootstrap_static.assert_called_once()
    endpoint.return_value = (before, {1: 145})
    assert snapshots.capture_deadline_transfers(conn, client, "2026-27", lambda: before)[0]
    client.bootstrap_static.assert_called_once()
    record.assert_not_called()


def test_official_price_progress_archives_the_raw_evening_snapshot(monkeypatch):
    observed = datetime(2026, 12, 9, 20, 30, tzinfo=UTC)
    due = (15, datetime(2026, 12, 12, 13, 30, tzinfo=UTC))
    projections = [{"offset": 0, "projected_percent": "105.1", "likelihood": 2}]
    bootstrap = {"elements": [element(4, price_change_percent="92.1", price_change_hourly_rate=4,
                                      price_change_projections=projections, price_change_calibrating=False),
                              element(2)]}
    write = Mock(return_value="archive")
    monkeypatch.setattr(forecast_runs, "append", write)
    conn = Mock()
    assert snapshots.record_price_progress(conn, "2026-27", due, bootstrap, observed) == 1
    assert write.call_args.args == (
        conn, "2026-27", snapshots.OFFICIAL_PRICE_SOURCE, due, [15], [[4, 145, "92.1", 4, projections, None, False]]
    )
    assert write.call_args.kwargs["input_details"] == {"price_update_uk": "2026-12-10T00:00:00+00:00"}
    assert write.call_args.kwargs["information_cutoff"] == observed
