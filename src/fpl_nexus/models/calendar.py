"""Fixture congestion from the football calendar (FPL Nexus, D4).

Four features per player and single fixture, from his club's Premier League
kickoffs (FPL) and Champions League kickoffs (`club_matches`, football-data.org):

    days_since_club_match   days since the club's previous match, capped at 14
    europe_before           a Champions League match in the 4 days before
    europe_after            a Champions League match in the 4 days after
    club_matches_14d        the club's matches in the 14 days before

Seasons before 2023-24 have no calendar: the features are missing there.

The plan and its rule were fixed in docs/nexus-roadmap.md ("Football calendar
and congestion") before any test:

    python -m fpl_nexus.models.calendar check   # walk-forward on 2024-25 and 2025-26 (a few minutes)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR

FEATURES = ["days_since_club_match", "europe_before", "europe_after", "club_matches_14d"]
FIRST_SEASON = "2023-24"
WINDOW = 4.0            # days either side for a European match
CONGESTION = 14.0       # days counted for congestion
CAP = 14.0              # days since the previous match, capped
SAME = 0.01             # under 15 minutes apart: the fixture itself
BLOCK = 4               # gameweeks per refit
SEASONS = ("2024-25", "2025-26")
DRAWS = 1000
REPORT = Path(MODEL_DIR) / "calendar-check.json"
DROPPED = ("POSTPONED", "CANCELLED", "SUSPENDED")


def _days(moment: datetime) -> float:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp() / 86400


def load_schedule(conn) -> dict[tuple[str, int], tuple[np.ndarray, np.ndarray]]:
    """(season, club code) -> sorted kickoff days and whether each match is European."""
    matches: dict[tuple[str, int], list[tuple[float, bool]]] = defaultdict(list)
    for season, kickoff, home, away in conn.execute(
        """
        select f.season, f.kickoff_time, th.code, ta.code
        from fixtures f
        join teams th on th.season = f.season and th.id = f.team_h
        join teams ta on ta.season = f.season and ta.id = f.team_a
        where f.season >= %s and f.kickoff_time is not null
        """,
        (FIRST_SEASON,),
    ).fetchall():
        for code in (home, away):
            matches[(season, code)].append((_days(kickoff), False))
    for season, kickoff, home, away, status in conn.execute(
        "select season, kickoff, home_code, away_code, status from club_matches where season >= %s",
        (FIRST_SEASON,),
    ).fetchall():
        if status in DROPPED:
            continue
        for code in (home, away):
            if code is not None:
                matches[(season, code)].append((_days(kickoff), True))
    schedule = {}
    for key, items in matches.items():
        items.sort()
        schedule[key] = (np.array([t for t, _ in items]), np.array([e for _, e in items]))
    return schedule


def congestion(times: np.ndarray, europe: np.ndarray, kickoff: float) -> tuple[float, float, float, float]:
    """The four features for one fixture at `kickoff`, from its club's schedule."""
    before = times < kickoff - SAME
    after = times > kickoff + SAME
    previous = times[before]
    days_since = min(kickoff - previous.max(), CAP) if len(previous) else CAP
    europe_before = float((europe & before & (times >= kickoff - WINDOW)).any())
    europe_after = float((europe & after & (times <= kickoff + WINDOW)).any())
    recent = float((before & (times >= kickoff - CONGESTION)).sum())
    return days_since, europe_before, europe_after, recent


def add_features(frame: pd.DataFrame, schedule: dict) -> pd.DataFrame:
    """The frame with the four calendar columns (missing before 2023-24 or without a club)."""
    values = np.full((len(frame), len(FEATURES)), np.nan)
    for i, (season, club, kickoff) in enumerate(zip(frame["season"], frame["club"], frame["kickoff"])):
        if season < FIRST_SEASON or pd.isna(club) or pd.isna(kickoff):
            continue
        entry = schedule.get((season, int(club)))
        if entry is not None:
            values[i] = congestion(entry[0], entry[1], float(kickoff))
    out = frame.copy()
    for j, name in enumerate(FEATURES):
        out[name] = values[:, j]
    return out


# --- the fixed-rule check ----------------------------------------------------


def row_log_loss(probabilities: np.ndarray, labels: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(probabilities[np.arange(len(labels)), labels], 1e-12, 1))


def walk_forward(frame: pd.DataFrame, season: str, block: int = BLOCK) -> pd.DataFrame:
    """Both classifiers refitted every `block` gameweeks; per-row log loss for each."""
    from joblib import Parallel, delayed

    from fpl_nexus.models import match
    from fpl_nexus.models.components import fit_minutes, minutes_class, predict_minutes
    from fpl_nexus.models.players import MINUTES_FEATURES

    single = frame[frame["fixture_count"] == 1]
    target = single[single["season"] == season]
    earlier = single[single["season"] < season]
    weeks = sorted(target["gameweek"].unique())
    blocks = [weeks[i:i + block] for i in range(0, len(weeks), block)]

    def one(gameweeks):
        rows = target[target["gameweek"].isin(gameweeks)]
        cutoff = rows["deadline"].min()
        known = single[(single["season"] == season) & (single["kickoff"] + match.RESULT_DELAY_DAYS < cutoff)]
        train = pd.concat([earlier, known])
        labels = np.asarray(minutes_class(rows["minutes"]))
        base = predict_minutes(fit_minutes(train), rows)
        calendar = predict_minutes(fit_minutes(train, [*MINUTES_FEATURES, *FEATURES]), rows)
        return pd.DataFrame({"base": row_log_loss(base, labels), "calendar": row_log_loss(calendar, labels)},
                            index=rows.index)

    parts = Parallel(n_jobs=-1)(delayed(one)(b) for b in blocks)
    result = pd.concat(parts)
    out = target.loc[result.index, ["season", "gameweek", "club", *FEATURES]].join(result)
    out["affected"] = (out["europe_before"] > 0) | (out["europe_after"] > 0)
    return out


def interval(rows: pd.DataFrame, draws: int = DRAWS, seed: int = 0) -> tuple[float, float]:
    """95% interval of the mean gain (base minus calendar), resampling whole gameweeks."""
    rng = np.random.default_rng(seed)
    groups = rows.assign(gain=rows["base"] - rows["calendar"]).groupby(["season", "gameweek"])["gain"]
    sums, counts = groups.sum().to_numpy(), groups.count().to_numpy()
    picks = rng.integers(0, len(sums), size=(draws, len(sums)))
    means = sums[picks].sum(axis=1) / counts[picks].sum(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return round(float(low), 5), round(float(high), 5)


def summary(rows: pd.DataFrame) -> dict:
    affected = rows[rows["affected"]]
    return {
        "rows": len(rows), "affected_rows": len(affected),
        "log_loss": {"base": round(float(rows["base"].mean()), 5), "calendar": round(float(rows["calendar"].mean()), 5)},
        "gain": round(float((rows["base"] - rows["calendar"]).mean()), 5),
        "affected_gain": round(float((affected["base"] - affected["calendar"]).mean()), 5) if len(affected) else None,
    }


def rule(per_season: dict, pooled_interval: tuple[float, float]) -> dict:
    affected_positive = all((per_season[s]["affected_gain"] or 0) > 0 for s in SEASONS)
    interval_above_zero = pooled_interval[0] > 0
    overall_not_worse = all(per_season[s]["gain"] >= 0 for s in SEASONS)
    passed = affected_positive and interval_above_zero and overall_not_worse
    return {"affected_gain_positive_both": affected_positive, "affected_interval_above_zero": interval_above_zero,
            "overall_not_worse_both": overall_not_worse, "passed": passed,
            "verdict": "adopted (Nexus minutes, shadow)" if passed else "rejected"}


def check(conn, log=print) -> dict:
    from fpl_nexus.models.components import Settings
    from fpl_nexus.models.nexus import prepare

    started = time.time()
    data = prepare(conn, Settings())
    frame = add_features(data.frame, load_schedule(conn))
    current = max(frame["season"])
    results, per_season = {}, {}
    for season in (*SEASONS, current):
        log(f"  [calendar] {season}: refitting both classifiers every {BLOCK} gameweeks...")
        results[season] = walk_forward(frame, season)
        per_season[season] = summary(results[season])
        log(f"  [calendar] {season}: {per_season[season]}")
    pooled = pd.concat([results[s] for s in SEASONS])
    pooled_interval = interval(pooled[pooled["affected"]])
    report = {"seasons": per_season, "affected_interval_pooled_95": pooled_interval,
              "rule": rule(per_season, pooled_interval), "seconds": round(time.time() - started, 1),
              "computed_at": datetime.now(UTC).isoformat()}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    from fpl_nexus.db.connection import get_connection
    from fpl_nexus.evaluate.experiments import record

    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check"])
    parser.parse_args()
    with get_connection() as conn:
        report = check(conn)
        seasons = report["seasons"]
        record(conn, "Football calendar in the minutes classifier (D4)",
               "Affected-row log-loss gain " + ", ".join(f"{s} {seasons[s]['affected_gain']}" for s in SEASONS)
               + f" (95% {report['affected_interval_pooled_95'][0]} to {report['affected_interval_pooled_95'][1]}); "
               + "overall " + ", ".join(f"{s} {seasons[s]['gain']}" for s in SEASONS),
               report["rule"]["verdict"].capitalize(), tuned_on="none (fixed design)", detail=report)
        conn.commit()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
