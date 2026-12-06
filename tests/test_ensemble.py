"""FPL Nexus ensemble: Nexus components join the learned features, and walk-forward fits never see later weeks."""

from datetime import UTC, datetime, timedelta
from math import isnan

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("sklearn")

from fpl_nexus.advisor.learned import V3_INPUTS
from fpl_nexus.models import ensemble

START = datetime(2025, 8, 15, tzinfo=UTC)
# The walk-forward tests check what each fit may see, not accuracy: a small, fast model.
QUICK = {"name": "quick", "params": {"max_iter": 15, "min_samples_leaf": 20}}


def examples(season="2025-26", weeks=4, players=250, seed=0) -> list[dict]:
    """Points follow nx_points closely, so a model that reads the components should track them."""
    rng = np.random.default_rng(seed)
    rows = []
    for gameweek in range(1, weeks + 1):
        deadline = START + timedelta(days=7 * (gameweek - 1))
        for code in range(players):
            row = {name: float(rng.normal()) for name in V3_INPUTS}
            row["position"] = float(code % 4)
            row["minutes_5"] = float(rng.choice([30, 90]))
            row.update({name: float(rng.uniform(0, 1)) for name in ensemble.NX_INPUTS})
            row["nx_points"] = float(rng.uniform(0, 8))
            row.update({"season": season, "player_code": code, "gameweek": gameweek,
                        "target_points": row["nx_points"] + float(rng.normal(0, 0.5)),
                        "deadline_time": deadline, "available_at": deadline + timedelta(days=2)})
            rows.append(row)
    return rows


def test_attach_copies_components_and_leaves_missing_rows_unknown():
    rows = [{"player_code": 1, "gameweek": 3}, {"player_code": 2, "gameweek": 3}]
    frame = pd.DataFrame([{"player_code": 1, "gameweek": 3, **{n: 0.5 for n in ensemble.NX_INPUTS}}])
    ensemble.attach(rows, frame)
    assert rows[0]["nx_bonus"] == 0.5 and rows[0]["nx_points"] == 0.5
    assert all(isnan(rows[1][n]) for n in ensemble.NX_INPUTS)


def test_the_ensemble_reads_the_nexus_components():
    train = examples(weeks=6, seed=1)
    test = examples(weeks=1, seed=2)
    bundle = ensemble.fit(train, ensemble.CONFIGS[0])
    predictions = ensemble.predict(bundle, test)
    actual = np.array([e["target_points"] for e in test])
    assert bundle["columns"] == [*V3_INPUTS, *ensemble.NX_INPUTS]
    assert np.corrcoef(predictions, actual)[0, 1] > 0.8
    assert predictions.min() >= -1.0


def test_starter_weight_changes_the_fit():
    train = examples(weeks=4, seed=3)
    test = examples(weeks=1, seed=4)
    plain = ensemble.predict(ensemble.fit(train, QUICK), test)
    weighted = ensemble.predict(ensemble.fit(train, {**QUICK, "starter_weight": 3.0}), test)
    assert not np.allclose(plain, weighted)


def test_walk_forward_never_sees_the_week_it_forecasts_or_later():
    data = {"2024-25": {"examples": examples("2024-25", weeks=3, seed=5)},
            "2025-26": {"examples": examples("2025-26", weeks=4, seed=6)}}
    first = ensemble.walk_forward(data, "2025-26", QUICK)
    # Rewrite every result from GW3 on: forecasts for GW1-3 must not change.
    for example in data["2025-26"]["examples"]:
        if example["gameweek"] >= 3:
            example["target_points"] = 50.0
    second = ensemble.walk_forward(data, "2025-26", QUICK)
    merged = first.merge(second, on=["player_code", "gameweek"], suffixes=("_a", "_b"))
    early = merged[merged["gameweek"] <= 3]
    assert np.allclose(early["ensemble_a"], early["ensemble_b"])
    late = merged[merged["gameweek"] == 4]
    assert not np.allclose(late["ensemble_a"], late["ensemble_b"])


def test_training_starts_with_the_first_nexus_season():
    data = {"2021-22": {"examples": examples("2021-22", weeks=2, seed=7)},
            "2022-23": {"examples": examples("2022-23", weeks=2, seed=8)},
            "2023-24": {"examples": examples("2023-24", weeks=1, seed=9)}}
    for example in data["2021-22"]["examples"]:
        example["target_points"] = 99.0   # would dominate the fit if it were used
    frame = ensemble.walk_forward(data, "2023-24", QUICK)
    assert frame["ensemble"].max() < 20


def test_chosen_config_finds_settings_by_name():
    assert ensemble.chosen_config("ensemble-smoother")["params"] == {"max_iter": 100}
    assert ensemble.chosen_config("no-such-setting") is None
    assert ensemble.chosen_config() == (None if ensemble.SELECTED is None else ensemble.chosen_config(ensemble.SELECTED))
