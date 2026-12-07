"""Match model (FPL Nexus phase 1): expected goals, results and clean sheets.

Every club has an attack and a defence rating. For a fixture,

    expected goals for a side = exp(base + home + attack[side]
                                    + defence[opponent] + promoted terms)

where a higher `defence` means the opponent concedes more. It is a Poisson
regression with a ridge penalty, fitted to every match known before the
deadline. Recent matches count more (a half-life in days), and the target
blends goals with expected goals where FPL recorded them. Newly promoted
clubs share a common adjustment until their own results take over. Scorelines
follow from two Poisson distributions, giving win/draw/loss and clean-sheet
probabilities.

Where bookmaker odds were collected before the deadline (`fpl_nexus.ingest.odds`),
the rates implied by the odds are blended in on the log scale with weight
`odds_weight`, chosen on 2022-23 to 2024-25 like every other setting.

The settings are chosen on 2022-23 to 2024-25 only, tested once on 2025-26,
and monitored on the current season. Every gameweek is predicted by a fit
that sees only results available before its deadline. The baseline is the
plain league average.

    python -m fpl_nexus.models.match evaluate          # select, test, save the report
    python -m fpl_nexus.models.match predict           # the next gameweek's fixtures
    python -m fpl_nexus.models.match predict --ratings # plus club ratings
    python -m fpl_nexus.models.match odds              # choose the odds weight
"""

from __future__ import annotations

import argparse
import hashlib
import json
import warnings
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import product
from pathlib import Path

import numpy as np
from scipy.stats import poisson

from fpl_nexus.config import MODEL_DIR
from fpl_nexus.ingest import odds

MODEL_NAME = "match-poisson-odds-v1"
REPORT = "match-model-report.json"

# A result is usable three hours after kickoff, and archive deadlines are
# reconstructed as 90 minutes before the first kickoff (as in features.py).
RESULT_DELAY_DAYS = 3 / 24
ARCHIVE_DEADLINE_LEAD = timedelta(minutes=90)
MAX_GOALS = 10
# The home and promoted columns are multiplied by this so the ridge penalty,
# meant for club ratings, barely shrinks them.
SCALE = 10.0
# Matches older than this many half-lives (weight below 1/16) are left out.
WINDOW_HALF_LIVES = 4
BASELINE_DAYS = 365

VALIDATION = ("2022-23", "2023-24", "2024-25")
HOLDOUT = "2025-26"
GRID = {
    "half_life": (60, 120, 240, 480),
    "xg_weight": (0.0, 0.5, 0.75, 1.0),
    "alpha": (0.001, 0.003, 0.01, 0.03),
}
# Chosen by `evaluate` on VALIDATION (lowest goals log loss). Keep in step
# with the latest report; `evaluate` warns when its selection differs.
CONFIG = {"half_life": 120, "xg_weight": 0.75, "alpha": 0.03, "odds_weight": 0.75}
# Candidate odds weights, fixed before any odds were tested (docs/nexus-roadmap.md).
ODDS_WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)

BOOTSTRAP_SAMPLES = 2000


# --- data --------------------------------------------------------------------


def _days(moment: datetime) -> float:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp() / 86400


@dataclass
class Matches:
    """Every fixture as parallel arrays; clubs are indexed by stable FPL code."""

    season: np.ndarray
    fixture: np.ndarray
    gameweek: np.ndarray
    kickoff: np.ndarray
    home: np.ndarray
    away: np.ndarray
    home_goals: np.ndarray
    away_goals: np.ndarray
    home_xg: np.ndarray
    away_xg: np.ndarray
    home_promoted: np.ndarray
    away_promoted: np.ndarray
    done: np.ndarray
    codes: list[int]
    names: dict[int, str]
    deadlines: dict[tuple[str, int], float] = field(default_factory=dict)
    official_deadlines: dict[tuple[str, int], float] = field(default_factory=dict)
    # Expected goals implied by bookmaker odds, and whether they were collected
    # before the fixture's gameweek deadline (only then may they be used).
    odds_home: np.ndarray | None = None
    odds_away: np.ndarray | None = None
    odds_usable: np.ndarray | None = None
    odds_available: np.ndarray | None = None
    odds_mode: str = odds.NONE
    odds_snapshots: dict[tuple[str, int], dict] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.fixture)


def build_matches(fixture_rows, xg_rows, deadline_rows, odds_rows=()) -> Matches:
    """Assemble fixtures, per-side expected goals and gameweek deadlines.

    fixture_rows: (season, fixture_id, gameweek, kickoff, home_code, away_code,
                   home_name, away_name, home_goals, away_goals, done)
    xg_rows:      (season, fixture_id, was_home, expected goals)
    deadline_rows: (season, gameweek, deadline) for recorded deadlines.
    odds_rows:    (season, fixture_id, collected_at, home goals, away goals)
                  implied by bookmaker odds.
    """
    xg = {(season, fixture, bool(home)): float(total) for season, fixture, home, total in xg_rows}
    fixture_rows = sorted(fixture_rows, key=lambda r: (r[3], r[1]))
    clubs: dict[str, set[int]] = {}
    for row in fixture_rows:
        clubs.setdefault(row[0], set()).update((row[4], row[5]))
    seasons = sorted(clubs)
    promoted = {
        (season, code): index > 0 and code not in clubs[seasons[index - 1]]
        for index, season in enumerate(seasons)
        for code in clubs[season]
    }
    codes = sorted({code for members in clubs.values() for code in members})
    position = {code: i for i, code in enumerate(codes)}
    names: dict[int, str] = {}
    for row in fixture_rows:
        names[row[4]], names[row[5]] = row[6], row[7]

    def nan_if_none(value):
        return np.nan if value is None else float(value)

    data = Matches(
        season=np.array([r[0] for r in fixture_rows], dtype=object),
        fixture=np.array([r[1] for r in fixture_rows], dtype=int),
        gameweek=np.array([-1 if r[2] is None else r[2] for r in fixture_rows], dtype=int),
        kickoff=np.array([_days(r[3]) for r in fixture_rows], dtype=float),
        home=np.array([position[r[4]] for r in fixture_rows], dtype=int),
        away=np.array([position[r[5]] for r in fixture_rows], dtype=int),
        home_goals=np.array([nan_if_none(r[8]) for r in fixture_rows]),
        away_goals=np.array([nan_if_none(r[9]) for r in fixture_rows]),
        home_xg=np.array([xg.get((r[0], r[1], True), np.nan) for r in fixture_rows]),
        away_xg=np.array([xg.get((r[0], r[1], False), np.nan) for r in fixture_rows]),
        home_promoted=np.array([promoted[(r[0], r[4])] for r in fixture_rows], dtype=float),
        away_promoted=np.array([promoted[(r[0], r[5])] for r in fixture_rows], dtype=float),
        done=np.array(
            [bool(r[10]) and r[8] is not None and r[9] is not None for r in fixture_rows], dtype=bool
        ),
        codes=codes,
        names=names,
    )
    recorded = {(season, gw): _days(moment) for season, gw, moment in deadline_rows if moment}
    data.official_deadlines = recorded
    for season, gameweek in {(s, g) for s, g in zip(data.season, data.gameweek) if g > 0}:
        if (season, gameweek) in recorded:
            data.deadlines[(season, gameweek)] = recorded[(season, gameweek)]
        else:
            first = data.kickoff[(data.season == season) & (data.gameweek == gameweek)].min()
            data.deadlines[(season, gameweek)] = first - ARCHIVE_DEADLINE_LEAD.total_seconds() / 86400
    attach_odds(data, odds_rows)
    return data


# Odds timing assumptions (audit V2). The archive's collection times are the
# publisher's schedule, not measured: "estimated" takes them at face value,
# "conservative" assumes collection up to a day later (so odds estimated within
# a day of the deadline are dropped), "none" uses no odds at all (the fallback
# when no deadline-safe odds exist).
ODDS_TIMINGS = odds.TIMINGS


def attach_odds(data: Matches, odds_rows, delay_days: float | None = 0.0) -> None:
    """Implied rates per fixture, usable only if collected (plus `delay_days`) by its gameweek's deadline."""
    if delay_days is None:
        odds_rows = []
    odds = {(season, fixture): (_days(collected) + (delay_days or 0.0), float(home), float(away))
            for season, fixture, collected, home, away in odds_rows}
    n = len(data)
    data.odds_home, data.odds_away = np.full(n, np.nan), np.full(n, np.nan)
    data.odds_usable = np.zeros(n, dtype=bool)
    data.odds_available = np.full(n, np.inf)
    for i, key in enumerate(zip(data.season, data.fixture)):
        if key not in odds:
            continue
        collected, home, away = odds[key]
        deadline = data.deadlines.get((data.season[i], int(data.gameweek[i])))
        data.odds_home[i], data.odds_away[i] = home, away
        data.odds_available[i] = collected
        data.odds_usable[i] = deadline is not None and collected < deadline and home > 0 and away > 0


def load_matches(conn, odds_timing: str = odds.STRICT, *, cutoff: datetime | None = None) -> Matches:
    cutoff = cutoff or datetime.now(UTC)
    fixture_rows = conn.execute(
        """
        select f.season, f.id, f.gameweek, f.kickoff_time, th.code, ta.code,
            th.short_name, ta.short_name, f.team_h_score, f.team_a_score,
            (f.finished or f.finished_provisional)
        from fixtures f
        join teams th on th.season = f.season and th.id = f.team_h
        join teams ta on ta.season = f.season and ta.id = f.team_a
        where f.kickoff_time is not null
        """
    ).fetchall()
    # A side's expected goals are its players' total for that fixture. Doubles
    # carry no fixture id per player, so those matches fall back to goals.
    xg_rows = conn.execute(
        """
        select season, fixture_id, was_home, sum(expected_goals)
        from player_gameweek_stats
        where fixture_id is not null and was_home is not null and expected_goals is not null
        group by season, fixture_id, was_home
        """
    ).fetchall()
    deadline_rows = conn.execute(
        "select season, id, deadline_time from gameweeks where deadline_time is not null"
    ).fetchall()
    data = build_matches(fixture_rows, xg_rows, deadline_rows)
    data.odds_mode = odds_timing
    selected = odds.selected_odds(conn, odds_timing, cutoff)
    schedules = {(s, fixture): (gameweek, kickoff) for s, fixture, gameweek, kickoff, *_ in fixture_rows}
    deadlines = {(s, gameweek): deadline for s, gameweek, deadline in deadline_rows}
    for key, snapshot in selected.items():
        if schedules.get(key) != (snapshot["gameweek"], snapshot["kickoff"]):
            continue
        if odds_timing == odds.STRICT and deadlines.get((key[0], snapshot["gameweek"])) != snapshot["deadline"]:
            continue
        data.odds_snapshots[key] = snapshot
    attach_odds(data, [(s, fixture, row["available_at"], row["home_goals"], row["away_goals"])
                       for (s, fixture), row in data.odds_snapshots.items()])
    return data


def odds_timing_check(conn, current: str) -> dict:
    """The fixed model under each odds-timing assumption: how much do the results depend on it?

    Settings stay at CONFIG; nothing is selected or tuned here.
    """
    report = {"config": CONFIG, "timings": {}}
    for timing in ODDS_TIMINGS:
        data = load_matches(conn, timing)
        result = evaluate(data, current, config=CONFIG, search=False)
        usable = data.odds_usable if data.odds_usable is not None else np.zeros(len(data), dtype=bool)
        report["timings"][timing] = {
            "evidence": {
                odds.STRICT: "observed odds on unchanged recorded schedules; zero coverage is a no-odds result",
                odds.RECONSTRUCTED: "reconstruction using inferred collection times and archived schedules",
                odds.CONSERVATIVE: "reconstruction using inferred collection times plus 24 hours",
                odds.NONE: "no bookmaker inputs",
            }[timing],
            "matches_with_usable_odds": {season: int((usable & (data.season == season) & data.done).sum())
                                         for season in (HOLDOUT, current)},
            "holdout": result["holdout"], "current": result["current"], "gate": result["gate"]}
    return report


# --- model -------------------------------------------------------------------


def _features(n_clubs: int, attack, defence, home, promoted_attack, promoted_defence) -> np.ndarray:
    rows = np.arange(len(attack))
    X = np.zeros((len(attack), 2 * n_clubs + 3))
    X[:, 0] = home * SCALE
    X[rows, 1 + attack] = 1.0
    X[rows, 1 + n_clubs + defence] = 1.0
    X[:, -2] = promoted_attack * SCALE
    X[:, -1] = promoted_defence * SCALE
    return X


def _sides(data: Matches, index: np.ndarray) -> np.ndarray:
    """Design rows: first every home side, then every away side."""
    n = len(data.codes)
    return np.vstack([
        _features(n, data.home[index], data.away[index], np.ones(len(index)),
                  data.home_promoted[index], data.away_promoted[index]),
        _features(n, data.away[index], data.home[index], np.zeros(len(index)),
                  data.away_promoted[index], data.home_promoted[index]),
    ])


def _target(goals: np.ndarray, xg: np.ndarray, weight: float) -> np.ndarray:
    known = ~np.isnan(xg)
    return np.where(known, weight * np.nan_to_num(xg) + (1 - weight) * goals, goals)


def usable(data: Matches, cutoff: float, half_life: float | None = None) -> np.ndarray:
    """Finished matches whose results were available before `cutoff`."""
    mask = data.done & (data.kickoff + RESULT_DELAY_DAYS <= cutoff)
    if half_life is not None:
        mask &= cutoff - data.kickoff <= WINDOW_HALF_LIVES * half_life
    return mask


def fit(data: Matches, cutoff: float, config: dict):
    """Fit the ratings on every match known at `cutoff`; None if there are none."""
    from sklearn.linear_model import PoissonRegressor

    index = np.flatnonzero(usable(data, cutoff, config["half_life"]))
    if len(index) == 0:
        return None
    X = _sides(data, index)
    y = np.concatenate([
        _target(data.home_goals[index], data.home_xg[index], config["xg_weight"]),
        _target(data.away_goals[index], data.away_xg[index], config["xg_weight"]),
    ])
    age = cutoff - np.concatenate([data.kickoff[index], data.kickoff[index]])
    weight = 0.5 ** (age / config["half_life"])
    model = PoissonRegressor(alpha=config["alpha"], max_iter=1000, tol=1e-7)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        model.fit(X, y, sample_weight=weight)
    return model


def training_fingerprint(data: Matches, cutoff: float, config: dict = CONFIG) -> str:
    index = np.flatnonzero(usable(data, cutoff, config["half_life"]))
    digest = hashlib.sha256(repr(data.codes).encode())
    columns = ("fixture", "kickoff", "home", "away", "home_goals", "away_goals", "home_xg", "away_xg",
               "home_promoted", "away_promoted")
    for name in columns:
        digest.update(np.asarray(getattr(data, name)[index], dtype="<f8").tobytes())
    return digest.hexdigest()


def expected_goals(model, data: Matches, index: np.ndarray,
                   odds_weight: float = 0.0, cutoff: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The model's rates, blended on the log scale with usable odds-implied rates."""
    rates = model.predict(_sides(data, index))
    home, away = rates[: len(index)].copy(), rates[len(index):].copy()
    if odds_weight > 0 and data.odds_usable is not None:
        usable = data.odds_usable[index]
        if cutoff is not None:
            usable &= data.odds_available[index] < cutoff
        for own, implied in ((home, data.odds_home[index]), (away, data.odds_away[index])):
            own[usable] = np.exp(odds_weight * np.log(implied[usable])
                                 + (1 - odds_weight) * np.log(own[usable]))
    return home, away


def implied_rates(p_home, p_away, p_over) -> tuple[np.ndarray, np.ndarray]:
    """Poisson rates whose scorelines best reproduce home-win, away-win and over-2.5 chances.

    Least squares on the three probabilities, with the same independent
    scorelines as the model. Rows with a missing probability give NaN.
    """
    from scipy.optimize import least_squares

    targets = np.column_stack([p_home, p_away, p_over]).astype(float)
    home, away = np.full(len(targets), np.nan), np.full(len(targets), np.nan)
    bounds = (np.log([0.05, 0.05]), np.log([6.0, 6.0]))
    for i, target in enumerate(targets):
        if not np.isfinite(target).all():
            continue

        def residual(x, t=target):
            rate_home, rate_away = np.exp(x)
            p = probabilities(np.array([rate_home]), np.array([rate_away]))
            over = 1 - poisson.cdf(2, rate_home + rate_away)
            return [p["home"][0] - t[0], p["away"][0] - t[1], over - t[2]]

        fit = least_squares(residual, np.log([1.4, 1.1]), bounds=bounds, xtol=1e-10, ftol=1e-10)
        home[i], away[i] = np.exp(fit.x)
    return home, away


def baseline_goals(data: Matches, cutoff: float, count: int) -> tuple[np.ndarray, np.ndarray]:
    """The plain league average over the previous year's known results."""
    recent = usable(data, cutoff) & (cutoff - data.kickoff <= BASELINE_DAYS)
    home = data.home_goals[recent].mean() if recent.any() else 1.5
    away = data.away_goals[recent].mean() if recent.any() else 1.2
    return np.full(count, home), np.full(count, away)


def probabilities(home_rate: np.ndarray, away_rate: np.ndarray) -> dict[str, np.ndarray]:
    """Win/draw/loss and clean-sheet chances from two Poisson scorelines."""
    goals = np.arange(MAX_GOALS + 1)
    home = poisson.pmf(goals[None, :], np.asarray(home_rate)[:, None])
    away = poisson.pmf(goals[None, :], np.asarray(away_rate)[:, None])
    joint = home[:, :, None] * away[:, None, :]
    joint /= joint.sum(axis=(1, 2), keepdims=True)
    above = np.tril(np.ones((MAX_GOALS + 1, MAX_GOALS + 1)), -1)
    return {
        "home": (joint * above).sum(axis=(1, 2)),
        "draw": np.trace(joint, axis1=1, axis2=2),
        "away": (joint * above.T).sum(axis=(1, 2)),
        "home_clean_sheet": joint[:, :, 0].sum(axis=1),
        "away_clean_sheet": joint[:, 0, :].sum(axis=1),
    }


# --- evaluation --------------------------------------------------------------


def losses(home_rate, away_rate, home_goals, away_goals) -> dict[str, np.ndarray]:
    """Per-match losses: lower is better for each."""
    p = probabilities(home_rate, away_rate)
    outcome = np.where(home_goals > away_goals, 0, np.where(home_goals == away_goals, 1, 2))
    stacked = np.stack([p["home"], p["draw"], p["away"]], axis=1)
    observed = np.eye(3)[outcome]
    home_cs, away_cs = (away_goals == 0).astype(float), (home_goals == 0).astype(float)
    tiny = 1e-12
    return {
        "goals_log_loss": -(poisson.logpmf(home_goals, home_rate) + poisson.logpmf(away_goals, away_rate)) / 2,
        "result_log_loss": -np.log(np.maximum(stacked[np.arange(len(outcome)), outcome], tiny)),
        "result_brier": ((stacked - observed) ** 2).sum(axis=1),
        "clean_sheet_brier": ((p["home_clean_sheet"] - home_cs) ** 2 + (p["away_clean_sheet"] - away_cs) ** 2) / 2,
        "clean_sheet_log_loss": -(
            np.log(np.maximum(np.where(home_cs == 1, p["home_clean_sheet"], 1 - p["home_clean_sheet"]), tiny))
            + np.log(np.maximum(np.where(away_cs == 1, p["away_clean_sheet"], 1 - p["away_clean_sheet"]), tiny))
        ) / 2,
    }


def walk_forward(data: Matches, season: str, config: dict) -> dict:
    """Predict each gameweek of `season` from a fit made at its deadline."""
    weeks = sorted({int(g) for g in data.gameweek[(data.season == season) & data.done] if g > 0})
    parts = {"index": [], "gameweek": [], "model": [], "baseline": []}
    for gameweek in weeks:
        cutoff = data.deadlines[(season, gameweek)]
        index = np.flatnonzero((data.season == season) & (data.gameweek == gameweek) & data.done)
        model = fit(data, cutoff, config)
        if model is None:
            continue
        parts["index"].append(index)
        parts["gameweek"].append(np.full(len(index), gameweek))
        parts["model"].append(np.stack(expected_goals(model, data, index, config.get("odds_weight", 0.0)), axis=1))
        parts["baseline"].append(np.stack(baseline_goals(data, cutoff, len(index)), axis=1))
    if not parts["index"]:
        return {"matches": 0}
    index = np.concatenate(parts["index"])
    return {
        "matches": len(index),
        "index": index,
        "gameweek": np.concatenate(parts["gameweek"]),
        "model": np.concatenate(parts["model"]),
        "baseline": np.concatenate(parts["baseline"]),
    }


def _gameweek_interval(difference: np.ndarray, gameweek: np.ndarray, seed: int = 0) -> list[float]:
    """95% interval for a mean difference, resampling whole gameweeks."""
    weeks = np.unique(gameweek)
    sums = np.array([difference[gameweek == w].sum() for w in weeks])
    counts = np.array([(gameweek == w).sum() for w in weeks])
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(weeks), size=(BOOTSTRAP_SAMPLES, len(weeks)))
    means = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def summarize(data: Matches, run: dict) -> dict:
    if not run.get("matches"):
        return {"matches": 0}
    index = run["index"]
    goals = data.home_goals[index], data.away_goals[index]
    model = losses(run["model"][:, 0], run["model"][:, 1], *goals)
    base = losses(run["baseline"][:, 0], run["baseline"][:, 1], *goals)
    result = {"matches": run["matches"], "gameweeks": len(np.unique(run["gameweek"]))}
    for name in model:
        difference = model[name] - base[name]
        result[name] = {
            "model": round(float(model[name].mean()), 4),
            "baseline": round(float(base[name].mean()), 4),
            "difference": round(float(difference.mean()), 4),
            "interval": _gameweek_interval(difference, run["gameweek"]),
        }
    xg_known = ~np.isnan(data.home_xg[index]) & ~np.isnan(data.away_xg[index])
    if xg_known.any():
        predicted = run["model"][xg_known].ravel()
        actual = np.stack([data.home_xg[index][xg_known], data.away_xg[index][xg_known]], axis=1).ravel()
        result["expected_goals_mae"] = round(float(np.abs(predicted - actual).mean()), 4)
    return result


def calibration(data: Matches, runs: list[dict]) -> dict:
    """Predicted against observed clean-sheet and home-win rates, in bins."""
    predicted_cs, observed_cs, predicted_win, observed_win = [], [], [], []
    for run in runs:
        if not run.get("matches"):
            continue
        index = run["index"]
        p = probabilities(run["model"][:, 0], run["model"][:, 1])
        home_goals, away_goals = data.home_goals[index], data.away_goals[index]
        predicted_cs += [p["home_clean_sheet"], p["away_clean_sheet"]]
        observed_cs += [away_goals == 0, home_goals == 0]
        predicted_win.append(p["home"])
        observed_win.append(home_goals > away_goals)

    def bins(predicted, observed):
        predicted, observed = np.concatenate(predicted), np.concatenate(observed).astype(float)
        table = []
        for low in np.arange(0, 1, 0.1):
            mask = (predicted >= low) & (predicted < low + 0.1)
            if mask.sum():
                table.append({
                    "bin": f"{low:.1f}-{low + 0.1:.1f}",
                    "count": int(mask.sum()),
                    "predicted": round(float(predicted[mask].mean()), 3),
                    "observed": round(float(observed[mask].mean()), 3),
                })
        return table

    if not predicted_cs:
        return {}
    return {"clean_sheet": bins(predicted_cs, observed_cs), "home_win": bins(predicted_win, observed_win)}


def gate(holdout: dict, current: dict) -> dict:
    """The model is usable downstream only if it beats the average where it counts."""
    checks = {
        "holdout_goals": holdout.get("goals_log_loss", {}).get("difference", 1) < 0,
        "holdout_results": holdout.get("result_log_loss", {}).get("difference", 1) < 0,
        "holdout_clean_sheets": holdout.get("clean_sheet_brier", {}).get("difference", 1) < 0,
        "current_goals_no_worse": current.get("goals_log_loss", {}).get("difference", 1) <= 0,
    }
    return {"passed": all(checks.values()), "checks": checks}


def _validation_loss(data: Matches, config: dict, seasons) -> dict:
    total, count = 0.0, 0
    for season in seasons:
        run = walk_forward(data, season, config)
        if run.get("matches"):
            index = run["index"]
            loss = losses(run["model"][:, 0], run["model"][:, 1], data.home_goals[index], data.away_goals[index])
            total += float(loss["goals_log_loss"].sum())
            count += run["matches"]
    return {**config, "goals_log_loss": round(total / count, 5) if count else None}


def select(data: Matches, seasons=VALIDATION, grid=GRID, jobs: int = -1) -> tuple[dict, list[dict]]:
    """Lowest mean goals log loss over the validation seasons."""
    from joblib import Parallel, delayed

    configs = [{**CONFIG, **dict(zip(grid, values))} for values in product(*grid.values())]
    results = Parallel(n_jobs=jobs)(delayed(_validation_loss)(data, config, seasons) for config in configs)
    best = min((r for r in results if r["goals_log_loss"] is not None), key=lambda r: r["goals_log_loss"])
    return {name: best[name] for name in CONFIG}, results


def select_odds_weight(data: Matches, seasons=VALIDATION, weights=ODDS_WEIGHTS, jobs: int = -1) -> dict:
    """The odds weight with the lowest mean goals log loss over the validation seasons.

    The model's other settings stay at CONFIG. Also reports how many of the
    validation matches had odds collected before their deadline.
    """
    from joblib import Parallel, delayed

    results = Parallel(n_jobs=jobs)(
        delayed(_validation_loss)(data, {**CONFIG, "odds_weight": w}, seasons) for w in weights)
    best = min((r for r in results if r["goals_log_loss"] is not None), key=lambda r: r["goals_log_loss"])
    in_seasons = np.isin(data.season, list(seasons)) & data.done & (data.gameweek > 0)
    usable = data.odds_usable if data.odds_usable is not None else np.zeros(len(data), dtype=bool)
    return {"criterion": "mean goals log loss over validation seasons", "seasons": list(seasons),
            "matches": int(in_seasons.sum()), "with_usable_odds": int((in_seasons & usable).sum()),
            "selected": best["odds_weight"],
            "results": [{"odds_weight": r["odds_weight"], "goals_log_loss": r["goals_log_loss"]} for r in results]}


def evaluate(data: Matches, current: str, config: dict | None = None, search: bool = True) -> dict:
    selection = None
    if search:
        chosen, results = select(data)
        selection = {
            "criterion": "mean goals log loss over validation seasons",
            "seasons": list(VALIDATION),
            "selected": chosen,
            "results": sorted(results, key=lambda r: r["goals_log_loss"] or 99),
        }
        config = config or {**CONFIG, **chosen}
    config = config or CONFIG
    runs = {season: walk_forward(data, season, config) for season in (*VALIDATION, HOLDOUT, current)}
    report = {
        "model": MODEL_NAME,
        "generated_at": datetime.now(UTC).isoformat(),
        "config": config,
        "selection": selection,
        "validation": {season: summarize(data, runs[season]) for season in VALIDATION},
        "holdout": {"season": HOLDOUT, **summarize(data, runs[HOLDOUT])},
        "current": {"season": current, **summarize(data, runs[current])},
        "calibration": calibration(data, [runs[HOLDOUT], runs[current]]),
    }
    report["gate"] = gate(report["holdout"], report["current"])
    return report


# --- forecasts ---------------------------------------------------------------


def open_gameweek(data: Matches, season: str, now: float) -> int | None:
    upcoming = [(deadline, gw) for (s, gw), deadline in data.official_deadlines.items() if s == season and deadline > now]
    return min(upcoming)[1] if upcoming else None


def fixture_inputs(data: Matches, index, odds_weight: float, cutoff: float) -> list[dict]:
    """Schedule and exact market snapshot for every consumed fixture."""
    rows = []
    for i in index:
        season, fixture, week = str(data.season[i]), int(data.fixture[i]), int(data.gameweek[i])
        snapshot = data.odds_snapshots.get((season, fixture))
        deadline = data.deadlines.get((season, week))
        rows.append({
            "fixture_id": fixture, "gameweek": week, "kickoff_days": float(data.kickoff[i]),
            "deadline_days": deadline, "home_code": data.codes[data.home[i]], "away_code": data.codes[data.away[i]],
            "odds_snapshot_id": snapshot["id"] if snapshot and odds_weight > 0 and data.odds_usable[i]
            and data.odds_available[i] < cutoff else None,
        })
    return rows


def forecast(data: Matches, season: str, first: int, last: int, now: float, config: dict = CONFIG) -> list[dict]:
    """Fixture forecasts for gameweeks first..last, fitted on everything known now."""
    model = fit(data, now, config)
    index = np.flatnonzero(
        (data.season == season) & (data.gameweek >= first) & (data.gameweek <= last) & ~data.done
    )
    if model is None or len(index) == 0:
        return []
    weight = config.get("odds_weight", 0.0)
    home_rate, away_rate = expected_goals(model, data, index, weight, cutoff=now)
    p = probabilities(home_rate, away_rate)
    rows = []
    for i, (position, inputs) in enumerate(zip(index, fixture_inputs(data, index, weight, now))):
        rows.append({
            "season": season,
            "gameweek": int(data.gameweek[position]),
            "fixture_id": int(data.fixture[position]),
            "home": data.names[data.codes[data.home[position]]],
            "away": data.names[data.codes[data.away[position]]],
            "home_goals": round(float(home_rate[i]), 3),
            "away_goals": round(float(away_rate[i]), 3),
            "p_home": round(float(p["home"][i]), 4),
            "p_draw": round(float(p["draw"][i]), 4),
            "p_away": round(float(p["away"][i]), 4),
            "home_clean_sheet": round(float(p["home_clean_sheet"][i]), 4),
            "away_clean_sheet": round(float(p["away_clean_sheet"][i]), 4),
            "odds_snapshot_id": inputs["odds_snapshot_id"],
            "fixture_inputs": inputs,
        })
    return sorted(rows, key=lambda r: (r["gameweek"], r["home"]))


def ratings(data: Matches, season: str, now: float, config: dict = CONFIG) -> list[dict]:
    """Each current club's goals multiplier for and against an average side."""
    model = fit(data, now, config)
    if model is None:
        return []
    n = len(data.codes)
    coef = model.coef_
    in_season = data.season == season
    members = sorted({int(c) for c in np.concatenate([data.home[in_season], data.away[in_season]])})
    rows = []
    for position in members:
        promoted = bool(
            data.home_promoted[(data.season == season) & (data.home == position)].max(initial=0)
        )
        shift = coef[-2] * SCALE if promoted else 0.0
        concede = coef[-1] * SCALE if promoted else 0.0
        rows.append({
            "club": data.names[data.codes[position]],
            "attack": round(float(np.exp(coef[1 + position] + shift)), 3),
            "defence": round(float(np.exp(coef[1 + n + position] + concede)), 3),
        })
    return sorted(rows, key=lambda r: r["attack"] / r["defence"], reverse=True)


# --- shadow record -----------------------------------------------------------

SAVE_HORIZON = 6


def record_forecasts(conn, season: str, rows: list[dict], model: str = MODEL_NAME, *,
                     cutoff=None, odds_mode=odds.STRICT, target=None, artifact=None) -> dict:
    """Keep the latest pre-deadline forecast for the open deadline. The caller commits."""
    from fpl_nexus.evaluate.forecast_runs import append
    from fpl_nexus.evaluate.ledger import open_deadline

    deadline = open_deadline(conn, season)
    if deadline is None or datetime.now(UTC) >= deadline[1]:
        return {"recorded": 0, "reason": "no open deadline"}
    deadline_gw = deadline[0]
    if target is not None and target != deadline_gw:
        return {"recorded": 0, "reason": "forecast and open deadline disagree"}
    rows = [r for r in rows if r["gameweek"] >= deadline_gw]
    if not rows:
        return {"recorded": 0, "reason": "no forecasts for the open deadline"}
    if cutoff is not None and cutoff >= deadline[1]:
        return {"recorded": 0, "reason": "forecast cutoff is outside the open decision"}
    fixture_inputs = [r["fixture_inputs"] for r in rows if "fixture_inputs" in r]
    archive = append(conn, season, "match", deadline, sorted({r["gameweek"] for r in rows}), rows,
                     model_version=model, configuration=CONFIG, fixtures=fixture_inputs or None,
                     information_cutoff=cutoff, odds_mode=odds_mode, artifact_version=artifact,
                     input_details={"training_data_fingerprint": artifact})
    if archive is None:
        return {"recorded": 0, "reason": "deadline passed during recording"}
    conn.execute(
        "delete from match_forecasts where season = %s and deadline_gw = %s and model = %s",
        (season, deadline_gw, model),
    )
    conn.cursor().executemany(
        """
        insert into match_forecasts (season, deadline_gw, model, fixture_id, gameweek,
            home_goals, away_goals, p_home, p_draw, p_away, home_clean_sheet, away_clean_sheet, odds_snapshot_id)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        [
            (season, deadline_gw, model, r["fixture_id"], r["gameweek"], r["home_goals"],
             r["away_goals"], r["p_home"], r["p_draw"], r["p_away"], r["home_clean_sheet"],
             r["away_clean_sheet"], r.get("odds_snapshot_id"))
            for r in rows
        ],
    )
    return {"recorded": len(rows), "deadline_gw": deadline_gw, "forecast_run_id": str(archive)}


def score_recorded(conn, data: Matches, season: str, gameweek: int, model: str = MODEL_NAME) -> dict:
    """Score the forecasts saved before `gameweek`'s deadline against the average."""
    saved = {
        fixture: (float(home), float(away))
        for fixture, home, away in conn.execute(
            "select fixture_id, home_goals, away_goals from match_forecasts"
            " where season = %s and deadline_gw = %s and model = %s and gameweek = %s",
            (season, gameweek, model, gameweek),
        )
    }
    index = np.array([
        i for i in np.flatnonzero((data.season == season) & (data.gameweek == gameweek) & data.done)
        if int(data.fixture[i]) in saved
    ], dtype=int)
    if len(index) == 0:
        return {"matches": 0}
    rates = np.array([saved[int(data.fixture[i])] for i in index])
    run = {
        "matches": len(index),
        "index": index,
        "gameweek": np.full(len(index), gameweek),
        "model": rates,
        "baseline": np.stack(baseline_goals(data, data.deadlines[(season, gameweek)], len(index)), axis=1),
    }
    return summarize(data, run)


# --- command line ------------------------------------------------------------


def _print_summary(name: str, summary: dict) -> None:
    if not summary.get("matches"):
        print(f"{name}: no matches")
        return
    print(f"{name}: {summary['matches']} matches over {summary['gameweeks']} gameweeks")
    for metric in ("goals_log_loss", "result_log_loss", "result_brier", "clean_sheet_brier", "clean_sheet_log_loss"):
        m = summary[metric]
        print(f"  {metric:<22} model {m['model']:.4f}  average {m['baseline']:.4f}  "
              f"difference {m['difference']:+.4f}  95% {m['interval']}")
    if "expected_goals_mae" in summary:
        print(f"  expected goals error (vs recorded xG): {summary['expected_goals_mae']:.3f}")


def main() -> None:
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description="FPL Nexus match model.")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("evaluate", help="select settings, test them and save the report")
    run.add_argument("--no-search", action="store_true", help="evaluate CONFIG without the grid search")
    show = sub.add_parser("predict", help="forecast upcoming fixtures")
    show.add_argument("--gameweeks", type=int, default=1, help="how many gameweeks to show")
    show.add_argument("--ratings", action="store_true", help="also show club ratings")
    show.add_argument("--save", action="store_true",
                      help=f"record the next {SAVE_HORIZON} gameweeks' forecasts for the open deadline")
    grade = sub.add_parser("score", help="score saved forecasts for a played gameweek")
    grade.add_argument("--gameweek", type=int, required=True)
    sub.add_parser("odds", help="choose the bookmaker-odds weight on the validation seasons")
    sub.add_parser("odds-timing", help="the fixed model under all four timing assumptions")
    args = parser.parse_args()

    if args.command == "odds-timing":
        with get_connection() as conn:
            season = conn.execute("select max(season) from gameweeks").fetchone()[0]
            report = odds_timing_check(conn, season)
        for timing, part in report["timings"].items():
            print(f"{timing}: usable odds {part['matches_with_usable_odds']}; gate "
                  f"{'PASSED' if part['gate']['passed'] else 'FAILED'}")
            _print_summary(f"  held out {HOLDOUT}", part["holdout"])
            _print_summary(f"  current {season}", part["current"])
        path = Path(MODEL_DIR) / "match-odds-timing-v2.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"Report saved to {path}")
        return

    cutoff = datetime.now(UTC)
    with get_connection() as conn:
        timing = odds.RECONSTRUCTED if args.command in {"evaluate", "odds"} else odds.STRICT
        data = load_matches(conn, timing, cutoff=cutoff)
        season = conn.execute("select max(season) from gameweeks").fetchone()[0]

    if args.command == "evaluate":
        if not args.no_search:
            print(f"Comparing {len(list(product(*GRID.values())))} settings on {', '.join(VALIDATION)}...", flush=True)
        report = evaluate(data, season, search=not args.no_search)
        if report["selection"] and report["selection"]["selected"] != CONFIG:
            print(f"NOTE: selection chose {report['selection']['selected']}; CONFIG is {CONFIG}.")
        print(f"Settings: {report['config']}")
        for name, summary in report["validation"].items():
            _print_summary(f"Validation {name}", summary)
        _print_summary(f"Held out {HOLDOUT}", report["holdout"])
        _print_summary(f"Current {season}", report["current"])
        print(f"Gate: {'PASSED' if report['gate']['passed'] else 'FAILED'} {report['gate']['checks']}")
        path = Path(MODEL_DIR) / REPORT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Report saved to {path}")
        return

    if args.command == "odds":
        result = select_odds_weight(data)
        print(f"Odds weight on {', '.join(result['seasons'])}: {result['with_usable_odds']} of "
              f"{result['matches']} matches had odds collected before their deadline.")
        for row in result["results"]:
            mark = "  <- lowest" if row["odds_weight"] == result["selected"] else ""
            print(f"  odds_weight {row['odds_weight']:.2f}: goals log loss {row['goals_log_loss']}{mark}")
        print(f"CONFIG odds_weight is {CONFIG['odds_weight']}.")
        return

    if args.command == "score":
        with get_connection() as conn:
            _print_summary(f"GW{args.gameweek} saved forecasts", score_recorded(conn, data, season, args.gameweek))
        return

    now = _days(cutoff)
    first = open_gameweek(data, season, now)
    if first is None:
        print("No upcoming deadline.")
        return
    rows = forecast(data, season, first, first + args.gameweeks - 1, now)
    print(f"{MODEL_NAME} {CONFIG}")
    print(f"{'GW':>3}  {'fixture':<11}{'goals':>11}{'home':>7}{'draw':>7}{'away':>7}{'CS home':>9}{'CS away':>9}")
    for r in rows:
        print(f"{r['gameweek']:>3}  {r['home'] + ' v ' + r['away']:<11}"
              f"{r['home_goals']:>5.2f}-{r['away_goals']:<5.2f}{r['p_home']:>7.0%}{r['p_draw']:>7.0%}"
              f"{r['p_away']:>7.0%}{r['home_clean_sheet']:>9.0%}{r['away_clean_sheet']:>9.0%}")
    if args.save:
        saved = forecast(data, season, first, first + SAVE_HORIZON - 1, now)
        with get_connection() as conn:
            result = record_forecasts(conn, season, saved, cutoff=cutoff, odds_mode=data.odds_mode, target=first,
                                      artifact=training_fingerprint(data, now))
            conn.commit()
        print(f"\nSaved: {result}")
    if args.ratings:
        print("\nClub ratings (goals multiplier vs an average side; defence: higher concedes more)")
        for r in ratings(data, season, now):
            print(f"  {r['club']:<4} attack {r['attack']:.2f}  defence {r['defence']:.2f}")


if __name__ == "__main__":
    main()
