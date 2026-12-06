"""Weekly price changes (FPL Nexus): rise, fall or no change over the week after a deadline.

The plan and its rule were fixed in docs/nexus-roadmap.md ("Weekly price
changes") before any run. Inputs are known at deadline t: the window's
transfers (made before the deadline), ownership, last week's price and its
recent changes, and last gameweek's points. The archive's price for gameweek t
is recorded after the deadline, so it only defines the label: the sign of
price(t+1) - price(t).

    python -m fpl_nexus.models.prices check     # train on earlier seasons, test 2024-25 and 2025-26
    python -m fpl_nexus.models.prices publish   # chances for the week after the open deadline (about 3 minutes)

Result (6 December 2026): passed. Log loss 0.187 and 0.181 against 0.280 and
0.275 for the transfer-threshold baseline (2024-25, 2025-26); calibration error
0.002-0.004. The chances are published as information only.

Live inputs come from each player's FPL history (the archive's own source) and
the open window's transfers so far, so before the deadline the window is
incomplete and the chances firm up as it nears.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from fpl_nexus.config import MODEL_DIR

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
REPORT = Path(MODEL_DIR) / "prices-check.json"


def load(conn, last_season: str = TEST_SEASONS[-1]) -> pd.DataFrame:
    rows = conn.execute(
        """
        select season, player_code, gameweek, value, selected, transfers_in, transfers_out, minutes, total_points
        from player_gameweek_stats where season >= %s and season <= %s
        """,
        (FIRST_SEASON, last_season),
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

    return HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=200, l2_regularization=1.0, random_state=0)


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
    report = {"seasons": seasons, "rule": rule(seasons), "features": FEATURES,
              "seconds": round(time.time() - started, 1), "computed_at": datetime.now(UTC).isoformat()}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


# --- live chances --------------------------------------------------------------

MODEL_NAME = "nexus-prices-v1"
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


def current_season(client, season: str, pause: float = 0.05, log=print) -> tuple[pd.DataFrame, dict]:
    """This season's per-gameweek rows from every player's history, plus the open window."""
    bootstrap = client.bootstrap_static()
    target = next((e["id"] for e in bootstrap["events"] if e["is_next"]), None)
    if target is None:
        raise ValueError("No open deadline (the season is over).")
    elements = bootstrap["elements"]
    rows = []
    for i, element in enumerate(elements):
        rows += history_rows(season, element["code"], client.player_summary(element["id"])["history"])
        if pause:
            time.sleep(pause)
        if (i + 1) % 200 == 0:
            log(f"  [prices] histories: {i + 1} of {len(elements)}")
    rows = [r for r in rows if r["gameweek"] < target]
    latest = {}
    for r in sorted(rows, key=lambda r: r["gameweek"]):
        latest[r["player_code"]] = r["selected"]
    rows += open_window_rows(season, target, elements, int(bootstrap["total_players"]), latest)
    meta = {"target": target, "elements": {e["code"]: e for e in elements}}
    return pd.DataFrame(rows), meta


def live(conn, client, season: str, log=print) -> pd.DataFrame:
    """Chances for the week after the open deadline, from a model fitted on every season with labels."""
    current, meta = current_season(client, season, log=log)
    archive = build(load(conn))
    this_season = build(current)
    model = _gbm().fit(pd.concat([archive, this_season])[FEATURES], pd.concat([archive, this_season])["label"])
    rows = features(current)
    rows = rows[rows["gameweek"] == meta["target"]].copy()
    probabilities = _proba(model, rows[FEATURES])
    elements = meta["elements"]
    out = pd.DataFrame({
        "gameweek": meta["target"], "player_code": rows["player_code"].astype(int).to_numpy(),
        "player_id": [elements[c]["id"] for c in rows["player_code"].astype(int)],
        "player": [elements[c]["web_name"] for c in rows["player_code"].astype(int)],
        "price": [elements[c]["now_cost"] / 10 for c in rows["player_code"].astype(int)],
        "ownership": [float(elements[c]["selected_by_percent"]) for c in rows["player_code"].astype(int)],
        "net_transfers": (rows["transfers_in"] - rows["transfers_out"]).astype(int).to_numpy(),
        "p_fall": probabilities[:, FALL], "p_none": probabilities[:, NONE], "p_rise": probabilities[:, RISE],
    })
    return out.sort_values("p_rise", ascending=False).reset_index(drop=True)


def publish(conn, season: str, chances: pd.DataFrame) -> int:
    computed = datetime.now(UTC)
    gameweek = int(chances["gameweek"].iloc[0])
    conn.execute("delete from price_outlook where season = %s and gameweek = %s", (season, gameweek))
    conn.cursor().executemany(
        """
        INSERT INTO price_outlook (season, gameweek, player_id, player_code, p_fall, p_none, p_rise,
            price, ownership, net_transfers, model, computed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        [(season, gameweek, int(r.player_id), int(r.player_code), round(float(r.p_fall), 4), round(float(r.p_none), 4),
          round(float(r.p_rise), 4), float(r.price), float(r.ownership), int(r.net_transfers), MODEL_NAME, computed)
         for r in chances.itertuples()],
    )
    return len(chances)


def main() -> None:
    from fpl_nexus.config import current_season as season_now
    from fpl_nexus.db.connection import get_connection
    from fpl_nexus.evaluate.experiments import record

    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "publish"])
    args = parser.parse_args()
    if args.command == "publish":
        from fpl_nexus.api.fpl_client import FPLClient

        season = season_now()
        with get_connection() as conn:
            chances = live(conn, FPLClient(), season)
            stored = publish(conn, season, chances)
            conn.commit()
        print(f"  [prices] GW{int(chances['gameweek'].iloc[0])}: {stored} players published")
        for title, column in (("Most likely to rise", "p_rise"), ("Most likely to fall", "p_fall")):
            print(title)
            for r in chances.sort_values(column, ascending=False).head(8).itertuples():
                print(f"  {r.player:<16} £{r.price:.1f}m  {getattr(r, column):.0%}  net {r.net_transfers:+,}")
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
