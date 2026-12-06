"""The optional sequence-model experiment (blueprint 03): a GRU over recent gameweeks.

The design and the rule were fixed in docs/nexus-roadmap.md ("Sequence
model") before any run, with no tuning:

- a one-layer GRU (32 units) over each player's last LENGTH gameweeks of the
  season (deadline-safe, served bans skipped), joined with the champion's own
  features, then one dense layer (32 units) to predicted points per fixture;
- squared error, Adam, EPOCHS epochs, batch 256, seeds 0-2 averaged, trained on
  the seasons before the test season;
- the test season walk-forward: fine-tuned FINE_TUNE epochs on everything
  known before GW1 and then every BLOCK gameweeks;
- judged on the backtest's core rows against learned-hgb-v3: MAE no worse by
  more than 0.01 and a top five at least as high, or it is rejected.

Needs PyTorch (`pip install torch`), which is not a project dependency.

    python -m fpl_nexus.evaluate.sequence run --season 2025-26
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import pandas as pd

LENGTH = 8
HIDDEN = 32
EPOCHS = 12
FINE_TUNE = 3
BLOCK = 4
BATCH = 256
SEEDS = (0, 1, 2)
TRAIN_FROM = "2022-23"
# Per-gameweek inputs and the scale each is divided by.
STEP_FIELDS = (("minutes", 90.0), ("total_points", 10.0), ("goals_scored", 1.0), ("assists", 1.0),
               ("expected_goals", 1.0), ("expected_assists", 1.0), ("bps", 30.0), ("saves", 5.0),
               ("fixture_count", 1.0))
STEP_DIM = len(STEP_FIELDS) + 1          # plus a played flag
REPORT = Path("data/models/sequence-experiment.json")
FORECASTS = Path("data/models/sequence-forecasts.pkl")


def _known(row: dict, deadline) -> bool:
    available = row.get("available_at")
    return available is None or deadline is None or available <= deadline


def step_vector(row: dict) -> list[float]:
    values = [float(row.get(name) or 0.0) / scale for name, scale in STEP_FIELDS]
    return [*values, 1.0 if (row.get("minutes") or 0) > 0 else 0.0]


def sequences(season_data: dict, examples: list[dict]) -> np.ndarray:
    """(examples, LENGTH, STEP_DIM): each example's last LENGTH known gameweeks of the season, oldest first, zero-padded."""
    history = defaultdict(list)
    for row in season_data["rows"]:
        if not row.get("suspended"):
            history[row["player_code"]].append(row)
    for rows in history.values():
        rows.sort(key=lambda r: r["gameweek"])
    out = np.zeros((len(examples), LENGTH, STEP_DIM), dtype=np.float32)
    for i, example in enumerate(examples):
        deadline = example.get("deadline_time")
        past = [r for r in history.get(example["player_code"], [])
                if r["gameweek"] < example["gameweek"] and _known(r, deadline)][-LENGTH:]
        for j, row in enumerate(past):
            out[i, LENGTH - len(past) + j] = step_vector(row)
    return out


def static_matrix(examples: list[dict]) -> np.ndarray:
    from fpl_nexus.advisor.features import FEATURES

    return np.array([[float(e[f]) for f in FEATURES] for e in examples], dtype=np.float32)


def build(season_data: dict, examples: list[dict]) -> dict:
    return {"seq": sequences(season_data, examples), "static": static_matrix(examples),
            "y": np.array([float(e["target_points"]) for e in examples], dtype=np.float32)}


def _net(static_dim: int):
    import torch
    from torch import nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.gru = nn.GRU(STEP_DIM, HIDDEN, batch_first=True)
            self.head = nn.Sequential(nn.Linear(HIDDEN + static_dim, HIDDEN), nn.ReLU(), nn.Linear(HIDDEN, 1))

        def forward(self, seq, static):
            _, state = self.gru(seq)
            return self.head(torch.cat([state[-1], static], dim=1)).squeeze(1)

    return Net()


def fit_scaler(static: np.ndarray) -> dict:
    """Standardisation from the training rows, and which features ever go missing there.

    The champion's trees take missing features natively; a network cannot, so
    a missing value becomes the training mean plus a missing flag.
    """
    mean = np.nanmean(static, axis=0)
    spread = np.nanstd(static, axis=0)
    spread[~(spread > 1e-6)] = 1.0
    return {"mean": np.nan_to_num(mean), "spread": spread, "flags": np.flatnonzero(np.isnan(static).any(axis=0))}


def prepare(static: np.ndarray, scaler: dict) -> np.ndarray:
    z = np.nan_to_num((static - scaler["mean"]) / scaler["spread"])
    flags = np.isnan(static[:, scaler["flags"]]).astype(np.float32)
    return np.concatenate([z, flags], axis=1).astype(np.float32)


def train(model, data: dict, scaler: dict, epochs: int, seed: int, optimizer=None):
    import torch

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    seq = torch.from_numpy(data["seq"])
    static = torch.from_numpy(prepare(data["static"], scaler))
    y = torch.from_numpy(data["y"])
    optimizer = optimizer or torch.optim.Adam(model.parameters(), lr=1e-3)
    model.train()
    for _ in range(epochs):
        order = rng.permutation(len(y))
        for start in range(0, len(y), BATCH):
            batch = torch.from_numpy(order[start:start + BATCH])
            optimizer.zero_grad()
            loss = torch.mean((model(seq[batch], static[batch]) - y[batch]) ** 2)
            loss.backward()
            optimizer.step()
    return optimizer


def predict(model, data: dict, scaler) -> np.ndarray:
    import torch

    model.eval()
    with torch.no_grad():
        return model(torch.from_numpy(data["seq"]), torch.from_numpy(prepare(data["static"], scaler))).numpy()


def concat(parts: list[dict]) -> dict:
    return {key: np.concatenate([p[key] for p in parts]) for key in ("seq", "static", "y")}


def walk_forward(learned_data: dict, season: str, log=print) -> pd.DataFrame:
    """GRU forecasts for every example of `season`, seeds averaged, refreshed every BLOCK gameweeks."""
    import pandas as pd
    import torch

    from fpl_nexus.advisor.features import known_before

    torch.set_num_threads(max(1, torch.get_num_threads()))
    past_seasons = [s for s in sorted(learned_data) if TRAIN_FROM <= s < season]
    past = concat([build(learned_data[s], learned_data[s]["examples"]) for s in past_seasons])
    scaler = fit_scaler(past["static"])
    width = past["static"].shape[1] + len(scaler["flags"])
    examples = learned_data[season]["examples"]
    weeks = sorted({e["gameweek"] for e in examples})
    blocks = [weeks[i:i + BLOCK] for i in range(0, len(weeks), BLOCK)]
    predictions = np.zeros(len(examples))
    index = {id(e): i for i, e in enumerate(examples)}
    for seed in SEEDS:
        model = _net(width)
        optimizer = train(model, past, scaler, EPOCHS, seed)
        for block in blocks:
            cutoff = min(e.get("deadline_time") for e in examples if e["gameweek"] == block[0])
            known = [e for e in examples if e["gameweek"] < block[0] and known_before(e, cutoff)]
            data = concat([past, build(learned_data[season], known)]) if known else past
            optimizer = train(model, data, scaler, FINE_TUNE, seed + 100 * block[0], optimizer)
            targets = [e for e in examples if e["gameweek"] in block]
            for example, value in zip(targets, predict(model, build(learned_data[season], targets), scaler)):
                predictions[index[id(example)]] += float(value) / len(SEEDS)
        log(f"  [sequence] seed {seed} done")
    return pd.DataFrame({"player_code": [e["player_code"] for e in examples],
                         "gameweek": [e["gameweek"] for e in examples], "gru": predictions})


def judge(conn, learned_data: dict, season: str, log=print) -> dict:
    """The fixed rule on the backtest's core rows."""
    from fpl_nexus.evaluate.backtest import (
        MAE_MARGIN,
        accuracy,
        load_tables,
        ranking,
        ranking_summary,
    )

    frame = walk_forward(learned_data, season, log)
    FORECASTS.parent.mkdir(parents=True, exist_ok=True)
    frame.to_pickle(FORECASTS.with_name(f"sequence-forecasts-{season}.pkl"))
    if frame["gru"].isna().any():
        raise ValueError("The sequence model produced missing forecasts.")
    tables, _ = load_tables(conn, learned_data, [season], log=log)
    table = tables[season].merge(frame, on=["player_code", "gameweek"], how="left")
    core = table[table["core"]]
    missing = int(core["gru"].isna().sum())
    core = core[core["gru"].notna()]
    metrics = accuracy(core, ["learned", "gru"])
    ranks = ranking_summary(ranking(learned_data[season]["rows"], core, ["learned", "gru"]))
    tests = {"error": metrics["gru"]["all"]["mae"] <= metrics["learned"]["all"]["mae"] + MAE_MARGIN,
             "top_five": ranks["gru"]["return"] >= ranks["learned"]["return"]}
    return {"season": season, "rows": len(core), "rows_without_gru": missing,
            "mae": {"learned": metrics["learned"]["all"]["mae"], "gru": metrics["gru"]["all"]["mae"]},
            "regular_mae": {"learned": metrics["learned"]["regular"]["mae"], "gru": metrics["gru"]["regular"]["mae"]},
            "top_five": {"learned": ranks["learned"]["return"], "gru": ranks["gru"]["return"]},
            "top_five_minus_learned_95": ranks["gru"].get("minus_incumbent_95"),
            "tests": tests, "passed": all(tests.values()),
            "verdict": "forward to the full backtest as an ensemble input" if all(tests.values()) else "rejected"}


def main() -> None:
    parser = argparse.ArgumentParser(description="The optional GRU sequence-model experiment.")
    parser.add_argument("command", choices=["run"])
    parser.add_argument("--season", default="2025-26")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.advisor.features import load_dataset
    from fpl_nexus.db.connection import get_connection
    from fpl_nexus.evaluate.experiments import record

    with get_connection() as conn:
        learned_data = load_dataset(conn)
        result = judge(conn, learned_data, args.season)
        record(conn, f"Sequence model (GRU) on {args.season}",
               f"MAE {result['mae']['gru']} vs {result['mae']['learned']}; "
               f"top five {result['top_five']['gru']} vs {result['top_five']['learned']}",
               "Passed: forward to the full backtest" if result["passed"] else "Rejected",
               tuned_on="none (fixed design)", detail=result)
        conn.commit()
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps({**result, "computed_at": datetime.now(UTC).isoformat()}, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
