from itertools import combinations
from math import prod

import numpy as np
import pytest

from fpl_nexus.models import joint_xi


def test_joint_marginals_match_enumeration_of_legal_start_sets():
    p = [0.14, 0.22, 0.5, 0.8, 0.95]
    sets = list(combinations(range(len(p)), 2))
    weights = {starts: prod(chance if i in starts else 1 - chance for i, chance in enumerate(p)) for starts in sets}
    expected = [sum(weight for starts, weight in weights.items() if i in starts) / sum(weights.values())
                for i in range(len(p))]
    assert joint_xi.conditioned(p, 2) == pytest.approx(expected)
    assert joint_xi.conditioned([1, 0, 0], 1).sum() == pytest.approx(1)
    with pytest.raises(ValueError):
        joint_xi.conditioned([np.inf, 0], 1)


def test_projection_allocates_exactly_one_keeper_and_ten_outfield_starts():
    side = [(7, i, 1 if i <= 2 else 2, [20], 0.35) for i in range(1, 21)]
    double = [(4, i, position, [11, 20], chance) for _, i, position, _, chance in side]
    rows = joint_xi.project(side + double)
    assert len(rows) == 20 and {row[1] for row in rows} == {7}
    assert sum(row[-1] for row in rows if row[3] == 1) == pytest.approx(1)
    assert sum(row[-1] for row in rows if row[3] != 1) == pytest.approx(10)
