"""The prospective check judges nothing before ten ledger gameweeks are complete."""

from unittest.mock import MagicMock

import pandas as pd

from fpl_nexus.evaluate import prospective


def test_waits_for_ten_ledger_gameweeks():
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = [(15,), (16,), (17,)]
    result = prospective.check(conn, "2026-27")
    assert result["status"] == "waiting" and result["weeks_scored"] == 3


def test_ledger_forecasts_are_per_fixture_with_availability():
    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = [
        ("learned", 1, 15, 8.0, 0.5, 2),      # a double, half likely to play: 8 x 0.5 / 2 fixtures
        ("nexus", 1, 15, 3.0, None, 1),
    ]
    wide = prospective.ledger_frame(conn, "2026-27", [15])
    row = wide.iloc[0]
    assert row["learned"] == 2.0 and row["nexus"] == 3.0 and isinstance(wide, pd.DataFrame)
