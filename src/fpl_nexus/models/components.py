"""Component estimators and the expected-points assembly (FPL Nexus phase 2).

Each part of FPL scoring gets its own estimate per player and fixture (see
`players.py` for the history features and `scoring.py` for the rules). Rates
are shrunk towards position averages computed from matches known before the
deadline, so every number here is available at that deadline.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import nbinom, poisson

from fpl_nexus.models.match import RESULT_DELAY_DAYS
from fpl_nexus.models.players import MINUTES_FEATURES, HistorySettings
from fpl_nexus.models.scoring import DEF, FWD, GKP, MID, Rules

POSITIONS = (GKP, DEF, MID, FWD)
PRIOR_WINDOW_DAYS = 730
# Defensive contributions exist from 2025-26. Until any are known, use these
# per-90 counts as the position averages (rough 2025-26 levels; only the first
# gameweek of 2025-26 relies on them).
FALLBACK_DEFENSIVE_PER_90 = {DEF: 9.0, MID: 7.0, FWD: 3.5}
FALLBACK_DISPERSION = 6.0
MIN_DISPERSION_ROWS = 300


@dataclass(frozen=True)
class Settings:
    history: HistorySettings = field(default_factory=HistorySettings)
    # Prior weights, tuned on 2022-23 to 2024-25 (goal, assist, bonus and save
    # deviance given actual minutes); defensive and minutes weights are not tuned.
    share_strength: float = 10.0    # team-goal exposure worth of prior for goal/assist shares
    rate_strength: float = 20.0     # 90s worth of prior for per-90 rates
    defensive_strength: float = 4.0  # 90s worth of prior for defensive contributions
    minutes_strength: float = 3.0   # 60+ appearances worth of prior for minutes when playing


# --- position averages at a deadline ----------------------------------------


def _price_prior(frame: pd.DataFrame, value: str) -> dict[int, tuple[float, float]]:
    """log(share) = a + b log(price) per position, from established players.

    A fit in logs follows the geometric mean, which sits below the average, so
    the level is then reset to reproduce the group's actual total.
    """
    result = {}
    for position, group in frame.groupby("position"):
        totals = group.groupby(["season", "player_code"]).agg(
            share=(value, "sum"), exposure=("exposure_row", "sum"), price=("value", "mean")
        )
        totals = totals[(totals["exposure"] > 5) & (totals["price"] > 0)]
        share = totals["share"] / totals["exposure"]
        if len(totals) < 10 or (share <= 0).all():
            mean = group[value].sum() / max(group["exposure_row"].sum(), 1e-9)
            result[position] = (np.log(max(mean, 1e-4)), 0.0)
            continue
        floor = max(share[share > 0].min(), 1e-3)
        log_price = np.log(totals["price"] / 10)
        b, a = np.polyfit(log_price, np.log(share.clip(lower=floor)), 1, w=np.sqrt(totals["exposure"]))
        fitted = np.exp(a + b * log_price) * totals["exposure"]
        a += np.log(totals["share"].sum() / fitted.sum())
        result[position] = (float(a), float(b))
    return result


def priors(rows: pd.DataFrame, cutoff: float, settings: Settings) -> dict:
    """Position averages from matches known before `cutoff` (last two years)."""
    known = rows[(rows["kickoff"] + RESULT_DELAY_DAYS < cutoff) & (cutoff - rows["kickoff"] <= PRIOR_WINDOW_DAYS)]
    weight = settings.history.xg_weight
    known = known.assign(
        min90=known["minutes"].fillna(0) / 90,
        goals_blend=np.where(known["xg"].isna(), known["goals"], weight * known["xg"] + (1 - weight) * known["goals"]),
        assists_blend=np.where(known["xa"].isna(), known["assists"], weight * known["xa"] + (1 - weight) * known["assists"]),
        team_blend=np.where(known["team_xg"].isna(), known["team_goals"],
                            weight * known["team_xg"] + (1 - weight) * known["team_goals"]),
    )
    known = known.assign(exposure_row=known["team_blend"] * known["min90"] / known["fixture_count"].clip(lower=1))
    played = known[known["minutes"] > 0]
    result: dict = {"goal_share": _price_prior(played, "goals_blend"),
                    "assist_share": _price_prior(played, "assists_blend")}
    # FPL credits assists that expected assists miss (rebounds, penalties won),
    # so blended shares are rescaled to the league's actual totals.
    for name, blend in (("goal_scale", "goals_blend"), ("assist_scale", "assists_blend")):
        actual = played[name.split("_")[0] + "s"].sum()
        result[name] = float(actual / played[blend].sum()) if played[blend].sum() > 0 else 1.0
    per90 = {}
    for name in ("saves", "yellow", "red", "bonus", "bps", "own_goals", "penalties_saved", "penalties_missed"):
        per90[name] = {
            position: float(group[name].sum() / max(group["min90"].sum(), 1e-9))
            for position, group in played.groupby("position")
        }
    result["per90"] = per90
    full = played[played["minutes"] / played["fixture_count"].clip(lower=1) >= 60]
    single = played[played["fixture_count"] == 1]
    clubs = single.drop_duplicates(["season", "fixture_id", "club"])
    result["goals_per_match"] = float(clubs["team_blend"].mean()) if len(clubs) else 1.4
    result["full_minutes"] = float(full["minutes"].sum() / max((full["fixture_count"]).sum(), 1)) if len(full) else 88.0
    short = single[single["minutes"] < 60]
    result["short_minutes"] = float(short["minutes"].mean()) if len(short) else 20.0
    # Defensive contributions: per-90 means and negative-binomial dispersion.
    defensive = single[~single["defensive"].isna() & (single["minutes"] >= 60)]
    result["defensive_per90"], result["dispersion"] = {}, {}
    for position in (DEF, MID, FWD):
        group = defensive[defensive["position"] == position]
        if len(group) < MIN_DISPERSION_ROWS:
            result["defensive_per90"][position] = FALLBACK_DEFENSIVE_PER_90[position]
            result["dispersion"][position] = FALLBACK_DISPERSION
            continue
        result["defensive_per90"][position] = float(group["defensive"].sum() / group["min90"].sum())
        # Dispersion around each player's own mean (between-player spread
        # removed), by moments: variance = mean + mean^2 / dispersion. The
        # sample variance (n - 1) avoids understating the spread of players
        # with few matches, which made threshold hits too rare.
        stats = group.groupby("player_code")["defensive"].agg(["mean", "var", "count"])
        stats = stats[stats["count"] >= 2]
        excess = ((stats["var"] - stats["mean"]) * stats["count"]).sum()
        result["dispersion"][position] = (
            float(np.clip((stats["mean"] ** 2 * stats["count"]).sum() / excess, 1.0, 100.0)) if excess > 0 else 100.0
        )
    return result


# --- minutes -----------------------------------------------------------------


def minutes_class(minutes: pd.Series) -> np.ndarray:
    """0: did not play, 1: 1-59 minutes, 2: 60 or more."""
    return np.where(minutes <= 0, 0, np.where(minutes < 60, 1, 2))


def fit_minutes(frame: pd.DataFrame):
    """Gradient-boosted chances of 0, 1-59 and 60+ minutes in a single fixture."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    model = HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200,
        l2_regularization=1.0, categorical_features=[MINUTES_FEATURES.index("position")], random_state=0,
    )
    model.fit(frame[MINUTES_FEATURES], minutes_class(frame["minutes"]))
    return model


def predict_minutes(model, frame: pd.DataFrame) -> np.ndarray:
    """(n, 3) probabilities of 0, 1-59 and 60+ minutes."""
    probabilities = model.predict_proba(frame[MINUTES_FEATURES])
    full = np.zeros((len(frame), 3))
    full[:, model.classes_] = probabilities
    return full


def naive_minutes(frame: pd.DataFrame) -> np.ndarray:
    """Last five appearances' class shares, smoothed: the minutes baseline."""
    counts = np.stack([frame["dnp_last5"], frame["sub_last5"], frame["full_last5"]], axis=1)
    counts = np.nan_to_num(counts, nan=1 / 3) * 5 + 0.5
    return counts / counts.sum(axis=1, keepdims=True)


# --- expected points ----------------------------------------------------------


def expected_floor(mean: np.ndarray, divisor: int, top: int = 30) -> np.ndarray:
    """E[floor(X / divisor)] for X ~ Poisson(mean)."""
    values = np.arange(top + 1)
    pmf = poisson.pmf(values[None, :], np.asarray(mean, dtype=float)[:, None])
    return pmf @ (values // divisor)


def defensive_hit(mean: np.ndarray, threshold: np.ndarray, dispersion: np.ndarray) -> np.ndarray:
    """P(count >= threshold) for a negative binomial count with this mean."""
    mean = np.maximum(np.asarray(mean, dtype=float), 1e-9)
    p = dispersion / (dispersion + mean)
    return np.where(threshold > 0, nbinom.sf(threshold - 1, dispersion, p), 0.0)


def shrunk_rates(frame: pd.DataFrame, prior: dict, settings: Settings) -> pd.DataFrame:
    """Per-player shares and per-90 rates, shrunk towards position averages."""
    position = frame["position"].to_numpy()
    price = frame["price"].fillna(frame.groupby("position")["price"].transform("median")).fillna(5.0).to_numpy()

    def price_share(table):
        a = np.array([table.get(p, (np.log(1e-3), 0.0))[0] for p in position])
        b = np.array([table.get(p, (np.log(1e-3), 0.0))[1] for p in position])
        return np.exp(a + b * np.log(np.clip(price, 3.5, 16.0)))

    k_share, k_rate = settings.share_strength, settings.rate_strength
    out = pd.DataFrame(index=frame.index)
    out["goal_share"] = (frame["goals_sum"] + k_share * price_share(prior["goal_share"])) / (frame["exposure"] + k_share)
    out["assist_share"] = (frame["assists_sum"] + k_share * price_share(prior["assist_share"])) / (frame["exposure"] + k_share)
    for name, column in (("saves", "saves_sum"), ("yellow", "yellow_sum"), ("bonus", "bonus_sum"), ("bps", "bps_sum")):
        base = np.array([prior["per90"][name].get(p, 0.0) for p in position])
        out[f"{name}90"] = (frame[column] + k_rate * base) / (frame["min90"] + k_rate)
    base = np.array([prior["defensive_per90"].get(p, 0.0) for p in position])
    k_def = settings.defensive_strength
    out["defensive90"] = (frame["defensive_sum"] + k_def * base) / (frame["def_min90"] + k_def)
    # Gamma shape of that rate's estimate: a short record means a wider spread.
    out["defensive_shape"] = frame["defensive_sum"] + k_def * base
    k_min = settings.minutes_strength
    out["full_minutes"] = (frame["full_minutes"] + k_min * prior["full_minutes"]) / (frame["full_count"] + k_min)
    # The club's usual expected goals against, to scale a goalkeeper's saves.
    out["against_avg"] = (frame["against_sum"] + k_rate * prior["goals_per_match"]) / (frame["count"] + k_rate)
    return out


def expected_points(
    fixtures: pd.DataFrame, rates: pd.DataFrame, minutes: np.ndarray, prior: dict, rules: Rules
) -> pd.DataFrame:
    """Expected points by component for player-fixture rows.

    `fixtures` holds position, team_rate (the club's expected goals) and
    against_rate (expected goals against) per row; `rates` and `minutes`
    (0 / 1-59 / 60+ chances) are aligned with it.
    """
    position = fixtures["position"].to_numpy()
    p_none, p_short, p_full = minutes[:, 0], minutes[:, 1], minutes[:, 2]
    m_full = np.clip(rates["full_minutes"].to_numpy(), 60, 95)
    m_short = prior["short_minutes"]
    on_pitch = (p_full * m_full + p_short * m_short) / 90
    team, against = fixtures["team_rate"].to_numpy(), fixtures["against_rate"].to_numpy()

    def by_position(table):
        return np.array([table.get(p, 0) for p in position], dtype=float)

    parts = pd.DataFrame(index=fixtures.index)
    parts["appearance"] = rules.short_play * p_short + rules.long_play * p_full
    parts["expected_goals"] = prior["goal_scale"] * rates["goal_share"].to_numpy() * team * on_pitch
    parts["expected_assists"] = prior["assist_scale"] * rates["assist_share"].to_numpy() * team * on_pitch
    parts["goals"] = by_position(rules.goal) * parts["expected_goals"]
    parts["assists"] = rules.assist * parts["expected_assists"]
    parts["clean_sheet_chance"] = p_full * np.exp(-against * m_full / 90)
    parts["clean_sheet"] = by_position(rules.clean_sheet) * parts["clean_sheet_chance"]
    conceded = p_full * expected_floor(against * m_full / 90, 2) + p_short * expected_floor(against * m_short / 90, 2)
    parts["conceded"] = by_position(rules.conceded_per_two) * conceded
    # Saves scale with this opponent's expected goals relative to the club's usual.
    save_rate = rates["saves90"].to_numpy() * against / rates["against_avg"].to_numpy()
    saves = p_full * expected_floor(save_rate * m_full / 90, 3) + p_short * expected_floor(save_rate * m_short / 90, 3)
    parts["saves"] = np.where(position == GKP, rules.saves_per_three * saves, 0.0)
    threshold = np.array([rules.defensive_threshold.get(p, 0) for p in position])
    dispersion = np.array([prior["dispersion"].get(p, FALLBACK_DISPERSION) for p in position])
    # Match-to-match spread plus the uncertainty in the player's own rate.
    shape = np.maximum(rates["defensive_shape"].to_numpy(), 1e-6)
    dispersion = 1 / (1 / dispersion + 1 / shape)
    defensive90 = rates["defensive90"].to_numpy()
    hit = p_full * defensive_hit(defensive90 * m_full / 90, threshold, dispersion) + p_short * defensive_hit(
        defensive90 * m_short / 90, threshold, dispersion
    )
    parts["defensive_chance"] = hit
    parts["defensive"] = by_position(rules.defensive_points) * hit
    parts["bonus"] = rates["bonus90"].to_numpy() * on_pitch
    parts["cards"] = rules.yellow * rates["yellow90"].to_numpy() * on_pitch + rules.red * by_position(
        prior["per90"]["red"]
    ) * on_pitch
    parts["other"] = (
        rules.own_goal * by_position(prior["per90"]["own_goals"])
        + rules.penalty_save * by_position(prior["per90"]["penalties_saved"])
        + rules.penalty_miss * by_position(prior["per90"]["penalties_missed"])
    ) * on_pitch
    scored = ["appearance", "goals", "assists", "clean_sheet", "conceded", "saves", "defensive", "bonus", "cards", "other"]
    parts["points"] = parts[scored].sum(axis=1)
    parts["p_none"], parts["p_short"], parts["p_full"] = p_none, p_short, p_full
    return parts
