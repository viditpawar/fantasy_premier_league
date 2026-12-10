"""Joint XI v2: FPL's confirmed absences stay at zero, and the frozen rule judges only the conditioning."""

import numpy as np
import pytest

from fpl_nexus.models import joint_xi


def side(fit: int, out: int, chance=0.9):
    """One fixture side: a fit keeper, `fit` fit outfielders and `out` suspended ones (history says 0.9)."""
    roster = [(1, 100, 1, [7], 0.95, "a", None)]
    roster += [(1, 200 + i, 3, [7], chance, "a", None) for i in range(fit)]
    roster += [(1, 300 + i, 3, [7], chance, "s", 0) for i in range(out)]
    return roster


def by_code(rows):
    return {row[2]: row for row in rows}


def test_v1_gives_suspended_players_start_chances_and_v2_does_not():
    roster = side(fit=12, out=2)
    v1 = {row[2]: row[5] for row in joint_xi.project([r[:5] for r in roster])}
    v2, short = joint_xi.project_available(roster)
    assert v1[300] > 0.5                                  # the defect v2 exists to fix
    assert by_code(v2)[300][6] == 0 and by_code(v2)[300][5] == 0
    assert by_code(v2)[300][4] == pytest.approx(0.9)      # the raw base is kept for the record
    assert short == 0
    outfield = [row[6] for row in v2 if row[3] != 1]
    assert sum(outfield) == pytest.approx(10)


def test_a_short_side_is_not_conditioned_onto_absent_players():
    v1 = {row[2]: row[5] for row in joint_xi.project([r[:5] for r in side(fit=9, out=3)])}
    assert v1[300] == pytest.approx(10 / 12)              # v1 keeps their history-based chance, scaled up
    # Even a zero base is clipped and then filled by the quota: 9 fit players leave 1 place for 3 absent.
    assert joint_xi.conditioned([0.9] * 9 + [0, 0, 0], 10)[-1] == pytest.approx(1 / 3, abs=1e-3)
    v2, short = joint_xi.project_available(side(fit=9, out=3))
    rows = by_code(v2)
    assert short == 1
    assert all(rows[300 + i][6] == 0 for i in range(3))
    assert all(rows[200 + i][6] == pytest.approx(0.9) for i in range(9))   # left at the base


def test_confirmed_out_follows_fpl_flags():
    assert joint_xi.confirmed_out("s", 0) and joint_xi.confirmed_out("u", None) and joint_xi.confirmed_out("i", 0)
    assert not joint_xi.confirmed_out("d", 50) and not joint_xi.confirmed_out("a", None)
    assert not joint_xi.confirmed_out("i", 25)


def week(masked_brier, joint_brier, masked_ll=0.4, joint_ll=0.4, joint_shift=0.0):
    rng = np.random.default_rng(int(masked_brier * 1e4))
    labels = rng.integers(0, 2, 200)
    masked = np.clip(labels * 0.7 + 0.15, 0, 1)
    rows = [(("f", "t"), 3, float(m), float(min(1.0, m + joint_shift)), float(m), int(y))
            for m, y in zip(masked, labels)]
    return {"masked_brier": masked_brier, "joint_brier": joint_brier, "masked_log_loss": masked_ll,
            "joint_log_loss": joint_ll, "exact_xi_masked": 0.8, "exact_xi_joint": 0.8, "rows": rows}


def test_the_frozen_rule_needs_a_clear_brier_gain_and_no_worse_log_loss_or_calibration():
    gains = [0.010 + 0.001 * i for i in range(10)]
    good = {w: week(0.15, 0.15 - g) for w, g in enumerate(gains)}
    assert joint_xi.judge_available(good)["passed"]
    noisy = {w: week(0.15, 0.15 - g) for w, g in enumerate([0.02, -0.03] * 5)}
    assert not joint_xi.judge_available(noisy)["passed"]
    worse_loss = {w: week(0.15, 0.15 - g, joint_ll=0.45) for w, g in enumerate(gains)}
    assert not joint_xi.judge_available(worse_loss)["passed"]
    miscalibrated = {w: week(0.15, 0.15 - g, joint_shift=0.1) for w, g in enumerate(gains)}
    result = joint_xi.judge_available(miscalibrated)
    assert result["calibration_joint"] > result["calibration_masked"] + joint_xi.CALIBRATION_SLACK
    assert not result["passed"]


def test_exact_xi_counts_actual_starters_among_the_top_eleven():
    rows = [("s", 1, 0.9, 1), ("s", 1, 0.1, 0)]
    rows += [("s", 3, 0.8, 1) for _ in range(9)] + [("s", 3, 0.7, 0), ("s", 3, 0.2, 1)]
    assert joint_xi.exact_xi(rows, 2) == pytest.approx(10 / 11)
