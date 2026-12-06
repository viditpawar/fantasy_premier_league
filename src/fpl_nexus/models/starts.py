"""Start model (FPL Nexus): starting, coming off the bench, or not appearing.

The phase 2 minutes classifier predicts 0, 1-59 and 60+ minutes, which treats
"played 60" as "started". This model predicts, for one fixture:

    p_start, p_sub (appears from the bench), p_none
    p60_start, p60_sub      chance of 60+ minutes given each kind of appearance
    minutes_start, minutes_sub  expected minutes given each

and the minutes classes follow: p_full = p_start * p60_start + p_sub * p60_sub,
p_short = p_start + p_sub - p_full, p_none as is.

Labels are FPL's `starts` from 2022-23 GW16; before that, 60+ minutes stands in
(see players.load_rows), so fits on older seasons carry some label noise. The
inputs and boosting settings are the minutes classifier's, copied, not tuned.

    python -m fpl_nexus.models.starts evaluate   # against the classifier (about 2 minutes)
    python -m fpl_nexus.models.starts publish    # the open gameweek's chances, for the website

Every publish is also appended to `minutes_forecasts` (never updated or
deleted), with its deadline, model, an artifact fingerprint and the data
snapshot; `nexus_minutes` holds only the latest for the website. Evaluations
read the ledger through `latest_before`: the last forecast generated and
recorded before each deadline (audit V1).

Result (6 December 2026): the 0/1-59/60+ chances equal the classifier's (log-loss
gain 0.0000-0.0001, the rule needed 0.002), so Nexus's points keep the
classifier. The start chances are well calibrated (error 0.005-0.010), so they are
published as a shadow output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR
from fpl_nexus.models.players import MINUTES_FEATURES

MODEL_NAME = "nexus-starts-v1"
REPORT = "nexus-starts-report.json"
BLOCK = 4                                   # gameweeks per refit in the evaluation
SEASONS = ("2024-25", "2025-26")            # rule seasons; the current season is reported too
MARGIN = 0.002                              # log-loss gain needed to replace the classifier
CALIBRATION_LIMIT = 0.02
NONE, SUB, START = 0, 1, 2


def appearance_class(frame: pd.DataFrame) -> np.ndarray:
    """0: no appearance, 1: substitute appearance, 2: start."""
    played = frame["minutes"].to_numpy() > 0
    started = frame["started"].to_numpy() > 0
    return np.where(~played, NONE, np.where(started, START, SUB))


def _classifier(**extra):
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200, l2_regularization=1.0,
        categorical_features=[MINUTES_FEATURES.index("position")], random_state=0, **extra)


def fit(frame: pd.DataFrame) -> dict:
    """Appearance classes, 60+ given a start, and minutes given each appearance."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    X = frame[MINUTES_FEATURES]
    labels = appearance_class(frame)
    appearance = _classifier().fit(X, labels)
    starts = labels == START
    full_given_start = _classifier().fit(X[starts], (frame["minutes"].to_numpy()[starts] >= 60).astype(int))
    minutes_given_start = HistGradientBoostingRegressor(
        max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200, l2_regularization=1.0,
        categorical_features=[MINUTES_FEATURES.index("position")], random_state=0,
    ).fit(X[starts], frame["minutes"].to_numpy()[starts])
    subs = frame[labels == SUB]
    by_position = subs.groupby("position")["minutes"]
    return {
        "appearance": appearance, "full_given_start": full_given_start, "minutes_given_start": minutes_given_start,
        # Substitute appearances are short and similar for everyone: a rate per position is enough.
        "p60_sub": (subs["minutes"] >= 60).groupby(subs["position"]).mean().to_dict(),
        "minutes_sub": by_position.mean().to_dict(),
        "p60_sub_all": float((subs["minutes"] >= 60).mean()) if len(subs) else 0.0,
        "minutes_sub_all": float(subs["minutes"].mean()) if len(subs) else 20.0,
    }


def predict(bundle: dict, frame: pd.DataFrame) -> pd.DataFrame:
    X = frame[MINUTES_FEATURES]
    raw = bundle["appearance"].predict_proba(X)
    classes = np.zeros((len(frame), 3))
    classes[:, bundle["appearance"].classes_] = raw
    full = bundle["full_given_start"]
    p60_start = full.predict_proba(X)[:, list(full.classes_).index(1)] if 1 in full.classes_ else np.zeros(len(frame))
    position = frame["position"].to_numpy()
    p60_sub = np.array([bundle["p60_sub"].get(p, bundle["p60_sub_all"]) for p in position])
    minutes_sub = np.array([bundle["minutes_sub"].get(p, bundle["minutes_sub_all"]) for p in position])
    minutes_start = np.clip(bundle["minutes_given_start"].predict(X), 1, 90)
    out = pd.DataFrame({
        "p_none": classes[:, NONE], "p_sub": classes[:, SUB], "p_start": classes[:, START],
        "p60_start": p60_start, "p60_sub": p60_sub,
        "minutes_start": minutes_start, "minutes_sub": minutes_sub,
    }, index=frame.index)
    out["p_full"] = out["p_start"] * out["p60_start"] + out["p_sub"] * out["p60_sub"]
    out["p_short"] = (out["p_start"] + out["p_sub"] - out["p_full"]).clip(lower=0)
    out["expected_minutes"] = out["p_start"] * out["minutes_start"] + out["p_sub"] * out["minutes_sub"]
    return out


# --- evaluation --------------------------------------------------------------


def _log_loss(probabilities: np.ndarray, labels: np.ndarray) -> float:
    chosen = probabilities[np.arange(len(labels)), labels]
    return float(-np.mean(np.log(np.clip(chosen, 1e-12, 1))))


def _brier(probabilities: np.ndarray, labels: np.ndarray) -> float:
    observed = np.eye(probabilities.shape[1])[labels]
    return float(((probabilities - observed) ** 2).sum(axis=1).mean())


def calibration(predicted: np.ndarray, observed: np.ndarray) -> dict:
    """Ten equal-width bins: the count-weighted gap between predicted and observed."""
    table, gap = [], 0.0
    for low in np.arange(0, 1, 0.1):
        mask = (predicted >= low) & (predicted < low + 0.1 + (1e-9 if low >= 0.9 else 0))
        if mask.sum():
            p, o = float(predicted[mask].mean()), float(observed[mask].mean())
            table.append({"bin": f"{low:.1f}", "count": int(mask.sum()), "predicted": round(p, 3), "observed": round(o, 3)})
            gap += mask.sum() * abs(p - o)
    return {"error": round(gap / max(len(predicted), 1), 4), "bins": table}


def season_rows(frame: pd.DataFrame, season: str) -> pd.DataFrame:
    """Single-fixture rows of a season whose start is recorded (labels are exact)."""
    rows = frame[(frame["season"] == season) & (frame["fixture_count"] == 1)]
    return rows[rows["starts"].notna()]


def walk_forward(frame: pd.DataFrame, season: str, block: int = BLOCK) -> pd.DataFrame:
    """Both models refitted every `block` gameweeks at that block's first deadline."""
    from joblib import Parallel, delayed

    from fpl_nexus.models import match
    from fpl_nexus.models.components import fit_minutes, predict_minutes

    single = frame[frame["fixture_count"] == 1]
    target = season_rows(frame, season)
    earlier = single[single["season"] < season]
    weeks = sorted(target["gameweek"].unique())
    blocks = [weeks[i:i + block] for i in range(0, len(weeks), block)]

    def one(gameweeks):
        rows = target[target["gameweek"].isin(gameweeks)]
        cutoff = rows["deadline"].min()
        known = single[(single["season"] == season) & (single["kickoff"] + match.RESULT_DELAY_DAYS < cutoff)]
        train = pd.concat([earlier, known])
        old = pd.DataFrame(predict_minutes(fit_minutes(train), rows), index=rows.index,
                           columns=["old_none", "old_short", "old_full"])
        return old.join(predict(fit(train), rows))

    parts = Parallel(n_jobs=-1)(delayed(one)(b) for b in blocks)
    return target.join(pd.concat(parts), how="inner")


def season_report(result: pd.DataFrame) -> dict:
    minutes = result["minutes"].to_numpy()
    classes = np.where(minutes <= 0, 0, np.where(minutes < 60, 1, 2))
    old = result[["old_none", "old_short", "old_full"]].to_numpy()
    new = result[["p_none", "p_short", "p_full"]].to_numpy()
    appearance = appearance_class(result)
    started = (appearance == START).astype(float)
    start_rows = appearance == START
    played_minutes = result["minutes"].to_numpy()
    return {
        "rows": len(result),
        "minutes_classes": {
            "log_loss": {"classifier": round(_log_loss(old, classes), 4), "start_model": round(_log_loss(new, classes), 4)},
            "brier": {"classifier": round(_brier(old, classes), 4), "start_model": round(_brier(new, classes), 4)},
        },
        "appearance": {
            "log_loss": round(_log_loss(result[["p_none", "p_sub", "p_start"]].to_numpy(), appearance), 4),
            "start_brier": round(float(((result["p_start"] - started) ** 2).mean()), 4),
            # What the classifier implies when 60+ is read as "starts".
            "start_brier_if_60_means_start": round(float(((result["old_full"] - started) ** 2).mean()), 4),
            "start_rate": round(float(started.mean()), 4),
            "predicted_start_rate": round(float(result["p_start"].mean()), 4),
            "sub_rate": round(float((appearance == SUB).mean()), 4),
            "predicted_sub_rate": round(float(result["p_sub"].mean()), 4),
        },
        "start_calibration": calibration(result["p_start"].to_numpy(), started),
        "p60_given_start_calibration": calibration(result.loc[start_rows, "p60_start"].to_numpy(),
                                                   (played_minutes[start_rows] >= 60).astype(float)),
        "expected_minutes_mae": round(float(np.abs(result["expected_minutes"] - played_minutes).mean()), 3),
        "minutes_given_start_mae": round(float(np.abs(result.loc[start_rows, "minutes_start"]
                                                       - played_minutes[start_rows]).mean()), 3),
    }


def rule(report: dict) -> dict:
    gains = {s: report["seasons"][s]["minutes_classes"]["log_loss"]["classifier"]
             - report["seasons"][s]["minutes_classes"]["log_loss"]["start_model"] for s in SEASONS}
    calibrated = all(part["start_calibration"]["error"] < CALIBRATION_LIMIT for part in report["seasons"].values())
    return {"publish_start_chances": calibrated,
            "replace_classifier_in_nexus": all(g >= MARGIN for g in gains.values()),
            "log_loss_gain": {s: round(g, 4) for s, g in gains.items()}}


def evaluate(conn, log=print) -> dict:
    from fpl_nexus.models.components import Settings
    from fpl_nexus.models.nexus import prepare

    started = time.time()
    data = prepare(conn, Settings())
    current = max(data.frame["season"])
    report = {"model": MODEL_NAME, "block": BLOCK, "seasons": {}}
    for season in (*SEASONS, current):
        log(f"{season}: refitting both models every {BLOCK} gameweeks...")
        report["seasons"][season] = season_report(walk_forward(data.frame, season))
    report["rule"] = rule(report)
    report["seconds"] = round(time.time() - started, 1)
    return report


# --- live chances ------------------------------------------------------------


def live(conn, settings=None) -> dict:
    """Start chances for every current player before the open deadline (news not included)."""
    from datetime import UTC, datetime

    from fpl_nexus.models import match
    from fpl_nexus.models.components import Settings
    from fpl_nexus.models.nexus import features
    from fpl_nexus.models.players import history_features, load_rows

    settings = settings or Settings()
    generated_at = datetime.now(UTC)
    now = match._days(generated_at)
    matches = match.load_matches(conn)
    season = max(matches.season)
    target = match.open_gameweek(matches, season, now)
    if target is None:
        return {"season": season, "target": None}
    rows = load_rows(conn, matches)
    players = pd.DataFrame(conn.execute(
        """select p.code, p.web_name, p.element_type, p.now_cost, p.team_id
           from players p where p.season = %s and p.element_type between 1 and 4""", (season,),
    ).fetchall(), columns=["player_code", "name", "position", "now_cost", "team_id"])
    queries = pd.DataFrame({"query_id": players.index, "player_code": players["player_code"], "time": now})
    frame = players.join(history_features(rows, queries, settings.history))
    frame["price"] = frame["price"].fillna(frame["now_cost"] / 10)
    frame["season_week"] = target
    single = features(rows, settings)
    single = single[(single["fixture_count"] == 1) & (single["kickoff"] + match.RESULT_DELAY_DAYS < now)]
    chances = predict(fit(single), frame)
    deadline = conn.execute("select deadline_time from gameweeks where season = %s and id = %s",
                            (season, int(target))).fetchone()
    snapshot = conn.execute("select completed_at from data_refresh_status where season = %s", (season,)).fetchone()
    fixtures: dict[int, list[int]] = {}
    for fixture, home, away in conn.execute(
            "select id, team_h, team_a from fixtures where season = %s and gameweek = %s order by id",
            (season, int(target))).fetchall():
        fixtures.setdefault(home, []).append(fixture)
        fixtures.setdefault(away, []).append(fixture)
    out = frame.join(chances)
    out["fixture_ids"] = [fixtures.get(int(t), []) for t in out["team_id"]]
    return {"season": season, "target": int(target), "players": out, "generated_at": generated_at,
            "deadline": deadline[0] if deadline else None, "data_snapshot": snapshot[0] if snapshot else None,
            "artifact": artifact(settings, single)}


def artifact(settings, training: pd.DataFrame) -> str:
    """A fingerprint of what the forecast came from: model, settings and training rows."""
    latest = str(training["kickoff"].max()) if len(training) else "none"
    text = f"{MODEL_NAME}|{settings!r}|{len(training)}|{latest}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def latest_before(rows: list[dict], deadline) -> dict[int, dict]:
    """Per player, the last forecast generated and recorded strictly before `deadline`.

    Ties on `generated_at` cannot happen (it is part of the key); rows at or
    after the deadline never qualify, whenever they were made.
    """
    chosen: dict[int, dict] = {}
    for row in rows:
        if row["generated_at"] >= deadline or row["recorded_at"] >= deadline:
            continue
        best = chosen.get(row["player_code"])
        if best is None or row["generated_at"] > best["generated_at"]:
            chosen[row["player_code"]] = row
    return chosen


def publish(conn, result: dict) -> dict:
    """Append the forecast to the ledger, then make it the website's latest. The caller commits.

    Both writes are in the caller's transaction, so the website never shows a
    forecast the ledger does not hold. Nothing is written once the deadline has
    passed.
    """
    from datetime import UTC, datetime

    if result["target"] is None:
        return {"published": 0, "reason": "no open deadline"}
    if result.get("deadline") is None or datetime.now(UTC) >= result["deadline"]:
        return {"published": 0, "reason": f"GW{result['target']} deadline unknown or passed"}
    table = result["players"]
    conn.cursor().executemany(
        """insert into minutes_forecasts (season, gameweek, player_code, generated_at, deadline_time, model,
               artifact, data_snapshot, fixture_ids, fixture_count, p_start, p_sub, p_none, p60, p60_start,
               minutes_start, minutes_sub, expected_minutes)
           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        [(result["season"], result["target"], int(r.player_code), result["generated_at"], result["deadline"],
          MODEL_NAME, result["artifact"], result.get("data_snapshot"), list(r.fixture_ids), len(r.fixture_ids),
          round(float(r.p_start), 4), round(float(r.p_sub), 4), round(float(r.p_none), 4),
          round(float(r.p_full), 4), round(float(r.p60_start), 4), round(float(r.minutes_start), 1),
          round(float(r.minutes_sub), 1), round(float(r.expected_minutes), 1))
         for r in table.itertuples()],
    )
    # The latest view: replaced, because the ledger above keeps the history.
    conn.execute("delete from nexus_minutes where season = %s", (result["season"],))
    conn.cursor().executemany(
        """insert into nexus_minutes (season, gameweek, player_code, model, p_start, p_sub, p_none,
               p60_start, minutes_start, expected_minutes)
           values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        [(result["season"], result["target"], int(r.player_code), MODEL_NAME, round(float(r.p_start), 4),
          round(float(r.p_sub), 4), round(float(r.p_none), 4), round(float(r.p60_start), 4),
          round(float(r.minutes_start), 1), round(float(r.expected_minutes), 1))
         for r in table.itertuples()],
    )
    return {"published": len(table), "gameweek": result["target"]}


def _print(report: dict) -> None:
    for season, part in report["seasons"].items():
        mc, ap = part["minutes_classes"], part["appearance"]
        print(f"\n{season}: {part['rows']} player-fixtures")
        print(f"  0/1-59/60+ log loss: classifier {mc['log_loss']['classifier']}, start model {mc['log_loss']['start_model']}"
              f" (Brier {mc['brier']['classifier']} vs {mc['brier']['start_model']})")
        print(f"  start chance: Brier {ap['start_brier']} (reading 60+ as a start: {ap['start_brier_if_60_means_start']}),"
              f" calibration error {part['start_calibration']['error']}")
        print(f"  start rate {ap['start_rate']} predicted {ap['predicted_start_rate']};"
              f" sub rate {ap['sub_rate']} predicted {ap['predicted_sub_rate']}")
        print(f"  60+ given a start: calibration error {part['p60_given_start_calibration']['error']};"
              f" minutes given a start MAE {part['minutes_given_start_mae']}; expected minutes MAE {part['expected_minutes_mae']}")
    r = report["rule"]
    print(f"\nRule: publish start chances {r['publish_start_chances']}; replace the classifier in Nexus "
          f"{r['replace_classifier_in_nexus']} (log-loss gain {r['log_loss_gain']}, needs {MARGIN} in each)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("evaluate", help="compare with the minutes classifier and save the report")
    sub.add_parser("publish", help="publish the open gameweek's start chances")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.db.connection import get_connection

    if args.command == "publish":
        with get_connection() as conn:
            result = live(conn)
            outcome = publish(conn, result)
            conn.commit()
        if result["target"] is not None:
            top = result["players"].sort_values("p_start", ascending=False)
            doubts = top[(top["p_start"].between(0.35, 0.65)) & (top["now_cost"] >= 60)].head(10)
            print(f"{MODEL_NAME}: GW{result['target']} start chances published for {outcome['published']} players")
            print("  coin flips priced £6.0m+: " + ", ".join(f"{r.name} {r.p_start:.0%}" for r in doubts.itertuples()))
        else:
            print(outcome)
        return

    if args.command == "evaluate":
        with get_connection() as conn:
            report = evaluate(conn)
        path = Path(MODEL_DIR) / REPORT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        _print(report)
        print(f"Saved to {path} ({report['seconds']} s)")


if __name__ == "__main__":
    main()
