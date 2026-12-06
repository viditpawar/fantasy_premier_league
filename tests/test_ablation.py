"""The news ablation: walk-forward amounts, the waiting rule and the pass test."""

import numpy as np

from fpl_nexus.evaluate import ablation


def weeks(count, informative, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for gw in range(16, 16 + count):
        p = rng.uniform(0.3, 0.95, 400)
        X = np.zeros((400, 3))
        flagged = rng.random(400) < 0.08
        X[flagged, 0] = 0.9                                  # "out" with high confidence
        start = rng.random(400) < p
        if informative:
            start = start & ~flagged                         # flagged players never start
        out.append({"gameweek": gw, "p": p, "X": X, "y": start.astype(float)})
    return out


def test_waits_until_ten_weeks_can_be_judged():
    assert ablation.judge(weeks(11, True))["status"] == "waiting"
    assert ablation.judge(weeks(12, True))["status"] == "judged"


def test_informative_news_passes_and_noise_does_not():
    good = ablation.judge(weeks(14, True))
    assert good["passed"] and good["weeks"][0]["amounts"]["out"] < -1
    noise = ablation.judge(weeks(14, False))
    assert not noise["passed"]


def test_calibration_error_is_zero_when_perfect():
    p = np.array([0.0, 0.0, 1.0, 1.0])
    assert ablation.calibration_error(p, np.array([0.0, 0.0, 1.0, 1.0])) == 0
