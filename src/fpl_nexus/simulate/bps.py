"""Bonus points: a BPS model fitted at each deadline.

FPL gives 3, 2 and 1 bonus points to the three highest BPS scores in each
match. A player's BPS is modelled as fixed amounts for his appearance and his
match events (goals, assists, clean sheet, goals conceded, saves, cards...)
and his club's goals while he played, plus his own rate per 90 minutes for everything else (passing, tackles,
recoveries), plus noise. The event amounts are fitted by least squares on the
last year of known matches, per position; a player's own rate is what his
recent BPS leaves after those events, shrunk towards the position's rate.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from fpl_nexus.models.match import RESULT_DELAY_DAYS

WINDOW_DAYS = 365
MIN_ROWS = 500
STRENGTH = 10.0   # 90s worth of the position rate in a player's own BPS rate

EVENTS = ("goals", "assists", "clean_sheets", "goals_conceded", "saves", "yellow", "red", "own_goals",
          "penalties_missed", "penalties_saved")
# BPS also rewards play that comes with the club scoring (key passes, big
# chances, the winning goal): his club's goals while he was on the pitch.
TERMS = ("short", "full", *EVENTS, "team_goals")
# The decayed history sums (players.history_features) matching each term.
HISTORY = {"short": "short_count", "full": "full_count", "goals": "goals_count",
           "assists": "assists_count", "clean_sheets": "cs_count", "goals_conceded": "conceded_count",
           "saves": "saves_sum", "yellow": "yellow_sum", "red": "red_sum", "own_goals": "own_goals_sum",
           "penalties_missed": "pen_missed_sum", "penalties_saved": "pen_saved_sum", "team_goals": "team_goals_on"}


def _design(rows: pd.DataFrame) -> pd.DataFrame:
    return rows.assign(short=(rows["minutes"] < 60).astype(float), full=(rows["minutes"] >= 60).astype(float),
                       min90=rows["minutes"] / 90, team_goals=rows["team_goals"] * rows["minutes"].clip(upper=90) / 90)


def fit(rows: pd.DataFrame, cutoff: float) -> dict[int, dict]:
    """Per position: event amounts, the BPS rate per 90 and the match noise."""
    known = rows[(rows["kickoff"] + RESULT_DELAY_DAYS < cutoff) & (rows["fixture_count"] == 1)
                 & (rows["minutes"] > 0) & rows["bps"].notna()]
    recent = known[cutoff - known["kickoff"] <= WINDOW_DAYS]
    result = {}
    for position, group in known.groupby("position"):
        window = recent[recent["position"] == position]
        group = _design(window if len(window) >= MIN_ROWS else group.sort_values("kickoff").tail(MIN_ROWS))
        X = group[[*TERMS, "min90"]].fillna(0).to_numpy()
        y = group["bps"].to_numpy()
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        residual = y - X @ beta
        # Noise is what is left after each player's own level.
        own = pd.Series(residual).groupby(group["player_code"].to_numpy()).transform("sum").to_numpy()
        exposure = group.groupby("player_code")["min90"].transform("sum").to_numpy()
        noise = residual - own / np.maximum(exposure, 1e-9) * group["min90"].to_numpy()
        full = group["full"].to_numpy() > 0
        result[int(position)] = {
            "coef": dict(zip(TERMS, beta[:-1].round(3).tolist())),
            "rate90": float(beta[-1]),
            "noise": float(np.sqrt(np.mean(noise[full] ** 2))) if full.any() else 5.0,
            "rows": len(group),
        }
    return result


def player_rate(history: pd.DataFrame, position: np.ndarray, model: dict, strength: float | None = None) -> np.ndarray:
    """Each player's own BPS per 90 beyond his events, shrunk to the position rate."""
    strength = STRENGTH if strength is None else strength
    rate = np.zeros(len(history))
    for value in np.unique(position):
        params = model.get(int(value))
        if params is None:
            continue
        mask = position == value
        part = history.loc[mask]
        events = sum(params["coef"][term] * part[column].fillna(0) for term, column in HISTORY.items())
        rest = part["bps_sum"].fillna(0) - events
        rate[mask] = ((rest + strength * params["rate90"]) / (part["min90"].fillna(0) + strength)).to_numpy()
    return rate
