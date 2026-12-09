"""Weekly price changes (FPL Nexus): rise, fall or no change over the week after a deadline.

The plan and its rule were fixed in docs/nexus-roadmap.md ("Weekly price
changes") before any run. Inputs are known at deadline t: the window's
transfers (made before the deadline), ownership, last week's price and its
recent changes, and last gameweek's points. The archive's price for gameweek t
is recorded after the deadline, so it only defines the label: the sign of
price(t+1) - price(t).

    python -m fpl_nexus.models.prices check     # train on earlier seasons, test 2024-25 and 2025-26
    python -m fpl_nexus.models.prices publish   # record a prospective shadow forecast near the deadline
    python -m fpl_nexus.models.prices score     # score against timestamped price observations

Result (6 December 2026): passed. Log loss 0.187 and 0.181 against 0.280 and
0.275 for the transfer-threshold baseline (2024-25, 2025-26); calibration error
0.002-0.004. The historical evaluation used match-history timestamps.

The archive stores match-history values without a documented deadline price
timestamp. Live runs use cached history and are stored privately for
prospective scoring with observed transfer-flow snapshots at both endpoints.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR
from fpl_nexus.evaluate import forecast_runs
from fpl_nexus.ingest.odds import UK

FIRST_SEASON = "2021-22"
TEST_SEASONS = ("2024-25", "2025-26")
CALIBRATION_LIMIT = 0.02
FALL, NONE, RISE = 0, 1, 2
SQUAD = 15
MIN_OWNERS = 100.0
FEATURES = [
    "tin_share", "tout_share", "net_share", "net_owner", "prev_net_owner", "own_share",
    "price_prev", "dprice_prev", "dprice_season", "points_last", "minutes_last", "points_4", "gameweek",
]
BASELINE_FEATURE = "net_owner"
REPORT = Path(MODEL_DIR) / "prices-check-v2.json"
MODEL_NAME = "nexus-prices-v2"
MAX_LEAD = timedelta(hours=2)
PARAMS = {"max_iter": 300, "learning_rate": 0.05, "max_leaf_nodes": 15, "min_samples_leaf": 200,
          "l2_regularization": 1.0, "random_state": 0}


def load(conn, last_season: str = TEST_SEASONS[-1], *, first_season: str = FIRST_SEASON) -> pd.DataFrame:
    rows = conn.execute(
        """
        select s.season, s.player_code, s.gameweek, s.value, s.selected, s.transfers_in, s.transfers_out,
               s.minutes, s.total_points
        from player_gameweek_stats s join gameweeks g on g.season = s.season and g.id = s.gameweek
        where s.season >= %s and s.season <= %s and g.finished
        order by s.season, s.player_code, s.gameweek
        """,
        (first_season, last_season),
    ).fetchall()
    frame = pd.DataFrame(rows, columns=["season", "player_code", "gameweek", "value", "selected",
                                        "transfers_in", "transfers_out", "minutes", "points"])
    for column in frame.columns[2:]:
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype(float)
    return frame


def features(frame: pd.DataFrame) -> pd.DataFrame:
    """Every row with its inputs (known at that gameweek's deadline) and `change`, the next week's price change."""
    df = frame.sort_values(["season", "player_code", "gameweek"]).reset_index(drop=True)
    # All managers: ownership summed over players, / 15; a running maximum covers blank weeks.
    per_week = df.groupby(["season", "gameweek"])["selected"].sum().div(SQUAD).rename("managers").reset_index()
    per_week["managers"] = per_week.groupby("season")["managers"].cummax()
    df = df.merge(per_week, on=["season", "gameweek"], how="left")
    net = df["transfers_in"] - df["transfers_out"]
    df["tin_share"] = df["transfers_in"] / df["managers"]
    df["tout_share"] = df["transfers_out"] / df["managers"]
    df["net_share"] = net / df["managers"]
    df["net_owner"] = (net / df["selected"].clip(lower=MIN_OWNERS)).clip(-1, 1)
    df["own_share"] = df["selected"] / df["managers"]

    group = df.groupby(["season", "player_code"])
    previous_gw = group["gameweek"].shift(1)
    consecutive_before = (df["gameweek"] - previous_gw) == 1
    two_before = group["gameweek"].shift(2)
    df["prev_net_owner"] = group["net_owner"].shift(1).where(consecutive_before)
    df["price_prev"] = group["value"].shift(1).where(consecutive_before)
    df["dprice_prev"] = (group["value"].shift(1) - group["value"].shift(2)).where(
        consecutive_before & ((previous_gw - two_before) == 1))
    df["dprice_season"] = df["price_prev"] - group["value"].transform("first")
    df["points_last"] = group["points"].shift(1).where(consecutive_before)
    df["minutes_last"] = group["minutes"].shift(1).where(consecutive_before)
    df["points_4"] = group["points"].transform(lambda s: s.shift(1).rolling(4, min_periods=1).sum())

    consecutive_after = (group["gameweek"].shift(-1) - df["gameweek"]) == 1
    df["change"] = (group["value"].shift(-1) - df["value"]).where(consecutive_after)
    return df


def build(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per player and gameweek t with a consecutive t+1: inputs known at deadline t, and the label."""
    df = features(frame)
    df = df[(df["gameweek"] >= 2) & df["change"].notna()].copy()
    df["label"] = np.where(df["change"] > 0, RISE, np.where(df["change"] < 0, FALL, NONE))
    return df.reset_index(drop=True)


def _gbm():
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(**PARAMS)


def _baseline():
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))


def _proba(model, X: pd.DataFrame) -> np.ndarray:
    out = np.zeros((len(X), 3))
    out[:, model.classes_] = model.predict_proba(X)
    return out


def log_loss(probabilities: np.ndarray, labels: np.ndarray) -> float:
    return float(-np.mean(np.log(np.clip(probabilities[np.arange(len(labels)), labels], 1e-12, 1))))


def calibration_error(predicted: np.ndarray, observed: np.ndarray) -> float:
    """Ten equal-width bins: the count-weighted gap between predicted and observed rates."""
    bins = np.minimum((predicted * 10).astype(int), 9)
    gap = 0.0
    for b in np.unique(bins):
        mask = bins == b
        gap += mask.sum() * abs(predicted[mask].mean() - observed[mask].mean())
    return round(float(gap / max(len(predicted), 1)), 4)


def evaluate_season(data: pd.DataFrame, season: str) -> dict:
    train, test = data[data["season"] < season], data[data["season"] == season]
    labels = test["label"].to_numpy()
    rates = np.bincount(train["label"], minlength=3) / len(train)
    constant = np.tile(rates, (len(test), 1))
    baseline = _baseline().fit(train[[BASELINE_FEATURE]], train["label"])
    candidate = _gbm().fit(train[FEATURES], train["label"])
    base_p, cand_p = _proba(baseline, test[[BASELINE_FEATURE]]), _proba(candidate, test[FEATURES])
    rose, fell = (labels == RISE).astype(float), (labels == FALL).astype(float)
    flagged = cand_p[:, RISE] >= 0.5
    return {
        "rows": len(test), "train_rows": len(train),
        "rates": {"fall": round(float(fell.mean()), 4), "none": round(float((labels == NONE).mean()), 4),
                  "rise": round(float(rose.mean()), 4)},
        "log_loss": {"no_change": round(log_loss(constant, labels), 5), "transfer_threshold": round(log_loss(base_p, labels), 5),
                     "candidate": round(log_loss(cand_p, labels), 5)},
        "calibration": {"rise": calibration_error(cand_p[:, RISE], rose), "fall": calibration_error(cand_p[:, FALL], fell)},
        "rise_flags": {"flagged": int(flagged.sum()), "rose": int(rose[flagged].sum()),
                       "share_of_risers_flagged": round(float(flagged[rose > 0].mean()), 4) if rose.sum() else None},
    }


def rule(seasons: dict) -> dict:
    beats = {s: r["log_loss"]["candidate"] < min(r["log_loss"]["no_change"], r["log_loss"]["transfer_threshold"])
             for s, r in seasons.items()}
    calibrated = {s: max(r["calibration"].values()) < CALIBRATION_LIMIT for s, r in seasons.items()}
    passed = all(beats.values()) and all(calibrated.values())
    return {"beats_both_baselines": beats, "calibrated": calibrated, "passed": passed,
            "verdict": "passed: publish chances (shadow, information only)" if passed else "rejected"}


def check(conn, log=print) -> dict:
    started = time.time()
    data = build(load(conn))
    seasons = {}
    for season in TEST_SEASONS:
        seasons[season] = evaluate_season(data, season)
        log(f"  [prices] {season}: {seasons[season]}")
    report = {"seasons": seasons, "rule": rule(seasons), "features": FEATURES, "parameters": PARAMS,
              "model": MODEL_NAME, "timing": "archived match-history prices; deadline timestamps unverified",
              "training_data_fingerprint": frame_fingerprint(data),
              "seconds": round(time.time() - started, 1), "computed_at": datetime.now(UTC).isoformat()}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


# --- live chances --------------------------------------------------------------

SNAPSHOT = ("value", "selected", "transfers_in", "transfers_out")


def history_rows(season: str, code: int, history: list[dict]) -> list[dict]:
    """A player's FPL history per gameweek, as the archive stores it: the last match's
    price, ownership and transfers, and summed minutes and points."""
    by_round: dict[int, list[dict]] = {}
    for match in sorted(history, key=lambda m: m.get("kickoff_time") or ""):
        by_round.setdefault(int(match["round"]), []).append(match)
    rows = []
    for gameweek, matches in sorted(by_round.items()):
        last = matches[-1]
        rows.append({"season": season, "player_code": code, "gameweek": gameweek,
                     **{name: float(last[name]) for name in SNAPSHOT},
                     "minutes": float(sum(m["minutes"] for m in matches)),
                     "points": float(sum(m["total_points"] for m in matches))})
    return rows


def open_window_rows(season: str, target: int, elements: list[dict], managers: int,
                     previous_selected: dict[int, float] | None = None) -> list[dict]:
    """The open window (before the `target` deadline): transfers so far and ownership.

    Ownership is the last gameweek's exact count plus this window's net transfers.
    FPL's live percentage is rounded to 0.1% (thousands of managers), which made
    lightly owned players look as if they were losing most of their owners; it is
    only the fallback for a player without history.
    """
    previous_selected = previous_selected or {}
    rows = []
    for e in elements:
        net = float(e["transfers_in_event"]) - float(e["transfers_out_event"])
        known = previous_selected.get(e["code"])
        selected = max(known + net, 0.0) if known is not None else float(e["selected_by_percent"]) / 100 * managers
        rows.append({"season": season, "player_code": e["code"], "gameweek": target, "value": np.nan,
                     "selected": selected, "transfers_in": float(e["transfers_in_event"]),
                     "transfers_out": float(e["transfers_out_event"]), "minutes": np.nan, "points": np.nan})
    return rows


def frame_fingerprint(frame: pd.DataFrame) -> str:
    columns = ["season", "player_code", "gameweek", *FEATURES[:-1], "label"]
    hashes = pd.util.hash_pandas_object(frame[columns], index=False).to_numpy()
    return hashlib.sha256(hashes.tobytes()).hexdigest()


def historical_artifact(data: pd.DataFrame) -> str:
    if not REPORT.is_file():
        raise ValueError(f"Run prices check to produce {REPORT.name} before making shadow forecasts.")
    raw = REPORT.read_bytes()
    report = json.loads(raw)
    if (report.get("model") != MODEL_NAME or report.get("features") != FEATURES or report.get("parameters") != PARAMS
            or report.get("training_data_fingerprint") != frame_fingerprint(data)
            or set(report.get("seasons", {})) != set(TEST_SEASONS) or not rule(report["seasons"])["passed"]):
        raise ValueError("A matching, passing historical price evaluation is required.")
    return hashlib.sha256(raw).hexdigest()


def near_deadline(observed: datetime, deadline: datetime) -> bool:
    """Freeze the pre-deadline sampling policy before collecting scores."""
    return (timedelta(0) < deadline - observed <= MAX_LEAD
            and observed.astimezone(UK).date() == deadline.astimezone(UK).date())


def live(conn, client, season: str, log=print, *, prepare_artifact: bool = False, once: bool = False) -> dict | None:
    """Produce a shadow forecast only near the end of the live transfer window."""
    from fpl_nexus.evaluate.ledger import open_deadline
    from fpl_nexus.ingest.snapshots import record_transfers

    deadline = open_deadline(conn, season)
    if deadline is None:
        return None
    target, start_at = deadline
    if not near_deadline(datetime.now(UTC), start_at):
        log(f"  [prices] GW{target}: collect shadow forecasts within {MAX_LEAD.total_seconds() / 3600:g} hours of the deadline")
        return None
    if once:
        if not conn.execute("select pg_try_advisory_xact_lock(1302614092, 4)").fetchone()[0]:
            return None
        if conn.execute(
                """select 1 from forecast_runs where season = %s and source = 'prices' and deadline_gw = %s
                   and deadline_time = %s limit 1""", (season, target, start_at)).fetchone():
            return None
    archive = build(load(conn))
    try:
        artifact = historical_artifact(archive)
    except ValueError:
        if not prepare_artifact:
            raise
        check(conn, log=log)
        artifact = historical_artifact(archive)
    bootstrap = client.bootstrap_static()
    observed = datetime.now(UTC)
    events = {int(e["id"]): e for e in bootstrap["events"]}
    event, following = events.get(target, {}), events.get(target + 1, {})
    if not event.get("is_next") or not following.get("deadline_time"):
        return None
    end_at = datetime.fromisoformat(following["deadline_time"])
    if datetime.fromisoformat(event["deadline_time"]) != start_at or end_at <= start_at:
        return None
    if not near_deadline(observed, start_at):
        log(f"  [prices] GW{target}: collect shadow forecasts within {MAX_LEAD.total_seconds() / 3600:g} hours of the deadline")
        return None
    completed = load(conn, season, first_season=season)
    completed = completed[completed["gameweek"] < target].copy()
    # The live warehouse can retain ownership as a percentage. Use the current
    # bootstrap observation for live ownership rather than mixing those units.
    n_managers = int(bootstrap["total_players"])
    completed["selected"] = completed["selected"] * n_managers / 100
    elements = {int(e["code"]): e for e in bootstrap["elements"] if 1 <= e["element_type"] <= 4}
    current = pd.DataFrame(open_window_rows(season, target, list(elements.values()), n_managers))
    frame = features(pd.concat([completed, current], ignore_index=True))
    frame = frame[frame["gameweek"] == target].sort_values("player_code")
    if frame.empty:
        return None
    model = _gbm().fit(archive[FEATURES], archive["label"])
    probabilities = _proba(model, frame[FEATURES])
    rows = [[int(code), int(elements[code]["now_cost"]), *(float(v) for v in p)]
            for code, p in zip(frame["player_code"].astype(int), probabilities)]
    feature_rows = json.loads(frame[["player_code", *FEATURES]].to_json(orient="records", double_precision=15))
    record_transfers(conn, season, bootstrap, taken_at=observed)
    return {"deadline": deadline, "end_at": end_at, "observed": observed, "artifact": artifact,
            "training_data_fingerprint": frame_fingerprint(archive), "rows": rows, "features": feature_rows}


def publish(conn, season: str, result: dict) -> str | None:
    """Record the private shadow forecast and its frozen target interval."""
    gameweek, start_at = result["deadline"]
    input_snapshot = forecast_runs.payload(conn, result["features"])
    archive = forecast_runs.append(
        conn, season, "prices", result["deadline"], [gameweek, gameweek + 1], result["rows"],
        model_version=MODEL_NAME, artifact_version=result["artifact"], information_cutoff=result["observed"],
        configuration={"parameters": PARAMS, "features": FEATURES, "maximum_lead_hours": 2,
                       "label": "price change between same-day pre-deadline batch observations"},
        input_details={"input_snapshot_id": input_snapshot, "target_start": start_at.isoformat(),
                       "target_end": result["end_at"].isoformat(), "input_taken_at": result["observed"].isoformat(),
                       "lead_seconds": (start_at - result["observed"]).total_seconds(),
                       "training_data_fingerprint": result["training_data_fingerprint"]},
        origin="price-shadow",
    )
    return str(archive) if archive else None


def endpoint(conn, season: str, week: int, deadline: datetime, earliest: datetime) -> tuple | None:
    batch = conn.execute(
        """select taken_at, player_count from transfer_flow_batches
           where season = %s and gameweek = %s and deadline_time = %s and taken_at >= %s
             and taken_at < %s and recorded_at < %s order by taken_at desc limit 1""",
        (season, week, deadline, max(earliest, deadline - MAX_LEAD), deadline, deadline)).fetchone()
    if not batch or not near_deadline(batch[0], deadline):
        return None
    prices = dict(conn.execute(
        "select player_code, now_cost from player_transfer_flow where season = %s and taken_at = %s",
        (season, batch[0])).fetchall())
    return (batch[0], prices) if len(prices) == batch[1] else None


def score(conn, season: str, now: datetime | None = None) -> list[dict]:
    """Score each real forecast from observed prices, with missing outcomes reported."""
    now = now or datetime.now(UTC)
    results = []
    for run_id, week, inputs, output, rated in conn.execute(
            """select f.id, f.deadline_gw, f.input_digest, f.output_digest, o.actual_digest
               from forecast_runs f left join price_outcomes o on o.forecast_id = f.id
               where f.season = %s and f.source = 'prices' order by f.recorded_at""", (season,)):
        interval = forecast_runs.read_payload(conn, inputs)
        start, end, observed = (datetime.fromisoformat(interval[k])
                                for k in ("target_start", "target_end", "input_taken_at"))
        if end >= now:
            continue
        forecasts = forecast_runs.read_payload(conn, output)
        if rated:
            actual = forecast_runs.read_payload(conn, rated)
        else:
            old = endpoint(conn, season, week, start, observed)
            new = endpoint(conn, season, week + 1, end, start)
            if old is None or new is None:
                results.append({"id": str(run_id), "gameweek": week, "status": "missing deadline observations"})
                continue
            actual = [[code, old[1][code], new[1][code]] for code, *_ in forecasts
                      if old[1].get(code) is not None and new[1].get(code) is not None]
            actual_digest = forecast_runs.payload(conn, actual)
            conn.execute("insert into price_outcomes (forecast_id, start_taken_at, end_taken_at, actual_digest) "
                         "values (%s, %s, %s, %s) on conflict do nothing", (run_id, old[0], new[0], actual_digest))
        changes = {code: end_price - start_price for code, start_price, end_price in actual}
        sampled = [(changes[code], p) for code, _, *p in forecasts if code in changes]
        row = {"id": str(run_id), "gameweek": week, "coverage": len(sampled), "missing": len(forecasts) - len(sampled),
               "lead_seconds": interval["lead_seconds"]}
        if sampled:
            labels = np.array([int(np.sign(change)) + 1 for change, _ in sampled])
            p = np.array([p for _, p in sampled])
            row.update(log_loss=log_loss(p, labels),
                       rise_calibration=calibration_error(p[:, RISE], labels == RISE),
                       fall_calibration=calibration_error(p[:, FALL], labels == FALL))
        results.append(row)
    return results


def main() -> None:
    from fpl_nexus.config import current_season as season_now
    from fpl_nexus.db.connection import get_connection
    from fpl_nexus.evaluate.experiments import record

    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "publish", "score"])
    parser.add_argument("--prepare-artifact", action="store_true", help="run the fixed historical check when needed")
    parser.add_argument("--once", action="store_true", help="record one scheduled forecast for each verified deadline")
    args = parser.parse_args()
    if args.command == "publish":
        from fpl_nexus.api.fpl_client import FPLClient

        season = season_now()
        with get_connection() as conn:
            result = live(conn, FPLClient(), season, prepare_artifact=args.prepare_artifact, once=args.once)
            if result is None:
                return
            run_id = publish(conn, season, result)
            conn.commit()
        print(f"  [prices] recorded private shadow forecast {run_id}")
        return
    if args.command == "score":
        with get_connection() as conn:
            results = score(conn, season_now())
        print(json.dumps(results, indent=2))
        return
    with get_connection() as conn:
        report = check(conn)
        losses = {s: r["log_loss"] for s, r in report["seasons"].items()}
        record(conn, "Weekly price changes (gradient boosting)",
               "; ".join(f"{s}: log loss {v['candidate']} vs no-change {v['no_change']}, threshold {v['transfer_threshold']}"
                         for s, v in losses.items()),
               report["rule"]["verdict"].capitalize(), tuned_on="none (copied settings)", detail=report)
        conn.commit()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
