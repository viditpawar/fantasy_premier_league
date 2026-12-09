"""Archive and assess a joint starting XI forecast alongside the start model."""

import argparse
import json
from collections import Counter, defaultdict

import numpy as np

from fpl_nexus.evaluate import forecast_runs

SOURCE = "joint-xi"
MODEL = "joint-xi-conditioned-v1"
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
        """select p.team_id,m.player_code,p.element_type,m.fixture_ids,m.p_start
           from minutes_forecasts m join players p on p.season=m.season and p.code=m.player_code
           where m.season=%s and m.gameweek=%s and m.generated_at=%s and m.deadline_time=%s and m.recorded_at<%s
           order by m.player_code""", (season, week, generated, due, due)).fetchall()
    rows = project(roster)
    if not rows:
        return {"rows": 0, "reason": "no eligible single-fixture club rosters"}
    archive = forecast_runs.append(
        conn, season, SOURCE, deadline, [week], rows, model_version=MODEL, artifact_version=artifact,
        input_details={"minutes_generated_at": generated, "minutes_artifact": artifact},
        configuration={"goalkeepers": 1, "outfield": 10, "epsilon": EPSILON},
        information_cutoff=generated, origin="joint-xi-shadow",
    )
    return {"gameweek": week, "rows": len(rows) if archive else 0, "archive": str(archive) if archive else None}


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


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("publish", "check"))
    args = parser.parse_args()
    with get_connection() as conn:
        if args.command == "check":
            conn.execute("set transaction read only")
        result = (check if args.command == "check" else publish)(conn, current_season())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
