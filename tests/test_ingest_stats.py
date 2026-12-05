"""Event aggregates must preserve doubles and distinguish absent xG from zero."""

from unittest.mock import MagicMock

import pandas as pd
import pytest

from fpl_nexus.ingest.historical import (
    HISTORICAL_COLUMNS,
    aggregate_gameweeks,
    ingest_player_gameweek_stats_historical,
)
from fpl_nexus.ingest.live import ingest_player_gameweek_stats
from fpl_nexus.ingest.stats import ADDITIVE_STATS, COLUMNS, UNDERLYING_STATS


def named(row: tuple, columns=COLUMNS) -> dict:
    return dict(zip(columns, row, strict=True))


def archive_row(fixture, points, **changes):
    row = {name: 0 for name in ADDITIVE_STATS}
    row.update(
        element=1,
        GW=8,
        fixture=fixture,
        total_points=points,
        minutes=90,
        opponent_team=2,
        was_home=True,
        value=50,
        selected=100,
        transfers_in=10,
        transfers_out=2,
        expected_goals="0.25",
        expected_assists="0.15",
    )
    return {**row, **changes}


def test_historical_double_sums_both_matches_and_preserves_latest_snapshot():
    rows = aggregate_gameweeks(
        pd.DataFrame(
            [
                archive_row(1, 6),
                archive_row(2, 9, value=51),
            ]
        )
    )
    assert len(rows) == 1
    assert rows[0].total_points == 15 and rows[0].minutes == 180
    assert rows[0].fixture_count == 2 and rows[0].value == 51
    assert rows[0].expected_goals == pytest.approx(0.5)
    assert rows[0].fixture is None and rows[0].opponent_team is None


def test_duplicate_archive_match_is_not_counted_twice():
    row = archive_row(1, 6)
    result = aggregate_gameweeks(pd.DataFrame([row, row]))[0]
    assert result.total_points == 6 and result.fixture_count == 1


def test_archive_without_xg_keeps_it_unknown():
    frame = pd.DataFrame([archive_row(1, 6)]).drop(
        columns=["expected_goals", "expected_assists"]
    )
    result = aggregate_gameweeks(frame)[0]
    assert result.expected_goals is None and result.expected_assists is None


def test_historical_ingest_upserts_one_row_per_double():
    conn = MagicMock()
    ingest_player_gameweek_stats_historical(
        conn,
        "2026-27",
        pd.DataFrame(
            [
                archive_row(1, 6),
                archive_row(2, 9),
            ]
        ),
        pd.DataFrame([{"id": 1, "code": 100, "team": 1}]),
    )
    sql, rows = conn.cursor.return_value.executemany.call_args.args
    assert len(rows) == 1 and len(rows[0]) == sql.split("ON CONFLICT")[0].count("%s")
    row = named(rows[0], HISTORICAL_COLUMNS)
    assert row["minutes"] == 180 and row["total_points"] == 15
    assert row["fixture_count"] == 2
    # This archive season has no defensive data: unknown, not zero.
    assert all(row[name] is None for name in UNDERLYING_STATS)
    assert row["fpl_xp"] is None


@pytest.mark.parametrize("has_xg", [False, True])
def test_live_ingest_preserves_double_totals_and_optional_xg(has_xg):
    conn, client = MagicMock(), MagicMock()
    bootstrap = {
        "elements": [
            {
                "id": 1,
                "code": 100,
                "team": 1,
                "selected_by_percent": "20",
                "now_cost": 50,
            }
        ],
        "events": [{"id": 8, "finished": True, "is_current": False}],
    }
    fixtures = [
        {"id": fixture, "event": 8, "team_h": 1, "team_a": 2} for fixture in (1, 2)
    ]
    stats = {name: 0 for name in ADDITIVE_STATS if not name.startswith("expected_")}
    stats.update(minutes=180, total_points=15)
    if has_xg:
        stats.update(expected_goals="0.5", expected_assists="0.3")
    client.event_live.return_value = {
        "elements": [
            {"id": 1, "stats": stats, "explain": [{"fixture": 1}, {"fixture": 2}]}
        ]
    }
    ingest_player_gameweek_stats(conn, "2026-27", client, bootstrap, fixtures)
    sql, rows = conn.cursor.return_value.executemany.call_args.args
    assert len(rows) == 1 and len(rows[0]) == sql.split("ON CONFLICT")[0].count("%s")
    row = named(rows[0])
    assert row["minutes"] == 180 and row["total_points"] == 15
    assert row["fixture_id"] is None and row["fixture_count"] == 2
    assert row["expected_goals"] == ("0.5" if has_xg else None)
    assert row["value"] == 50 and row["selected"] == 20.0


def test_archive_defensive_stats_are_summed_across_a_double():
    extra = {"starts": 1, "defensive_contribution": 11, "tackles": 3, "xP": "2.5"}
    rows = aggregate_gameweeks(
        pd.DataFrame([archive_row(1, 6, **extra), archive_row(2, 9, **extra)])
    )
    assert rows[0].starts == 2 and rows[0].defensive_contribution == 22
    assert rows[0].tackles == 6 and rows[0].xP == pytest.approx(5.0)
    assert rows[0].recoveries is None  # column absent from this archive


def test_historical_ingest_keeps_defensive_stats_and_fpl_xp():
    conn = MagicMock()
    extra = {
        "starts": 1, "expected_goals_conceded": "1.2", "defensive_contribution": 12,
        "clearances_blocks_interceptions": 8, "recoveries": 3, "tackles": 1, "xP": "3.1",
    }
    ingest_player_gameweek_stats_historical(
        conn,
        "2025-26",
        pd.DataFrame([archive_row(1, 6, **extra)]),
        pd.DataFrame([{"id": 1, "code": 100, "team": 1}]),
    )
    _, rows = conn.cursor.return_value.executemany.call_args.args
    row = named(rows[0], HISTORICAL_COLUMNS)
    assert row["defensive_contribution"] == 12 and row["starts"] == 1
    assert row["expected_goals_conceded"] == pytest.approx(1.2)
    assert row["fpl_xp"] == pytest.approx(3.1)


def test_live_ingest_stores_underlying_stats():
    conn, client = MagicMock(), MagicMock()
    bootstrap = {
        "elements": [{"id": 1, "code": 100, "team": 1, "selected_by_percent": "5", "now_cost": 45}],
        "events": [{"id": 8, "finished": True, "is_current": False}],
    }
    fixtures = [{"id": 1, "event": 8, "team_h": 1, "team_a": 2}]
    stats = {name: 0 for name in ADDITIVE_STATS if not name.startswith("expected_")}
    stats.update(
        minutes=90, starts=1, expected_goals_conceded="0.80", defensive_contribution=14,
        clearances_blocks_interceptions=10, recoveries=2, tackles=2,
    )
    client.event_live.return_value = {
        "elements": [{"id": 1, "stats": stats, "explain": [{"fixture": 1}]}]
    }
    ingest_player_gameweek_stats(conn, "2026-27", client, bootstrap, fixtures)
    sql, rows = conn.cursor.return_value.executemany.call_args.args
    row = named(rows[0])
    assert row["defensive_contribution"] == 14 and row["starts"] == 1
    assert row["expected_goals_conceded"] == "0.80" and row["was_home"] is True
    # The live ingest keeps the first price captured after the deadline.
    assert "value = COALESCE(player_gameweek_stats.value, EXCLUDED.value)" in sql
    assert "defensive_contribution = EXCLUDED.defensive_contribution" in sql


def test_stats_not_yet_published_are_unknown_not_zero():
    # 2022-23 GW1-15: FPL had not started expected stats; the archive says 0.
    frame = pd.DataFrame(
        [
            archive_row(1, 6, GW=3, expected_goals="0", expected_assists="0", starts=0),
            {**archive_row(2, 2, GW=3, expected_goals="0", expected_assists="0", starts=0), "element": 2},
            archive_row(3, 5, GW=16, expected_goals="0.4", expected_assists="0", starts=1),
            {**archive_row(4, 1, GW=16, expected_goals="0", expected_assists="0.2", starts=0), "element": 2},
        ]
    )
    rows = {(r.element, r.GW): r for r in aggregate_gameweeks(frame)}
    early = rows[(1, 3)]
    assert early.expected_goals is None and early.expected_assists is None and early.starts is None
    # Once recorded, a genuine zero for one player stays zero.
    assert rows[(2, 16)].expected_goals == 0 and rows[(2, 16)].starts == 0
    assert rows[(1, 16)].expected_goals == pytest.approx(0.4)
