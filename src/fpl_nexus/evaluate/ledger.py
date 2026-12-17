"""Prediction ledger: keep every pre-deadline forecast, then score it.

`player_predictions` holds only the latest training run, so the forecast a
gameweek was played with is lost as soon as the next run publishes. The ledger
keeps, for each source, the last forecast made before each deadline.

Sources:
- ``learned``: the current gated points model, recorded whether or not it
  passed its gate (``ledger_runs.gate_passed`` says which);
- ``fpl-ep``: FPL's own expected points for the next gameweek, captured by the
  live ingest;
- ``nexus``: FPL Nexus component expected points (shadow), recorded by
  ``python -m fpl_nexus.models.nexus predict --save``.

Scoring adds a ``form-5`` baseline (points per fixture over each player's
last five gameweeks before the target) computed from the warehouse.

    python -m fpl_nexus.evaluate.ledger --gameweek 15
    python -m fpl_nexus.evaluate.ledger --gameweek 15 --lead 2 --json gw15.json
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from math import isfinite, isnan
from statistics import mean

from scipy.stats import spearmanr

from fpl_nexus.advisor.gameweeks import COMPLETED
from fpl_nexus.advisor.model import availability_risk, weekly_availability
from fpl_nexus.evaluate import forecast_runs

POSITIONS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
TOP_K = 5
FORM_WINDOW = 5
FORM_SOURCE = "form-5"


# --- recording ---------------------------------------------------------------


def open_deadline(conn, season: str) -> tuple[int, datetime] | None:
    """The first gameweek whose deadline has not passed, and that deadline."""
    row = conn.execute(
        "select id, deadline_time from gameweeks where season = %s and deadline_time > statement_timestamp()"
        " order by deadline_time limit 1",
        (season,),
    ).fetchone()
    return (row[0], row[1]) if row else None


def current_availability(conn, season: str) -> dict[int, float]:
    """FPL's current playing chance for a single next-round simulation."""
    rows = conn.execute(
        "select code, status, chance_of_playing_next_round from players where season = %s",
        (season,),
    ).fetchall()
    return {
        code: availability_risk({"status": status, "chance_of_playing_next_round": chance})
        for code, status, chance in rows
    }


def forecast_availability(conn, season: str, target: int, last: int) -> dict[int, dict[int, float]]:
    """FPL flags as of this deadline, scoped to the weeks they apply to.

    Store FPL's information only. The advisor applies its own news and
    booking-risk adjustments separately to the raw forecast.
    """
    fixtures = {}
    for gw, home, away, kickoff in conn.execute(
        "select gameweek, team_h, team_a, kickoff_time from fixtures "
        "where season = %s and gameweek between %s and %s", (season, target, last)
    ).fetchall():
        for club in (home, away):
            fixtures.setdefault(club, []).append({"gameweek": gw, "kickoff_time": kickoff})
    result = {}
    for code, status, chance, news, team in conn.execute(
        "select code, status, chance_of_playing_next_round, news, team_id from players where season = %s",
        (season,),
    ).fetchall():
        player = {"for_gameweek": target, "status": status, "chance_of_playing_next_round": chance,
                  "news": news, "upcoming_fixtures": fixtures.get(team, [])}
        result[code] = {gw: weekly_availability(player, gw) for gw in range(target, last + 1)}
    return result


def ledger_rows(
    season: str,
    deadline_gw: int,
    source: str,
    points: dict[int, dict[int, float]],
    p60: dict[int, dict[int, float]] | None = None,
    availability: dict[int, dict[int, float] | float] | None = None,
) -> list[tuple]:
    """Rows for `ledger_predictions`; gameweeks before the deadline are dropped."""
    rows = []
    for code, by_gameweek in points.items():
        for gameweek, value in by_gameweek.items():
            if gameweek < deadline_gw:
                continue
            value = float(value)
            if not isfinite(value):
                raise ValueError(f"non-finite prediction for player {code} in GW{gameweek}")
            chance = (p60 or {}).get(code, {}).get(gameweek)
            playing = None if availability is None else availability.get(code)
            if isinstance(playing, dict):
                playing = playing.get(gameweek)
            elif gameweek != deadline_gw:
                # A scalar is a next-round snapshot, never a whole schedule.
                playing = None
            rows.append((
                season, deadline_gw, source, gameweek, code, round(value, 4),
                None if chance is None else round(float(chance), 4),
                None if playing is None else round(float(playing), 4),
            ))
    return rows


def record(
    conn,
    season: str,
    source: str,
    points: dict[int, dict[int, float]],
    *,
    p60: dict[int, dict[int, float]] | None = None,
    availability: dict[int, dict[int, float] | float] | None = None,
    model_version: str | None = None,
    trained_through: int | None = None,
    gate_passed: bool | None = None,
    target: int | None = None,
    origin: str = "live",
    artifact_version: str | None = None,
    configuration: dict | None = None,
    input_details: dict | None = None,
    fixtures: list[dict] | None = None,
    information_cutoff: datetime | None = None,
    odds_mode: str = "none",
) -> dict:
    """Replace `source`'s forecast for the open deadline. The caller commits.

    Nothing is written once the deadline has passed, so a forecast in the
    ledger was always available before its gameweek started.
    """
    deadline = open_deadline(conn, season)
    if deadline is None:
        return {"recorded": 0, "reason": "no open deadline"}
    deadline_gw, deadline_time = deadline
    if target is not None and target != deadline_gw:
        return {"recorded": 0, "reason": "forecast and open deadline disagree"}
    if datetime.now(UTC) >= deadline_time:
        return {"recorded": 0, "reason": f"GW{deadline_gw} deadline has passed"}
    rows = ledger_rows(season, deadline_gw, source, points, p60, availability)
    if not rows:
        return {"recorded": 0, "reason": "no predictions at or after the open deadline"}
    generated = datetime.now(UTC)
    weeks = sorted({row[3] for row in rows})
    universe = conn.execute(
        """select p.code, p.team_id, p.element_type, p.now_cost, t.code, p.id
           from players p join teams t on t.season = p.season and t.id = p.team_id
           where p.season = %s and p.element_type between 1 and 4 order by p.code""", (season,)).fetchall()
    archive_id = forecast_runs.append(
        conn, season, source, deadline, weeks,
        sorted((code, gameweek, prediction, chance, playing)
               for _, _, _, gameweek, code, prediction, chance, playing in rows),
        model_version=model_version, artifact_version=artifact_version, configuration=configuration,
        input_details={"trained_through": trained_through, "gate_passed": gate_passed, "player_universe": universe,
                       **(input_details or {})},
        fixtures=fixtures, generated_at=generated, information_cutoff=information_cutoff, origin=origin,
        odds_mode=odds_mode,
    )
    if archive_id is None:
        return {"recorded": 0, "reason": "deadline passed during recording"}
    # History first (audit R10): appended before the scored copy is replaced.
    history = history_rows(conn, season, deadline_gw, source, rows, model_version, generated)
    if history:
        conn.cursor().executemany(
            """
            insert into ledger_history (season, deadline_gw, source, player_code, generated_at, model_version,
                predicted_points, p60, availability)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            history,
        )
    conn.execute(
        "delete from ledger_runs where season = %s and deadline_gw = %s and source = %s",
        (season, deadline_gw, source),
    )
    conn.execute(
        """
        insert into ledger_runs (season, deadline_gw, source, model_version,
            trained_through, gate_passed, deadline_time, generated_at)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (season, deadline_gw, source, model_version, trained_through, gate_passed, deadline_time, generated),
    )
    conn.cursor().executemany(
        """
        insert into ledger_predictions (season, deadline_gw, source, gameweek,
            player_code, predicted_points, p60, availability)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        rows,
    )
    return {"recorded": len(rows), "deadline_gw": deadline_gw, "forecast_run_id": str(archive_id)}


def _same(a: tuple, b: tuple) -> bool:
    return all((x is None and y is None) or (x is not None and y is not None and abs(float(x) - float(y)) < 1e-4)
               for x, y in zip(a, b))


def history_rows(conn, season: str, deadline_gw: int, source: str, rows: list[tuple], model_version: str | None,
                 generated: datetime) -> list[tuple]:
    """`ledger_history` rows (audit R10): the open deadline's own gameweek, players whose forecast changed."""
    last = {int(code): (version, (points, p60, playing)) for code, version, points, p60, playing in conn.execute(
        """select distinct on (player_code) player_code, model_version, predicted_points, p60, availability
           from ledger_history where season = %s and deadline_gw = %s and source = %s
           order by player_code, generated_at desc""", (season, deadline_gw, source)).fetchall()}
    out = []
    for _season, _deadline, _source, gameweek, code, points, p60, playing in rows:
        previous = last.get(code)
        if gameweek != deadline_gw or (previous and previous[0] == model_version
                                       and _same(previous[1], (points, p60, playing))):
            continue
        out.append((season, deadline_gw, source, code, generated, model_version, points, p60, playing))
    return out


def record_fpl_expected_points(conn, season: str, bootstrap: dict) -> dict:
    """Snapshot FPL's `ep_next` as a baseline forecast for the open deadline.

    `ep_next` already includes FPL's availability view, so no separate
    availability is stored. It is only taken while the bootstrap's own next
    event matches the warehouse's open deadline.
    """
    next_event = next((e["id"] for e in bootstrap.get("events", []) if e.get("is_next")), None)
    deadline = open_deadline(conn, season)
    if next_event is None or deadline is None or deadline[0] != next_event:
        return {"recorded": 0, "reason": "next event and open deadline disagree"}
    points = {
        element["code"]: {next_event: float(element["ep_next"])}
        for element in bootstrap.get("elements", [])
        if element.get("ep_next") not in (None, "")
    }
    return record(conn, season, "fpl-ep", points, model_version="fpl-ep_next", target=next_event, origin="fpl-bootstrap")


def record_published(conn, season: str) -> dict:
    """Re-record the published model forecast with today's availability.

    Training publishes about once a day, but injury news keeps changing until
    the deadline. Each live ingest calls this, so the ledger ends up holding
    the forecast the advisor would have used closest to the deadline.
    """
    run = conn.execute(
        "select model_version, trained_through, gate_passed, from_gameweek, generated_at from prediction_runs"
        " where season = %s",
        (season,),
    ).fetchone()
    deadline = open_deadline(conn, season)
    if run is None or deadline is None or run[3] != deadline[0]:
        return {"recorded": 0, "reason": "no published forecast for the open deadline"}
    points: dict[int, dict[int, float]] = {}
    p60: dict[int, dict[int, float]] = {}
    for code, gameweek, value, chance in conn.execute(
        "select player_code, gameweek, predicted_points, p60 from player_predictions"
        " where season = %s",
        (season,),
    ):
        points.setdefault(code, {})[gameweek] = float(value)
        if chance is not None:
            p60.setdefault(code, {})[gameweek] = float(chance)
    if not points:
        return {"recorded": 0, "reason": "the published run has no predictions"}
    version, trained_through, passed, target, published_at = run
    archive = conn.execute(
        """select id, artifact_version, configuration, input_digest from forecast_runs
           where season = %s and deadline_gw = %s and source = 'learned' and origin = 'model-publish'
             and model_version = %s order by recorded_at desc limit 1""", (season, target, version)).fetchone()
    inputs = forecast_runs.read_payload(conn, archive[3]) if archive else None
    return record(
        conn, season, "learned", points, p60=p60,
        availability=forecast_availability(conn, season, target, max(max(p) for p in points.values())),
        model_version=version, trained_through=trained_through, gate_passed=passed,
        target=target, origin="availability-refresh", artifact_version=archive[1] if archive else None,
        configuration=archive[2] if archive else None, fixtures=(inputs or {}).get("fixtures"),
        input_details={"published_at": published_at, "published_forecast_run_id": str(archive[0]) if archive else None},
    )


# --- scoring -----------------------------------------------------------------


def adjusted(prediction: float, availability: float | None) -> float:
    return prediction * (1.0 if availability is None else availability)


def metrics(entries: list[dict], top_k: int = TOP_K) -> dict:
    """Accuracy of one source over one gameweek.

    Each entry has `predicted` (availability already applied), `actual`,
    `minutes` and `position` (1-4). Ranking quality is the mean actual return
    of the top `top_k` predicted players per position, the measure the model's
    gate uses, next to the best possible picks for scale.
    """
    if not entries:
        return {"players": 0}
    errors = [abs(e["predicted"] - e["actual"]) for e in entries]
    played = [abs(e["predicted"] - e["actual"]) for e in entries if e["minutes"] > 0]
    predicted, actual = [e["predicted"] for e in entries], [e["actual"] for e in entries]
    # A constant column has no rank correlation; report none instead of a warning.
    varied = len(set(predicted)) > 1 and len(set(actual)) > 1
    rho = spearmanr(predicted, actual).statistic if varied else float("nan")
    picks, best = [], []
    for position in POSITIONS:
        pool = [e for e in entries if e["position"] == position]
        ranked = sorted(pool, key=lambda e: (-e["predicted"], e.get("code", 0)))[:top_k]
        picks += [e["actual"] for e in ranked]
        best += sorted((e["actual"] for e in pool), reverse=True)[:top_k]
    captain = max(entries, key=lambda e: (e["predicted"], -e.get("code", 0)))
    return {
        "players": len(entries),
        "mae": round(mean(errors), 3),
        "mae_played": round(mean(played), 3) if played else None,
        "bias": round(mean(e["predicted"] for e in entries) - mean(e["actual"] for e in entries), 3),
        "spearman": None if isnan(rho) else round(float(rho), 3),
        "top_pick_points": round(mean(picks), 3) if picks else None,
        "best_possible_points": round(mean(best), 3) if best else None,
        "captain": {
            "player_code": captain.get("code"),
            "player": captain.get("name"),
            "predicted": round(captain["predicted"], 2),
            "actual": captain["actual"],
        },
    }


def form_predictions(conn, season: str, gameweek: int) -> dict[int, float]:
    """Points per fixture over each player's last five gameweeks before
    `gameweek`, times his club's fixture count in it."""
    history: dict[int, list[tuple[int, int]]] = {}
    for code, points, fixtures in conn.execute(
        "select player_code, total_points, coalesce(fixture_count, 1)"
        " from player_gameweek_stats where season = %s and gameweek < %s"
        " and coalesce(fixture_count, 1) > 0 order by gameweek desc",
        (season, gameweek),
    ):
        rows = history.setdefault(code, [])
        if len(rows) < FORM_WINDOW:
            rows.append((points, fixtures))
    fixtures_by_team: dict[int, int] = {}
    for home, away in conn.execute(
        "select team_h, team_a from fixtures where season = %s and gameweek = %s",
        (season, gameweek),
    ):
        for team in (home, away):
            fixtures_by_team[team] = fixtures_by_team.get(team, 0) + 1
    result = {}
    for code, team in conn.execute(
        "select code, team_id from players where season = %s", (season,)
    ):
        rows = history.get(code)
        count = fixtures_by_team.get(team, 0)
        per_fixture = sum(p for p, _ in rows) / sum(f for _, f in rows) if rows else 0.0
        result[code] = per_fixture * count
    return result


def score_gameweek(conn, season: str, gameweek: int, lead: int = 0) -> dict:
    """Score every ledger source's forecast for `gameweek`, made `lead`
    deadlines earlier (0 = the forecast for that very deadline)."""
    deadline_gw = gameweek - lead
    finished = conn.execute(
        f"select {COMPLETED} from gameweeks g where g.season = %s and g.id = %s",
        (season, gameweek),
    ).fetchone()
    players, names = {}, {}
    for code, position, name in conn.execute(
        "select code, element_type, web_name from players where season = %s and element_type between 1 and 4",
        (season,),
    ):
        players[code], names[code] = position, name
    actual = {
        code: (points, minutes)
        for code, points, minutes in conn.execute(
            "select player_code, total_points, minutes from player_gameweek_stats"
            " where season = %s and gameweek = %s",
            (season, gameweek),
        )
    }
    if not actual:
        return {"season": season, "gameweek": gameweek, "lead": lead, "complete": False,
                "played": False, "sources": {}}
    forecasts: dict[str, dict[int, tuple[float, float | None]]] = {}
    for source, code, points, playing in conn.execute(
        "select source, player_code, predicted_points, availability from ledger_predictions"
        " where season = %s and deadline_gw = %s and gameweek = %s",
        (season, deadline_gw, gameweek),
    ):
        forecasts.setdefault(source, {})[code] = (float(points), None if playing is None else float(playing))
    # The form baseline borrows the learned source's recorded availability so
    # the comparison is like for like; without it, availability is unknown.
    learned = forecasts.get("learned", {})
    if lead == 0:
        forecasts[FORM_SOURCE] = {
            code: (points, learned.get(code, (0, None))[1])
            for code, points in form_predictions(conn, season, gameweek).items()
        }
    runs = {
        source: {"model_version": version, "trained_through": through, "gate_passed": passed,
                 "generated_at": generated.isoformat() if generated else None}
        for source, version, through, passed, generated in conn.execute(
            "select source, model_version, trained_through, gate_passed, generated_at"
            " from ledger_runs where season = %s and deadline_gw = %s",
            (season, deadline_gw),
        )
    }
    results = {}
    for source, by_code in sorted(forecasts.items()):
        entries = [
            {
                "code": code,
                "name": names.get(code),
                "position": position,
                "predicted": adjusted(*by_code[code]),
                "actual": actual.get(code, (0, 0))[0],
                "minutes": actual.get(code, (0, 0))[1],
            }
            for code, position in players.items()
            if code in by_code
        ]
        results[source] = {**metrics(entries), **({"run": runs[source]} if source in runs else {})}
    return {
        "season": season,
        "gameweek": gameweek,
        "lead": lead,
        "complete": bool(finished and finished[0]),
        "played": True,
        "sources": results,
    }


def _print(report: dict) -> None:
    if not report.get("played", True):
        print(f"GW{report['gameweek']} has no results yet; nothing to score.")
        return
    state = "complete" if report["complete"] else "NOT complete: provisional scores"
    print(f"GW{report['gameweek']} ({state}), forecasts made {report['lead']} deadline(s) earlier")
    if not report["sources"]:
        print("No ledger forecasts for this gameweek.")
        return
    header = f"{'source':<10}{'players':>8}{'MAE':>7}{'MAE pl':>8}{'bias':>7}{'rank r':>8}{'top-5':>7}{'best':>7}  captain (pred -> actual)"
    print(header)
    for source, m in report["sources"].items():
        if not m.get("players"):
            continue
        cap = m["captain"]
        print(
            f"{source:<10}{m['players']:>8}{m['mae']:>7}{m['mae_played'] or '-':>8}{m['bias']:>7}"
            f"{m['spearman'] if m['spearman'] is not None else '-':>8}{m['top_pick_points']:>7}"
            f"{m['best_possible_points']:>7}  {cap['player'] or cap['player_code']} ({cap['predicted']} -> {cap['actual']})"
        )
    print("MAE pl: error over players who played. rank r: Spearman correlation."
          " top-5: mean points of the top five predicted per position.")


def main() -> None:
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description="Score ledger forecasts against real points.")
    parser.add_argument("--gameweek", type=int, required=True)
    parser.add_argument("--season")
    parser.add_argument("--lead", type=int, default=0, help="deadlines between forecast and gameweek")
    parser.add_argument("--json", help="also save the report as JSON")
    args = parser.parse_args()
    with get_connection() as conn:
        season = args.season or conn.execute("select max(season) from gameweeks").fetchone()[0]
        report = score_gameweek(conn, season, args.gameweek, args.lead)
    _print(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)


if __name__ == "__main__":
    main()
