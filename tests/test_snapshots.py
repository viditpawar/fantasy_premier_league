"""Player snapshots: a row only when a tracked field changes."""

from datetime import UTC, datetime

from fpl_nexus.ingest import snapshots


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
