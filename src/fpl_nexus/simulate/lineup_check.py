"""Line-up check (audit R7): simulated against observed 60-minute players per position and club-match.

For every gameweek of a season, the simulator's line-up sampler is run on that
deadline's parameters, and the number of players past 60 minutes is counted per
position for each club-match. The same counts come from what clubs fielded.
Reported per position: means, spreads, the total variation distance between
the two distributions, and the share of impossible draws (eleven or more
outfield players past 60 minutes). Double gameweeks are left out, since their
minutes are summed over two matches. The rule and results are in
docs/nexus-roadmap.md ("Position-aware line-up sampling").

    python -m fpl_nexus.simulate.lineup_check 2023-24                    # the current sampler
    python -m fpl_nexus.simulate.lineup_check 2023-24 --groups outfield  # the earlier one
    python -m fpl_nexus.simulate.lineup_check --calibration --groups outfield   # points calibration
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from fpl_nexus.simulate import engine

SIMS = 400
POSITIONS = ("GKP", "DEF", "MID", "FWD")


def distance(simulated: np.ndarray, observed: np.ndarray) -> float:
    """Total variation distance between two distributions of counts."""
    top = int(max(simulated.max(), observed.max())) + 1
    a = np.bincount(simulated.astype(int), minlength=top) / len(simulated)
    b = np.bincount(observed.astype(int), minlength=top) / len(observed)
    return round(float(0.5 * np.abs(a - b).sum()), 4)


def summarize(simulated: np.ndarray, observed: np.ndarray) -> dict:
    """`simulated`: 4 x (club-matches x draws); `observed`: 4 x club-matches (GKP, DEF, MID, FWD counts)."""
    out = {"club_matches": int(observed.shape[1])}
    for k, name in enumerate(POSITIONS):
        out[name] = {"simulated_mean": round(float(simulated[k].mean()), 3),
                     "observed_mean": round(float(observed[k].mean()), 3),
                     "distance": distance(simulated[k], observed[k])}
    out["distance_outfield_sum"] = round(sum(out[n]["distance"] for n in POSITIONS[1:]), 4)
    out["impossible"] = [round(float(np.mean(simulated[1:].sum(axis=0) >= 11)), 4),
                         round(float(np.mean(observed[1:].sum(axis=0) >= 11)), 4)]
    return out


def counts(conn, season: str | None, groups: str, sims: int = SIMS, seed: int = 0) -> dict:
    from fpl_nexus.models import nexus
    from fpl_nexus.models.components import Settings
    from fpl_nexus.simulate import bps as bps_model

    settings = Settings()
    data = nexus.prepare(conn, settings)
    seasons = sorted(data.rows["season"].unique())
    current, holdout = seasons[-1], seasons[-2]
    season = season or holdout
    data.fixtures = nexus.fixture_entries(data.rows, nexus.team_rates(data.matches, sorted({season, holdout, current})))
    target = data.frame[(data.frame["season"] == season) & data.frame.index.isin(data.fixtures.index)]
    minutes = nexus.minutes_for(data, target, season == current)
    rng = np.random.default_rng(seed)
    simulated, observed = [], []
    for inputs in nexus.target_weeks(data, target, minutes, settings):
        params = engine.parameters(inputs, bps_model.fit(data.rows, inputs.cutoff))
        labels = params.index.to_numpy()
        history = data.frame.loc[pd.unique(labels)]
        single = history.index[history["fixture_count"].to_numpy() == 1]
        p = params[np.isin(labels, single)]
        state = engine.lineups(p, sims, rng, groups=groups)
        played = history.loc[p.index, "minutes"].to_numpy()
        for idx in p.groupby(["fixture", "club"]).indices.values():
            position = p["position"].to_numpy()[idx]
            full = state[idx] == 2
            simulated.append(np.stack([(full & (position == k)[:, None]).sum(axis=0) for k in (1, 2, 3, 4)]))
            observed.append([int(((played[idx] >= 60) & (position == k)).sum()) for k in (1, 2, 3, 4)])
    return {"season": season, "groups": groups, "sims": sims,
            **summarize(np.concatenate(simulated, axis=1), np.array(observed).T)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated against observed line-up counts (audit R7).")
    parser.add_argument("season", nargs="?", help="default: the last finished season")
    parser.add_argument("--groups", choices=("ordered", "outfield", "position"), default=engine.LINEUP_GROUPS)
    parser.add_argument("--calibration", action="store_true", help="run the points calibration with this sampler")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        if args.calibration:
            from fpl_nexus.simulate import report

            engine.LINEUP_GROUPS = args.groups
            print(json.dumps(report.evaluate(conn), indent=1, default=str))
            return
        print(json.dumps(counts(conn, args.season, args.groups), indent=1))


if __name__ == "__main__":
    main()
