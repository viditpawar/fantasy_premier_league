"""Start model: consistent probabilities, and minutes classes that follow from them."""

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("sklearn")

from fpl_nexus.models import starts
from fpl_nexus.models.players import MINUTES_FEATURES


def frame(n=3000, seed=0) -> pd.DataFrame:
    """Regular starters usually start and play 90; fringe players come off the bench or sit out."""
    rng = np.random.default_rng(seed)
    regular = rng.uniform(0, 1, n)
    rows = {name: rng.normal(size=n) for name in MINUTES_FEATURES}
    rows["start_last5"] = regular * 5
    rows["position"] = rng.integers(1, 5, n).astype(float)
    started = rng.uniform(0, 1, n) < regular
    sub = ~started & (rng.uniform(0, 1, n) < 0.4)
    minutes = np.where(started, rng.choice([90, 90, 75, 55], n), np.where(sub, rng.integers(5, 35, n), 0))
    return pd.DataFrame({**rows, "minutes": minutes, "started": started.astype(float)})


def test_appearance_classes():
    data = pd.DataFrame({"minutes": [0, 20, 90, 70], "started": [0.0, 0.0, 1.0, 0.0]})
    assert starts.appearance_class(data).tolist() == [starts.NONE, starts.SUB, starts.START, starts.SUB]


def test_predictions_are_consistent():
    train, test = frame(seed=1), frame(n=500, seed=2)
    out = starts.predict(starts.fit(train), test)
    assert np.allclose(out[["p_none", "p_sub", "p_start"]].sum(axis=1), 1.0)
    assert np.allclose(out[["p_none", "p_short", "p_full"]].sum(axis=1), 1.0, atol=1e-9)
    assert (out["p_full"] <= out["p_start"] + out["p_sub"] + 1e-12).all()
    assert out["expected_minutes"].between(0, 90).all()
    assert (out["minutes_start"] > out["minutes_sub"]).mean() > 0.95


def test_regular_starters_get_high_start_chances():
    train, test = frame(seed=3), frame(n=1000, seed=4)
    out = starts.predict(starts.fit(train), test)
    high, low = test["start_last5"] > 4, test["start_last5"] < 1
    assert out.loc[high, "p_start"].mean() > 0.7
    assert out.loc[low, "p_start"].mean() < 0.3


def test_calibration_error_is_zero_when_predictions_match():
    predicted = np.array([0.15] * 100 + [0.85] * 100)
    observed = np.array([1.0] * 15 + [0.0] * 85 + [1.0] * 85 + [0.0] * 15)
    result = starts.calibration(predicted, observed)
    assert result["error"] == pytest.approx(0.0)
    assert [b["bin"] for b in result["bins"]] == ["0.1", "0.8"]


def test_rule_needs_the_margin_in_both_seasons():
    def season(classifier, model, error=0.01):
        return {"minutes_classes": {"log_loss": {"classifier": classifier, "start_model": model}},
                "start_calibration": {"error": error}}
    report = {"seasons": {"2024-25": season(0.80, 0.795), "2025-26": season(0.80, 0.799), "2026-27": season(0.8, 0.8)}}
    result = starts.rule(report)
    assert result["publish_start_chances"] and not result["replace_classifier_in_nexus"]
    report["seasons"]["2025-26"] = season(0.80, 0.797)
    assert starts.rule(report)["replace_classifier_in_nexus"]
    report["seasons"]["2026-27"] = season(0.8, 0.8, error=0.05)
    assert not starts.rule(report)["publish_start_chances"]
