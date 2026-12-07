"""Prospective evaluation (audit V3): qualifying gameweeks, identical samples, missing forecasts counted."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from fpl_nexus.evaluate import prospective

DEADLINE = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)
BEFORE = DEADLINE - timedelta(hours=2)


def setup(weeks, coverage_codes=None, runs=None):
    played = {gw: set(range(100)) for gw in weeks}
    forecast = {}
    for source in ("learned", "nexus"):
        for gw in weeks:
            forecast[(source, gw)] = set(range(100)) if coverage_codes is None else coverage_codes.get((source, gw),
                                                                                                    set(range(100)))
    runs = runs if runs is not None else {(s, gw): ("v1", BEFORE, DEADLINE) for s in ("learned", "nexus") for gw in weeks}
    return prospective.eligibility(weeks, runs, played, forecast, ("learned", "nexus", "ensemble"))


def test_a_week_qualifies_only_with_a_versioned_pre_deadline_forecast_covering_95_percent():
    runs = {("learned", 15): ("v1", BEFORE, DEADLINE), ("nexus", 15): ("v1", BEFORE, DEADLINE),
            ("learned", 16): ("v1", BEFORE, DEADLINE), ("nexus", 16): (None, BEFORE, DEADLINE),
            ("learned", 17): ("v1", BEFORE, DEADLINE), ("nexus", 17): ("v1", DEADLINE, DEADLINE),
            ("learned", 18): ("v1", BEFORE, DEADLINE), ("nexus", 18): ("v1", BEFORE, DEADLINE)}
    low = {("nexus", 18): set(range(94))}                          # 94% of the 100 who played
    report = setup([15, 16, 17, 18], low, runs)
    assert report["nexus"][15]["eligible"]
    assert report["nexus"][16]["reasons"] == ["model version unknown"]
    assert report["nexus"][17]["reasons"] == ["recorded after the deadline"]
    assert not report["nexus"][18]["eligible"] and report["nexus"][18]["missing"] == 6
    assert report["ensemble"][15]["reasons"] == ["no forecast recorded"]   # a source that never published
    assert prospective.common_weeks(report, "nexus") == [15]
    assert prospective.common_weeks(report, "ensemble") == []


def test_finished_weeks_alone_never_reach_the_minimum():
    weeks = list(range(15, 26))                                    # 11 finished gameweeks
    runs = {(s, gw): ("v1", BEFORE, DEADLINE) for s in ("learned", "nexus") for gw in weeks if gw % 3}
    report = setup(weeks, runs=runs)
    assert len(prospective.common_weeks(report, "nexus")) < prospective.MIN_WEEKS


def table(weeks=(15, 16)):
    rows = []
    for gw in weeks:
        for code in range(6):
            rows.append({"player_code": code, "gameweek": gw, "fixture_count": 1, "minutes": 90,
                         "target_points": float(code), "minutes_5": 90.0,
                         "learned": float(code) + 0.5, "nexus": np.nan if code == 5 else float(code)})
    return pd.DataFrame(rows)


def test_compare_scores_identical_rows_and_counts_missing_forecasts(monkeypatch):
    seen = {}

    def fake_replay(frame, source, *, strict):
        assert strict
        seen.setdefault("replay", []).append(int(frame["core"].sum()))
        return {"points": 10, "weeks": [{"points": 5}, {"points": 5}]}

    monkeypatch.setattr(prospective, "replay", fake_replay)
    monkeypatch.setattr(prospective, "ranking", lambda rows, core, pair: {s: {} for s in pair})
    monkeypatch.setattr(prospective, "ranking_summary", lambda parts: {s: {"return": 1.0} for s in parts})
    out = prospective.compare(table(), [], "nexus", [15, 16])
    assert out["rows"] == 10                                       # player 5 has no nexus forecast: left out of both
    assert out["missing_played_rows"] == {"learned_only": 2, "nexus_only": 0, "neither": 0}
    assert out["learned_mae"] == pytest.approx(0.5)                # learned on the same 10 rows, not 12
    assert out["mae"] == pytest.approx(0.0)
    assert seen["replay"] == [10, 10]                              # both replays buy from the same pool


def test_compare_skips_weeks_that_do_not_qualify(monkeypatch):
    monkeypatch.setattr(prospective, "replay", lambda frame, source, *, strict: {
        "points": int(frame["gameweek"].nunique()), "weeks": [{"points": 1}] * frame["gameweek"].nunique()})
    monkeypatch.setattr(prospective, "ranking", lambda rows, core, pair: {s: {} for s in pair})
    monkeypatch.setattr(prospective, "ranking_summary", lambda parts: {s: {"return": 1.0} for s in parts})
    out = prospective.compare(table((15, 16, 17)), [], "nexus", [15, 17])
    assert out["rows"] == 10 and out["learned_replay_points"] == 2


def test_consecutive_block_restarts_when_versions_change_or_a_week_is_missing():
    weeks = list(range(15, 34))
    runs = {(s, gw): ("v2" if gw >= 24 else "v1", BEFORE, DEADLINE)
            for s in ("learned", "nexus") for gw in weeks if gw != 20}
    report = setup(weeks, runs=runs)
    assert prospective.first_comparable_block(report, "nexus") == list(range(24, 34))


def test_duplicate_ledger_forecasts_are_an_error_not_silently_resolved():
    from unittest.mock import MagicMock

    conn = MagicMock()
    conn.execute.return_value.fetchall.return_value = [("learned", 1, 15, 4.0, None, 1), ("learned", 1, 15, 5.0, None, 1)]
    with pytest.raises(ValueError):
        prospective.ledger_frame(conn, "2026-27", [15])
