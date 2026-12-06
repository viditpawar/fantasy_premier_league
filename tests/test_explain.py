"""Forecast explanations add up to the forecast, and SHAP explains a tree model exactly."""

import numpy as np
import pytest

from fpl_nexus.evaluate import explain


def test_parts_rest_and_residual_add_up_to_the_forecast():
    features = ["position", "price", "minutes_5", "xg_5", "was_home"]
    row = np.array([4.0, 15.0, np.nan, 2.1, 1.0])
    values = np.array([0.2, 1.1, -0.4, 0.9, 0.05])
    item = explain.summarise(features, row, values, base=1.5, prediction=3.5, top=3)
    total = item["base"] + sum(p["points"] for p in item["parts"]) + item["rest"] + item["residual"]
    assert total == pytest.approx(item["prediction"], abs=1e-6)
    assert [p["feature"] for p in item["parts"]] == ["price", "xg_5", "minutes_5"]
    assert item["parts"][2]["value"] is None             # a missing input is shown as missing
    # A double gameweek doubles every part.
    double = explain.summarise(features, row, values, base=1.5, prediction=3.5, scale=2, top=3)
    assert double["prediction"] == 7.0 and double["parts"][0]["points"] == pytest.approx(2.2)


def test_position_is_shown_by_name():
    item = explain.summarise(["position"], np.array([1.0]), np.array([0.3]), 1.0, 1.3)
    assert item["parts"][0]["value"] == "GKP"


def test_treeshap_explains_a_gradient_boosting_model():
    pytest.importorskip("shap")
    from sklearn.ensemble import HistGradientBoostingRegressor

    rng = np.random.default_rng(0)
    X = rng.normal(size=(300, 3))
    y = 2 * X[:, 0] + X[:, 1] + rng.normal(scale=0.1, size=300)
    model = HistGradientBoostingRegressor(max_iter=50).fit(X, y)
    base, values = explain.tree_contributions(model, X[:20])
    assert np.allclose(base + values.sum(axis=1), model.predict(X[:20]), atol=1e-6)
    assert np.abs(values[:, 0]).mean() > np.abs(values[:, 2]).mean()   # the strongest input matters most


def test_ensemble_explanations_cover_only_the_target_week_and_add_up():
    pytest.importorskip("shap")
    from sklearn.ensemble import HistGradientBoostingRegressor

    rng = np.random.default_rng(1)
    columns = ["price", "nx_points", "minutes_5"]
    X = rng.normal(size=(200, 3))
    model = HistGradientBoostingRegressor(max_iter=30).fit(X, X[:, 1] * 2 + X[:, 0])
    bundle = {"model": model, "columns": columns, "empty": []}
    examples = [dict(zip(columns, row), fixture_count=1) for row in X[:6]]
    keys = [(10 + i, 15 if i < 4 else 16) for i in range(6)]
    result = explain.ensemble(bundle, examples, keys, target=15)
    assert sorted(result["players"]) == [10, 11, 12, 13]
    item = result["players"][10]
    total = item["base"] + sum(p["points"] for p in item["parts"]) + item["rest"] + item["residual"]
    assert total == pytest.approx(item["prediction"], abs=0.005)     # parts are stored to 3 decimals
    assert result["importance"][0]["label"] == "Nexus expected points"
