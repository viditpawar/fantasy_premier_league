"""News ablation (backlog D2): does stored news improve start chances?

The rule and the mechanism were fixed in docs/nexus-roadmap.md (phase 6)
before any qualifying gameweek existed:

- base: the last start chance generated and recorded before each deadline
  (`minutes_forecasts`, the append-only ledger; audit V1);
- with news: the same chance moved on the log-odds scale by
  `b_out * out + b_doubt * doubt + b_back * back`, each term the combined news
  confidence for that status in the 4 days before the deadline;
- the three amounts are fitted on earlier qualifying gameweeks only, and only
  once there are MIN_FIT_WEEKS of them;
- labels: FPL's `starts`, single-fixture weeks only;
- pass: Brier score lower by at least GAIN, with calibration error below
  CALIBRATION, over at least MIN_WEEKS judged gameweeks.

    python -m fpl_nexus.evaluate.ablation news
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, timedelta

import numpy as np

FIRST_GW = 16
MIN_WEEKS = 10
MIN_FIT_WEEKS = 2
GAIN = 0.002
CALIBRATION = 0.02
NEWS_DAYS = 4
FORECAST_COVERAGE = 0.95
EXTRACTION_COVERAGE = 0.90
MIN_NEWS_PLAYERS = 5
MIN_FEED_SHARE = 0.75
MIN_COLLECTION_DAYS = 3
TERMS = {"out": ("out",), "doubt": ("doubt",), "back": ("available", "returning")}
KINDS = ("injury", "suspension", "rotation", "return", "other")
EPS = 1e-6


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, EPS, 1 - EPS)
    return np.log(p / (1 - p))


def adjust(p: np.ndarray, X: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Start chances moved on the log-odds scale by the news terms."""
    return 1 / (1 + np.exp(-(_logit(p) + X @ b)))


def fit(p: np.ndarray, X: np.ndarray, y: np.ndarray, ridge: float = 1.0) -> np.ndarray:
    """Offset logistic regression: the news amounts that best explain starts, given the base chance."""
    from scipy.optimize import minimize

    def loss(b):
        q = np.clip(adjust(p, X, b), EPS, 1 - EPS)
        return -np.sum(y * np.log(q) + (1 - y) * np.log(1 - q)) + ridge * np.sum(b ** 2)

    return minimize(loss, np.zeros(X.shape[1]), method="L-BFGS-B").x


def calibration_error(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    index = np.clip(np.digitize(p, edges) - 1, 0, bins - 1)
    return float(sum(abs(p[index == k].mean() - y[index == k].mean()) * (index == k).sum()
                     for k in range(bins) if (index == k).any()) / len(p))


def judge(weeks: list[dict]) -> dict:
    """Walk-forward: each week's news amounts are fitted on the weeks before it."""
    judged, base, news, labels = [], [], [], []
    for i, week in enumerate(weeks):
        if i < MIN_FIT_WEEKS:
            continue
        if len(judged) == MIN_WEEKS:
            break
        p = np.concatenate([w["p"] for w in weeks[:i]])
        X = np.vstack([w["X"] for w in weeks[:i]])
        y = np.concatenate([w["y"] for w in weeks[:i]])
        b = fit(p, X, y)
        base.append(week["p"])
        news.append(adjust(week["p"], week["X"], b))
        labels.append(week["y"])
        judged.append({"gameweek": week["gameweek"], "amounts": dict(zip(TERMS, np.round(b, 3).tolist())),
                       "players_with_news": int((week["X"] > 0).any(axis=1).sum())})
    if len(judged) < MIN_WEEKS:
        return {"status": "waiting", "weeks_judged": len(judged), "min_weeks": MIN_WEEKS}
    base_p, news_p, y = np.concatenate(base), np.concatenate(news), np.concatenate(labels)
    brier_base, brier_news = float(np.mean((base_p - y) ** 2)), float(np.mean((news_p - y) ** 2))
    error = calibration_error(news_p, y)
    return {"status": "judged", "weeks_judged": len(judged), "brier_without": round(brier_base, 5),
            "brier_with": round(brier_news, 5), "calibration_error_with": round(error, 4),
            "passed": brier_base - brier_news >= GAIN and error < CALIBRATION, "weeks": judged}


def pre_deadline_starts(conn, season: str, gameweek: int, deadline, as_of=None) -> dict[int, dict]:
    """Per player, the last start chance generated and recorded before `deadline`."""
    from fpl_nexus.models.starts import latest_before

    return latest_before([
        {"player_code": r[0], "generated_at": r[1], "recorded_at": r[2], "p_start": float(r[3]), "fixtures": r[4],
         "model": r[5], "artifact": r[6]}
        for r in conn.execute(
            """select player_code, generated_at, recorded_at, p_start, fixture_count, model, artifact
               from minutes_forecasts where season = %s and gameweek = %s and deadline_time = %s""",
            (season, gameweek, deadline)).fetchall()],
        min(deadline, as_of) if as_of is not None else deadline)


def news_coverage(conn, season: str, deadline, as_of=None) -> dict:
    """Count qualifying sweeps and extracted items using the evaluation's frozen window."""
    from fpl_nexus.news.sources import FEEDS

    cutoff = min(deadline, as_of) if as_of is not None else deadline
    since = deadline - timedelta(days=NEWS_DAYS)
    required = {feed.key for feed in FEEDS}
    collection = conn.execute(
        "select completed_at, sources from news_collection_runs where season = %s and completed_at >= %s "
        "and completed_at < %s", (season, since, cutoff)).fetchall()
    covered = sorted({int((deadline - moment).total_seconds() // 86400) for moment, sources in collection
                      if sources.get("fpl") and sum(bool(sources.get(key)) for key in required)
                      >= MIN_FEED_SHARE * len(required)})
    count, extracted = conn.execute(
        """select count(*), count(*) filter (where extracted_at >= retrieved_at and extracted_at < %s)
           from news_items where season = %s and source <> 'fpl' and cardinality(player_codes) > 0
             and retrieved_at >= %s and retrieved_at < %s and published_at >= %s and published_at < %s
             and published_at <= retrieved_at""",
        (cutoff, season, since, cutoff, since, cutoff)).fetchone()
    return {"covered_days": covered, "sweeps": len(collection), "items": count, "extracted": extracted,
            "collection_ok": len(covered) >= MIN_COLLECTION_DAYS and 0 in covered,
            "extraction_ok": bool(count and extracted / count >= EXTRACTION_COVERAGE)}


def load_weeks(conn, season: str, excluded: dict | None = None) -> list[dict]:
    """Qualifying gameweeks: complete, single-fixture rows with a pre-deadline start chance."""
    from fpl_nexus.advisor.gameweeks import COMPLETED
    from fpl_nexus.models.starts import MODEL_NAME
    from fpl_nexus.news.extract import player_signals

    gameweeks = conn.execute(
        f"select g.id, g.deadline_time from gameweeks g where g.season = %s and g.id >= %s and {COMPLETED} order by g.id",
        (season, FIRST_GW)).fetchall()
    weeks = []
    excluded = {} if excluded is None else excluded
    for gameweek, deadline in gameweeks:
        deadline = deadline.astimezone(UTC) if deadline.tzinfo else deadline.replace(tzinfo=UTC)
        forecasts = pre_deadline_starts(conn, season, gameweek, deadline)
        actual = {r[0]: r[1] for r in conn.execute(
            """select player_code, sum(starts) from player_gameweek_stats where season = %s and gameweek = %s
               group by player_code having sum(coalesce(fixture_count, 1)) = 1 and sum(starts) is not null""",
            (season, gameweek)).fetchall()}
        rows = sorted((code, f["p_start"], actual[code]) for code, f in forecasts.items()
                      if f["fixtures"] == 1 and code in actual and f["model"] == MODEL_NAME and f["artifact"]
                      and np.isfinite(f["p_start"]) and 0 <= f["p_start"] <= 1)
        if not actual or len(rows) / len(actual) < FORECAST_COVERAGE:
            excluded[gameweek] = "insufficient comparable start forecasts with valid single-fixture labels"
            continue
        coverage = news_coverage(conn, season, deadline)
        if not coverage["collection_ok"]:
            excluded[gameweek] = "incomplete feed collection in the four days before the deadline"
            continue
        if not coverage["extraction_ok"]:
            excluded[gameweek] = "insufficient timestamped article extraction"
            continue
        signals = {}
        for signal in player_signals(conn, season, NEWS_DAYS, now=deadline):
            if signal["kind"] in KINDS:
                for term, statuses in TERMS.items():
                    if signal["status"] in statuses:
                        key = (signal["player_code"], term)
                        signals[key] = max(signals.get(key, 0.0), float(signal["confidence"]))
        codes = [int(r[0]) for r in rows]
        X = np.array([[signals.get((code, term), 0.0) for term in TERMS] for code in codes])
        if int(np.any(X > 0, axis=1).sum()) < MIN_NEWS_PLAYERS:
            excluded[gameweek] = "too few news-bearing players with matched identities"
            continue
        weeks.append({"gameweek": int(gameweek), "p": np.array([float(r[1]) for r in rows]),
                      "y": np.array([float(r[2] > 0) for r in rows]), "X": X})
    return weeks


def main() -> None:
    parser = argparse.ArgumentParser(description="Ablations of added information.")
    parser.add_argument("what", choices=["news"])
    parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    excluded = {}
    with get_connection() as conn:
        weeks = load_weeks(conn, current_season(), excluded)
    result = judge(weeks)
    result["qualifying_weeks"] = [w["gameweek"] for w in weeks]
    result["excluded_weeks"] = excluded
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
