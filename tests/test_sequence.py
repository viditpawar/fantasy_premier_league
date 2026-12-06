from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from fpl_nexus.evaluate import sequence

START = datetime(2025, 8, 15, tzinfo=UTC)


def row(gameweek, minutes=90, points=2, suspended=False, available_days=1, code=1):
    return {"player_code": code, "gameweek": gameweek, "minutes": minutes, "total_points": points, "goals_scored": 0,
            "assists": 0, "expected_goals": 0.1, "expected_assists": 0.1, "bps": 15, "saves": 0, "fixture_count": 1,
            "suspended": suspended, "available_at": START + timedelta(days=7 * (gameweek - 1) + available_days)}


def example(gameweek, code=1):
    return {"player_code": code, "gameweek": gameweek, "deadline_time": START + timedelta(days=7 * (gameweek - 1))}


def test_sequences_use_only_known_earlier_weeks_newest_last():
    rows = [row(g, points=g) for g in range(1, 12)]
    seq = sequence.sequences({"rows": rows}, [example(11)])[0]
    assert seq.shape == (sequence.LENGTH, sequence.STEP_DIM)
    points = seq[:, 1] * 10
    assert points.tolist() == pytest.approx([3, 4, 5, 6, 7, 8, 9, 10])


def test_sequences_pad_early_weeks_and_skip_bans_and_unknown_rows():
    rows = [row(1), row(2, suspended=True), row(3, minutes=0, points=0), row(4, available_days=30)]
    seq = sequence.sequences({"rows": rows}, [example(5)])[0]
    filled = seq[np.abs(seq).sum(axis=1) > 0]
    assert len(filled) == 2                       # week 1, and week 3 as a fixture without minutes
    assert filled[-1][-1] == 0.0                  # played flag off for the 0-minute week
    assert not np.abs(seq[: sequence.LENGTH - 2]).any()


def test_a_tiny_network_trains_and_predicts():
    pytest.importorskip("torch")
    rng = np.random.default_rng(0)
    data = {"seq": rng.normal(size=(64, sequence.LENGTH, sequence.STEP_DIM)).astype(np.float32),
            "static": rng.normal(size=(64, 3)).astype(np.float32), "y": rng.normal(size=64).astype(np.float32)}
    scaler = sequence.fit_scaler(data["static"])
    model = sequence._net(3)
    sequence.train(model, data, scaler, 2, seed=0)
    out = sequence.predict(model, data, scaler)
    assert out.shape == (64,) and np.isfinite(out).all()


def test_missing_features_become_the_mean_plus_a_flag():
    static = np.array([[1.0, np.nan], [3.0, 4.0], [5.0, 6.0]], dtype=np.float32)
    scaler = sequence.fit_scaler(static)
    assert scaler["flags"].tolist() == [1]
    out = sequence.prepare(static, scaler)
    assert out.shape == (3, 3) and np.isfinite(out).all()
    assert out[0, 1] == 0.0 and out[:, 2].tolist() == [1.0, 0.0, 0.0]
