"""Append complete forecasts and deduplicate their input and output payloads."""

import hashlib
import json
import os
import zlib
from datetime import UTC, datetime

from fpl_nexus.evaluate.experiments import commit


def payload(conn, value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str).encode()
    digest = hashlib.sha256(raw).hexdigest()
    conn.execute("insert into forecast_payloads values (%s, %s) on conflict do nothing",
                 (digest, zlib.compress(raw)))
    return digest


def read_payload(conn, digest: str):
    row = conn.execute("select content from forecast_payloads where digest = %s", (digest,)).fetchone()
    return json.loads(zlib.decompress(row[0])) if row else None


def fixture_schedule(conn, season: str, weeks: list[int]) -> list[dict]:
    return [
        {"fixture_id": fixture, "gameweek": gw, "kickoff": kickoff, "deadline": deadline,
         "home_code": home, "away_code": away}
        for fixture, gw, kickoff, deadline, home, away in conn.execute(
            """select f.id, f.gameweek, f.kickoff_time, g.deadline_time, h.code, a.code
               from fixtures f
               join teams h on h.season = f.season and h.id = f.team_h
               join teams a on a.season = f.season and a.id = f.team_a
               left join gameweeks g on g.season = f.season and g.id = f.gameweek
               where f.season = %s and f.gameweek = any(%s) order by f.gameweek, f.id""", (season, weeks))
    ]


def append(conn, season: str, source: str, deadline: tuple, weeks: list[int], output, *,
           model_version=None, artifact_version=None, configuration=None, fixtures=None, input_details=None,
           generated_at=None, information_cutoff=None, origin="live", odds_mode="none"):
    gameweek, deadline_time = deadline
    generated_at = generated_at or datetime.now(UTC)
    information_cutoff = information_cutoff or generated_at
    if generated_at >= deadline_time:
        return None
    fixtures = fixture_schedule(conn, season, weeks) if fixtures is None else fixtures
    inputs = {"fixtures": fixtures, "odds_mode": odds_mode, **(input_details or {})}
    input_digest = payload(conn, inputs)
    output_digest = payload(conn, output)
    ids = sorted({row["odds_snapshot_id"] for row in fixtures if row.get("odds_snapshot_id") is not None})
    row = conn.execute(
        """insert into forecast_runs (season, source, origin, pipeline_run_id, deadline_gw, target_gameweeks,
               deadline_time, information_cutoff, generated_at, recorded_at, model_version, artifact_version,
               code_commit, configuration, input_digest, output_digest, odds_snapshot_ids)
           select %s, %s, %s, %s, %s, %s, %s, %s, %s, t.now, %s, %s, %s, %s, %s, %s, %s
           from (select clock_timestamp() as now) t where t.now < %s returning id""",
        (season, source, origin, os.environ.get("FPL_PIPELINE_RUN_ID"), gameweek, weeks, deadline_time,
         information_cutoff, generated_at, model_version, artifact_version, os.environ.get("GITHUB_SHA") or commit(short=False),
         json.dumps(configuration or {}, default=str), input_digest, output_digest, ids, deadline_time)).fetchone()
    return row[0] if row else None
