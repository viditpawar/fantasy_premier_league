"""Archive and assess a joint starting XI forecast alongside the start model.

v1 (`joint-xi`, frozen 9 December 2026) conditions every listed player's start chance on one goalkeeper
and ten outfield starters. It clips a zero chance to EPSILON, and the start model is news-free, so a
player FPL lists as suspended or out keeps his history-based chance (up to 0.95 for GW15) and, on a side
short of available players, conditioning can push more onto him.

v2 (`joint-xi-available`, rule frozen 10 December 2026 before any v2 result) fixes FPL's confirmed
absences (chance 0, or status suspended/unavailable/not available) at zero, conditions only the others,
and leaves a side unconditioned when its available players cannot fill the quota. It is judged against
the start model with the same absences masked, so it is credited only for the joint conditioning.

v2 rule (first 10 qualifying weeks; v1's week eligibility): promote only if the mean paired Brier gain
over the masked base is positive with a paired 95% interval above zero, log loss is not worse, and the
10-bin calibration error is not worse by more than 0.005. Exact-XI hit rate and the masking effect
(masked base vs raw base) are reported, not judged. Expected minutes are outside this model.
"""

import argparse
import json
from collections import Counter, defaultdict

import numpy as np

from fpl_nexus.evaluate import forecast_runs

SOURCE = "joint-xi"
MODEL = "joint-xi-conditioned-v1"
SOURCE_V2 = "joint-xi-available"
MODEL_V2 = "joint-xi-available-v2"
CALIBRATION_SLACK = 0.005
MIN_WEEKS = 10
MIN_FIXTURE_SIDES = 10
EPSILON = 1e-8


def conditioned(probabilities, starters: int) -> np.ndarray:
    """Bernoulli marginal start chances conditional on exactly this many starts."""
    p = np.asarray(probabilities, dtype=float)
    if p.ndim != 1 or not 0 <= starters <= len(p) or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("The starting quota or probabilities are invalid.")
    p = np.clip(p, EPSILON, 1 - EPSILON)
    count = len(p)
    if starters in {0, count}:
        return np.full(count, float(starters == count))

    def distribution(chances):
        table = np.zeros((count + 1, starters + 1))
        table[0, 0] = 1
        for i, chance in enumerate(chances, 1):
            table[i] = (1 - chance) * table[i - 1]
            table[i, 1:] += chance * table[i - 1, :-1]
        return table

    before, after = distribution(p), distribution(p[::-1])
    return np.array([chance * (before[i, :starters] @ after[count - i - 1, :starters][::-1])
                     / before[count, starters] for i, chance in enumerate(p)])


def project(roster: list[tuple]) -> list[list]:
    """Fit one goalkeeper and ten outfield starters for each eligible fixture side."""
    groups = defaultdict(list)
    for team, code, position, fixtures, start in roster:
        if len(fixtures) == 1:
            groups[(fixtures[0], team)].append((code, position, float(start)))
    rows = []
    for (fixture, team), players in sorted(groups.items()):
        keepers = sorted(p for p in players if p[1] == 1)
        outfield = sorted(p for p in players if p[1] in {2, 3, 4})
        if not keepers or len(outfield) < 10:
            continue
        for group, starters in ((keepers, 1), (outfield, 10)):
            for (code, position, base), chance in zip(group, conditioned([p[2] for p in group], starters)):
                rows.append([fixture, team, code, position, base, float(chance)])
    return rows


def confirmed_out(status: str | None, chance: int | None) -> bool:
    """FPL says this player will not play: a zero chance, or suspended, unavailable or not available."""
    return chance == 0 or status in {"s", "u", "n"}


def project_available(roster: list[tuple]) -> tuple[list[list], int]:
    """v2 rows [fixture, team, code, position, base, masked_base, joint] and the count of short sides.

    Roster rows are (team, code, position, fixtures, start, status, chance).
    """
    groups = defaultdict(list)
    for team, code, position, fixtures, start, status, chance in roster:
        if len(fixtures) == 1:
            groups[(fixtures[0], team)].append((code, position, float(start), confirmed_out(status, chance)))
    rows, short = [], 0
    for (fixture, team), players in sorted(groups.items()):
        keepers = sorted(p for p in players if p[1] == 1)
        outfield = sorted(p for p in players if p[1] in {2, 3, 4})
        if not keepers or len(outfield) < 10:
            continue
        for group, starters in ((keepers, 1), (outfield, 10)):
            available = [p for p in group if not p[3]]
            if len(available) >= starters:
                joint = dict(zip((p[0] for p in available), conditioned([p[2] for p in available], starters)))
            else:
                short += 1
                joint = {p[0]: p[2] for p in available}
            for code, position, base, out in group:
                masked = 0.0 if out else base
                rows.append([fixture, team, code, position, base, masked, 0.0 if out else float(joint[code])])
    return rows, short


def publish(conn, season: str) -> dict:
    """Freeze output against a single existing, current pre-deadline minutes run."""
    from fpl_nexus.evaluate.ledger import open_deadline

    deadline = open_deadline(conn, season)
    if not deadline:
        return {"rows": 0, "reason": "no open deadline"}
    week, due = deadline
    minutes = conn.execute(
        """select m.generated_at,m.artifact from minutes_forecasts m join data_refresh_status d using (season)
           where m.season=%s and m.gameweek=%s and m.deadline_time=%s and m.data_snapshot=d.completed_at
             and m.recorded_at < %s and m.artifact is not null order by m.generated_at desc limit 1""",
        (season, week, due, due)).fetchone()
    if not minutes:
        return {"rows": 0, "reason": "no start forecasts from the current ingest"}
    generated, artifact = minutes
    roster = conn.execute(
        """select p.team_id,m.player_code,p.element_type,m.fixture_ids,m.p_start,p.status,p.chance_of_playing_next_round
           from minutes_forecasts m join players p on p.season=m.season and p.code=m.player_code
           where m.season=%s and m.gameweek=%s and m.generated_at=%s and m.deadline_time=%s and m.recorded_at<%s
           order by m.player_code""", (season, week, generated, due, due)).fetchall()
    rows = project([row[:5] for row in roster])
    if not rows:
        return {"rows": 0, "reason": "no eligible single-fixture club rosters"}
    archive = forecast_runs.append(
        conn, season, SOURCE, deadline, [week], rows, model_version=MODEL, artifact_version=artifact,
        input_details={"minutes_generated_at": generated, "minutes_artifact": artifact},
        configuration={"goalkeepers": 1, "outfield": 10, "epsilon": EPSILON},
        information_cutoff=generated, origin="joint-xi-shadow",
    )
    # FPL availability is read now, before the deadline: the information the v2 forecast may use.
    observed = conn.execute("select statement_timestamp()").fetchone()[0]
    rows_v2, short = project_available(roster)
    archive_v2 = forecast_runs.append(
        conn, season, SOURCE_V2, deadline, [week], rows_v2, model_version=MODEL_V2, artifact_version=artifact,
        input_details={"minutes_generated_at": generated, "minutes_artifact": artifact,
                       "availability_observed_at": observed.isoformat(), "short_sides": short},
        configuration={"goalkeepers": 1, "outfield": 10, "epsilon": EPSILON,
                       "confirmed_out": "chance 0 or status s/u/n"},
        information_cutoff=max(generated, observed), origin="joint-xi-shadow",
    ) if observed < due else None
    return {"gameweek": week, "rows": len(rows) if archive else 0, "archive": str(archive) if archive else None,
            "rows_v2": len(rows_v2) if archive_v2 else 0, "short_sides_v2": short}


def check(conn, season: str) -> dict:
    """Score exact starts for paired players, using only the first ten qualifying weeks."""
    archives = conn.execute(
        """select distinct on (f.deadline_gw) f.deadline_gw,f.output_digest
           from forecast_runs f join gameweeks g on g.season=f.season and g.id=f.deadline_gw
           where f.season=%s and f.source=%s and f.model_version=%s and g.finished
             and f.deadline_time=g.deadline_time and f.recorded_at<g.deadline_time
           order by f.deadline_gw,f.recorded_at desc""", (season, SOURCE, MODEL)).fetchall()
    scores = {}
    for week, digest in archives:
        actual = {(fixture, team, code): starts for fixture, team, code, starts in conn.execute(
            """select fixture_id,team_id,player_code,starts from player_gameweek_stats
               where season=%s and gameweek=%s and fixture_count=1 and starts in (0,1)""", (season, week))}
        rows = forecast_runs.read_payload(conn, digest)
        starters = Counter((fixture, team) for (fixture, team, _), label in actual.items() if label)
        matched_starters = Counter((fixture, team) for fixture, team, code, *_ in rows
                                   if actual.get((fixture, team, code)) == 1)
        eligible = {side for side, count in matched_starters.items() if count == starters[side] == 11}
        paired = [(base, shadow, actual[(fixture, team, code)]) for fixture, team, code, _, base, shadow in rows
                  if (fixture, team) in eligible and (fixture, team, code) in actual]
        if len(eligible) < MIN_FIXTURE_SIDES or len(paired) < 0.95 * len(rows):
            continue
        base, joint, label = np.asarray(paired).T
        scores[week] = {"players": len(label), "base_brier": float(np.mean((base - label) ** 2)),
                        "joint_brier": float(np.mean((joint - label) ** 2))}
        if len(scores) == MIN_WEEKS:
            break
    result = {"status": "waiting" if len(scores) < MIN_WEEKS else "scored", "minimum": MIN_WEEKS, "weeks": scores}
    if len(scores) == MIN_WEEKS:
        from fpl_nexus.evaluate.backtest import paired_interval

        gains = np.array([row["base_brier"] - row["joint_brier"] for row in scores.values()])
        result.update(brier_gain=float(gains.mean()), paired_95=paired_interval(gains))
    return result


def calibration_error(predicted, observed, bins: int = 10) -> float:
    """Count-weighted mean |predicted - observed| over equal-width probability bins."""
    predicted, observed = np.asarray(predicted, float), np.asarray(observed, float)
    index = np.minimum((predicted * bins).astype(int), bins - 1)
    return float(sum(abs(predicted[index == b].mean() - observed[index == b].mean()) * (index == b).sum()
                     for b in range(bins) if (index == b).any()) / len(predicted))


def log_loss(predicted, observed) -> float:
    p = np.clip(np.asarray(predicted, float), 1e-6, 1 - 1e-6)
    y = np.asarray(observed, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def exact_xi(rows: list[tuple], column: int) -> float:
    """Share of actual starters among each side's top keeper and top ten outfielders by `column`."""
    sides = defaultdict(list)
    for row in rows:
        sides[row[0]].append(row)
    hits = []
    for players in sides.values():
        keepers = sorted((r for r in players if r[1] == 1), key=lambda r: -r[column])[:1]
        outfield = sorted((r for r in players if r[1] != 1), key=lambda r: -r[column])[:10]
        hits.append(sum(r[-1] for r in keepers + outfield) / 11)
    return float(np.mean(hits)) if hits else float("nan")


def judge_available(weeks: dict) -> dict:
    """Apply the frozen v2 rule to ten weeks of paired rows (see the module docstring)."""
    from fpl_nexus.evaluate.backtest import paired_interval

    gains = np.array([w["masked_brier"] - w["joint_brier"] for w in weeks.values()])
    loss_gain = float(np.mean([w["masked_log_loss"] - w["joint_log_loss"] for w in weeks.values()]))
    pooled = [r for w in weeks.values() for r in w["rows"]]
    masked_cal = calibration_error([r[2] for r in pooled], [r[-1] for r in pooled])
    joint_cal = calibration_error([r[3] for r in pooled], [r[-1] for r in pooled])
    interval = paired_interval(gains)
    passed = bool(gains.mean() > 0 and interval and interval[0] > 0 and loss_gain >= 0
                  and joint_cal <= masked_cal + CALIBRATION_SLACK)
    return {"brier_gain": float(gains.mean()), "paired_95": interval, "log_loss_gain": loss_gain,
            "calibration_masked": masked_cal, "calibration_joint": joint_cal, "passed": passed,
            "exact_xi_masked": float(np.mean([w["exact_xi_masked"] for w in weeks.values()])),
            "exact_xi_joint": float(np.mean([w["exact_xi_joint"] for w in weeks.values()]))}


def check_available(conn, season: str) -> dict:
    """Score v2 on the first ten qualifying weeks under its frozen rule."""
    archives = conn.execute(
        """select distinct on (f.deadline_gw) f.deadline_gw,f.output_digest
           from forecast_runs f join gameweeks g on g.season=f.season and g.id=f.deadline_gw
           where f.season=%s and f.source=%s and f.model_version=%s and g.finished
             and f.deadline_time=g.deadline_time and f.recorded_at<g.deadline_time
           order by f.deadline_gw,f.recorded_at desc""", (season, SOURCE_V2, MODEL_V2)).fetchall()
    weeks = {}
    for week, digest in archives:
        actual = {(fixture, team, code): starts for fixture, team, code, starts in conn.execute(
            """select fixture_id,team_id,player_code,starts from player_gameweek_stats
               where season=%s and gameweek=%s and fixture_count=1 and starts in (0,1)""", (season, week))}
        rows = forecast_runs.read_payload(conn, digest)
        starters = Counter((fixture, team) for (fixture, team, _), label in actual.items() if label)
        matched = Counter((fixture, team) for fixture, team, code, *_ in rows if actual.get((fixture, team, code)) == 1)
        eligible = {side for side, count in matched.items() if count == starters[side] == 11}
        paired = [((fixture, team), position, masked, joint, base, actual[(fixture, team, code)])
                  for fixture, team, code, position, base, masked, joint in rows
                  if (fixture, team) in eligible and (fixture, team, code) in actual]
        if len(eligible) < MIN_FIXTURE_SIDES or len(paired) < 0.95 * len(rows):
            continue
        label = np.array([r[-1] for r in paired], float)
        masked, joint = np.array([r[2] for r in paired]), np.array([r[3] for r in paired])
        weeks[week] = {"players": len(paired), "rows": [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in paired],
                       "masked_brier": float(np.mean((masked - label) ** 2)),
                       "joint_brier": float(np.mean((joint - label) ** 2)),
                       "raw_base_brier": float(np.mean((np.array([r[4] for r in paired]) - label) ** 2)),
                       "masked_log_loss": log_loss(masked, label), "joint_log_loss": log_loss(joint, label),
                       "exact_xi_masked": exact_xi([(r[0], r[1], r[2], r[5]) for r in paired], 2),
                       "exact_xi_joint": exact_xi([(r[0], r[1], r[3], r[5]) for r in paired], 2)}
        if len(weeks) == MIN_WEEKS:
            break
    summary = {w: {k: v for k, v in row.items() if k != "rows"} for w, row in weeks.items()}
    result = {"model": MODEL_V2, "status": "waiting" if len(weeks) < MIN_WEEKS else "scored",
              "minimum": MIN_WEEKS, "weeks": summary}
    if len(weeks) == MIN_WEEKS:
        result.update(judge_available(weeks))
    return result


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("publish", "check"))
    args = parser.parse_args()
    with get_connection() as conn:
        if args.command == "check":
            conn.execute("set transaction read only")
            result = {"v1": check(conn, current_season()), "v2": check_available(conn, current_season())}
        else:
            result = publish(conn, current_season())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
