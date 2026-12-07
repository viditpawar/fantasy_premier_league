"""Pipeline runs with a manifest (audit V6): what ran, what failed, and whether advice can be trusted.

    python -m fpl_nexus.pipeline run train [--if-stale]     # the training workflow (CI, daily and after ingests)
    python -m fpl_nexus.pipeline run deadline --state current-state.json   # before a deadline, on the laptop
    python -m fpl_nexus.pipeline show                       # the latest runs and their stages

Every stage runs as its own process, with a timeout and a retry limit, and is
recorded in `pipeline_stages`; the run, with the commit, schema fingerprint,
gameweek, deadline and a freshness and coverage snapshot, in `pipeline_runs`.

- **Mandatory** stages are the minimum for trustworthy advice: fresh FPL data,
  the champion's predictions and the verified brief. If one fails, the run is
  `failed`, the stages that depend on it are skipped, and the command exits
  non-zero.
- **Optional** stages (shadow models, website extras, research) never stop the
  champion, but a failure makes the run `degraded` and is reported, in GitHub
  Actions as an annotation.
- A second run while one is active is refused (`--force` to override a run
  left marked as running by a crash; a run older than MAX_RUN_HOURS is
  treated as abandoned).

Each publishing stage already writes in one transaction (its rows appear all
at once or not at all). The manifest stores only error tails, never a stage's
full output, so no recommendation is copied into it; the tables are not
readable with the public key.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib import resources

MAX_RUN_HOURS = 3
ERROR_TAIL = 1500


@dataclass(frozen=True)
class Stage:
    name: str
    args: tuple[str, ...]
    mandatory: bool = False
    depends: tuple[str, ...] = ()
    timeout_minutes: int = 10
    retries: int = 0
    note: str = ""
    env: dict = field(default_factory=dict)


def train_stages(if_stale: bool) -> list[Stage]:
    """The training workflow, in order. Only the champion's retrain-and-publish is mandatory."""
    train = ("fpl_nexus.advisor", "--train") + (("--if-stale",) if if_stale else ())
    return [
        Stage("champion", train, mandatory=True, timeout_minutes=25, note="retrain if stale, gate, publish"),
        Stage("odds", ("fpl_nexus.ingest.odds", "--current"), retries=1, note="coming fixtures' odds"),
        Stage("news", ("fpl_nexus.news", "collect"), retries=1, note="RSS and FPL status"),
        Stage("match_ledger", ("fpl_nexus.models.match", "predict", "--save"), note="shadow forecast to the ledger"),
        Stage("nexus_ledger", ("fpl_nexus.models.nexus", "predict", "--save"), note="shadow forecast to the ledger"),
        Stage("ensemble_ledger", ("fpl_nexus.models.ensemble", "predict", "--save"), depends=("nexus_ledger",),
              timeout_minutes=25, note="shadow forecast to the ledger"),
        Stage("starts", ("fpl_nexus.models.starts", "publish"), note="start chances (ledger + website)"),
        Stage("coaches", ("fpl_nexus.ingest.coaches",), retries=1, note="football-data.org; skipped without a key"),
        Stage("rotation", ("fpl_nexus.models.rotation", "publish")),
        Stage("prices", ("fpl_nexus.models.prices", "publish"), timeout_minutes=15),
        Stage("profiles", ("fpl_nexus.models.profiles", "publish"), timeout_minutes=15),
        Stage("explain", ("fpl_nexus.evaluate.explain", "publish"), depends=("champion",)),
        Stage("simulate", ("fpl_nexus.simulate", "publish")),
        Stage("field_eo", ("fpl_nexus.advisor.field", "record"), retries=1, timeout_minutes=15,
              note="top-10k EO for the last deadline, once (totals only)"),
        Stage("monitor", ("fpl_nexus.evaluate.monitor", "run"), note="ledger and decision scores, health"),
    ]


def deadline_stages(state: str | None, critique: bool = False) -> list[Stage]:
    """Everything a deadline decision needs, freshest first, ending with the saved, verified brief."""
    brief = ("fpl_nexus.agents", "brief", "--save", "--sensitivity") + (("--state", state) if state else ()) \
        + (("--critique",) if critique else ())
    return [
        Stage("schema", ("fpl_nexus.db.connection",), mandatory=True, timeout_minutes=5, note="additive migrations"),
        Stage("ingest", ("fpl_nexus.ingest.live",), mandatory=True, depends=("schema",), timeout_minutes=20,
              retries=1, note="FPL data"),
        Stage("odds", ("fpl_nexus.ingest.odds", "--current"), retries=1,
              note="observed odds need a download before the deadline"),
        Stage("news", ("fpl_nexus.news", "collect"), retries=1),
        Stage("news_extract", ("fpl_nexus.news", "run"), depends=("news",), timeout_minutes=20,
              note="local Ollama; skipped claims stay unread"),
        Stage("champion", ("fpl_nexus.advisor", "--train", "--if-stale"), mandatory=True, depends=("ingest",),
              timeout_minutes=25, note="champion predictions published"),
        Stage("match_ledger", ("fpl_nexus.models.match", "predict", "--save"), depends=("ingest",)),
        Stage("nexus_ledger", ("fpl_nexus.models.nexus", "predict", "--save"), depends=("ingest",)),
        Stage("ensemble_ledger", ("fpl_nexus.models.ensemble", "predict", "--save"), depends=("nexus_ledger",),
              timeout_minutes=25),
        Stage("starts", ("fpl_nexus.models.starts", "publish"), depends=("ingest",)),
        Stage("coaches", ("fpl_nexus.ingest.coaches",), depends=("ingest",), retries=1,
              note="football-data.org; skipped without a key"),
        Stage("rotation", ("fpl_nexus.models.rotation", "publish"), depends=("ingest",)),
        Stage("brief", brief, mandatory=True, depends=("champion",), timeout_minutes=20,
              note="decision, checks and verification, saved"),
    ]


# --- running ---------------------------------------------------------------------------------------------


def run_stage(stage: Stage, runner=subprocess.run, log=print) -> dict:
    """One stage as its own process, retried up to `retries` times; never raises."""
    started = datetime.now(UTC)
    attempts, status, error = 0, "failed", ""
    for attempts in range(1, stage.retries + 2):
        try:
            done = runner([sys.executable, "-m", *stage.args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=stage.timeout_minutes * 60,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", **stage.env})
        except subprocess.TimeoutExpired:
            status, error = "timeout", f"no result after {stage.timeout_minutes} minutes"
            continue
        output = "\n".join(part.rstrip() for part in (done.stdout, done.stderr) if part and part.strip())
        if output:
            log(textwrap.indent(output, "    | "))     # the stage's own report stays in the run log
        if done.returncode == 0:
            status, error = "ok", ""
            break
        status, error = "failed", (done.stderr or done.stdout or "")[-ERROR_TAIL:]
    finished = datetime.now(UTC)
    log(f"  [{stage.name}] {status} in {(finished - started).total_seconds():.0f} s"
        + (f" after {attempts} attempts" if attempts > 1 else ""))
    return {"stage": stage.name, "mandatory": stage.mandatory, "status": status, "attempts": attempts,
            "started_at": started, "finished_at": finished, "error": error or None}


def plan(stages: list[Stage], results: dict[str, dict]) -> Stage | None:
    """The next stage to run, given what has finished; dependencies must have succeeded."""
    for stage in stages:
        if stage.name not in results:
            return stage
    return None


def run_all(stages: list[Stage], record=lambda result: None, runner=subprocess.run, log=print) -> dict[str, dict]:
    """Run in order; a stage whose dependency did not succeed is skipped, not run."""
    results: dict[str, dict] = {}
    while (stage := plan(stages, results)) is not None:
        blocked = [d for d in stage.depends if results.get(d, {}).get("status") != "ok"]
        if blocked:
            now = datetime.now(UTC)
            result = {"stage": stage.name, "mandatory": stage.mandatory, "status": "skipped", "attempts": 0,
                      "started_at": now, "finished_at": now, "error": f"needs {', '.join(blocked)}"}
            log(f"  [{stage.name}] skipped: needs {', '.join(blocked)}")
        else:
            result = run_stage(stage, runner, log)
        results[stage.name] = result
        record(result)
    return results


def outcome(results: dict[str, dict]) -> str:
    """failed if any mandatory stage did not succeed; degraded if an optional one did not; else ok."""
    if any(r["mandatory"] and r["status"] != "ok" for r in results.values()):
        return "failed"
    if any(r["status"] != "ok" for r in results.values()):
        return "degraded"
    return "ok"


# --- the manifest ----------------------------------------------------------------------------------------


def schema_version() -> str:
    text = resources.files("fpl_nexus.db").joinpath("schema.sql").read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(text).hexdigest()[:12]


def commit_sha() -> str | None:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"][:12]
    from fpl_nexus.evaluate.experiments import commit

    return commit()


def active_run(conn, now: datetime) -> tuple | None:
    return conn.execute(
        "select run_id, pipeline, started_at from pipeline_runs where status = 'running' and started_at > %s "
        "order by started_at desc limit 1", (now - timedelta(hours=MAX_RUN_HOURS),)).fetchone()


def snapshot(conn, season: str) -> dict:
    """Freshness and coverage when the run ended: what the advice was built on."""
    from fpl_nexus.evaluate.ledger import open_deadline

    out: dict = {}
    refresh = conn.execute("select completed_at from data_refresh_status where season = %s", (season,)).fetchone()
    out["fpl_data_at"] = refresh[0] if refresh else None
    deadline = open_deadline(conn, season)
    if deadline is None:
        return out
    gameweek, deadline_time = deadline
    out.update(gameweek=gameweek, deadline=deadline_time)
    out["ledger"] = {source: {"players": count, "model": model, "generated_at": generated}
                     for source, count, model, generated in conn.execute(
                         """select r.source, count(p.player_code), r.model_version, r.generated_at from ledger_runs r
                            left join ledger_predictions p on p.season = r.season and p.deadline_gw = r.deadline_gw
                              and p.source = r.source and p.gameweek = r.deadline_gw
                            where r.season = %s and r.deadline_gw = %s
                            group by r.source, r.model_version, r.generated_at""", (season, gameweek)).fetchall()}
    players = conn.execute("select count(*) from players where season = %s and element_type between 1 and 4",
                           (season,)).fetchone()[0]
    out["players"] = players
    fixtures = conn.execute("select count(*) from fixtures where season = %s and gameweek = %s",
                            (season, gameweek)).fetchone()[0]
    observed = conn.execute(
        """select count(distinct o.fixture_id) from odds_snapshots o join fixtures f on f.season = o.season
             and f.id = o.fixture_id where o.season = %s and f.gameweek = %s and o.retrieved_at < %s""",
        (season, gameweek, deadline_time)).fetchone()[0]
    out["odds"] = {"fixtures": fixtures, "observed_before_deadline": observed}
    starts = conn.execute("select max(generated_at), count(distinct player_code) from minutes_forecasts "
                          "where season = %s and gameweek = %s", (season, gameweek)).fetchone()
    out["start_chances"] = {"latest": starts[0], "players": starts[1]}
    prediction = conn.execute("select model_version, generated_at, gate_passed from prediction_runs where season = %s",
                              (season,)).fetchone()
    out["champion"] = ({"model": prediction[0], "published_at": prediction[1], "gate_passed": prediction[2]}
                       if prediction else None)
    news = conn.execute("select max(retrieved_at) from news_items").fetchone()
    out["news_at"] = news[0] if news else None
    brief = conn.execute("select generated_at, status, brief->'to_check' from gameweek_briefs "
                         "where season = %s and gameweek = %s order by generated_at desc limit 1",
                         (season, gameweek)).fetchone()
    out["brief"] = {"generated_at": brief[0], "status": brief[1], "to_check": brief[2] or []} if brief else None
    return out


def readiness(status: str, snap: dict, now: datetime) -> list[str]:
    """What keeps a deadline run from being called ready (empty when it is)."""
    problems = []
    if status != "ok":
        problems.append(f"pipeline {status}")
    brief = snap.get("brief")
    if not brief:
        problems.append("no brief saved for the open deadline")
    elif brief["status"] != "ready":
        problems.append(BRIEF_CHECK if brief["status"] == "check" else f"brief status is {brief['status']}")
    fpl = snap.get("fpl_data_at")
    if fpl is None or now - fpl > timedelta(hours=6):
        problems.append("FPL data older than 6 hours")
    odds = snap.get("odds") or {}
    if odds.get("fixtures") and odds.get("observed_before_deadline", 0) < odds["fixtures"]:
        problems.append(f"odds observed for {odds.get('observed_before_deadline', 0)} of {odds['fixtures']} fixtures "
                        "(the rest use the statistical model)")
    ledger = snap.get("ledger") or {}
    for source in ("learned", "nexus", "ensemble", "fpl-ep"):
        if source not in ledger:
            problems.append(f"no {source} forecast in the ledger for this deadline")
    return problems


BRIEF_CHECK = "brief status is check"


def verdict(problems: list[str], snap: dict) -> tuple[str, list[str]]:
    """READY, CHECK FIRST or NOT READY, with what to look at.

    CHECK FIRST means the brief's flags are the only reason the run is not
    ready: the pipeline succeeded and the inputs are fresh, so the advice may
    be acted on after each listed flag has been looked at. Any other problem
    (a failed stage, stale data, missing odds or forecasts, a blocked or
    missing brief) is NOT READY.
    """
    if not problems:
        return "READY", []
    if problems == [f"{BRIEF_CHECK}"]:
        return "CHECK FIRST", list((snap.get("brief") or {}).get("to_check") or [])
    return "NOT READY", problems


def run(conn_factory, pipeline: str, stages: list[Stage], *, season: str, force: bool = False, trigger: str = "local",
        runner=subprocess.run, log=print) -> dict:
    now = datetime.now(UTC)
    run_id = uuid.uuid4().hex[:16]
    with conn_factory() as conn:
        other = active_run(conn, now)
        if other and not force:
            return {"status": "refused", "reason": f"run {other[0]} ({other[1]}) started {other[2]:%H:%M} UTC is active"}
        conn.execute(
            """insert into pipeline_runs (run_id, pipeline, started_at, status, commit_sha, schema_version, season, trigger)
               values (%s, %s, %s, 'running', %s, %s, %s, %s)""",
            (run_id, pipeline, now, commit_sha(), schema_version(), season, trigger))
        conn.commit()

    def record(result: dict) -> None:
        with conn_factory() as conn:
            conn.execute(
                """insert into pipeline_stages (run_id, stage, mandatory, status, attempts, started_at, finished_at, error)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (run_id, result["stage"], result["mandatory"], result["status"], result["attempts"],
                 result["started_at"], result["finished_at"], result["error"]))
            conn.commit()

    log(f"Pipeline {pipeline} ({run_id}): {len(stages)} stages")
    try:
        results = run_all(stages, record, runner, log)
    except BaseException as exc:      # interrupted, cancelled or timed out: never leave the run marked active
        with conn_factory() as conn:
            conn.execute("update pipeline_runs set finished_at = %s, status = 'failed', detail = %s where run_id = %s",
                         (datetime.now(UTC), json.dumps({"interrupted": type(exc).__name__}), run_id))
            conn.commit()
        raise
    status = outcome(results)
    with conn_factory() as conn:
        try:
            snap = snapshot(conn, season)
        except Exception as exc:  # noqa: BLE001 - a snapshot failure must not hide the run's status
            conn.rollback()
            snap = {"error": f"{type(exc).__name__}: {exc}"}
        problems = readiness(status, snap, datetime.now(UTC)) if pipeline == "deadline" else []
        label = verdict(problems, snap)[0] if pipeline == "deadline" else None
        conn.execute(
            """update pipeline_runs set finished_at = %s, status = %s, gameweek = %s, deadline = %s, detail = %s
               where run_id = %s""",
            (datetime.now(UTC), status, snap.get("gameweek"), snap.get("deadline"),
             json.dumps({"snapshot": snap, "not_ready": problems, "verdict": label}, default=str), run_id))
        conn.commit()
    return {"run_id": run_id, "status": status, "results": results, "snapshot": snap, "not_ready": problems}


def annotate(result: dict) -> None:
    """GitHub Actions annotations for every stage that did not succeed."""
    for name, r in result["results"].items():
        if r["status"] != "ok":
            kind = "error" if r["mandatory"] else "warning"
            first = (r["error"] or "").strip().splitlines()[-1:] or [""]
            print(f"::{kind} title=Pipeline stage {name} {r['status']}::{first[0][:300]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="run a pipeline with its manifest")
    go.add_argument("pipeline", choices=["train", "deadline"])
    go.add_argument("--if-stale", action="store_true", help="train: retrain only when a gameweek finished")
    go.add_argument("--state", help="deadline: the confirmed current-state JSON")
    go.add_argument("--critique", action="store_true", help="deadline: add a model's critique to the brief")
    go.add_argument("--force", action="store_true", help="run even if another run is marked active")
    sub.add_parser("show", help="the latest runs and their stages")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    # A cancelled or timed-out CI job sends SIGTERM: exit through `run`, which closes the run as failed.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    if args.command == "show":
        with get_connection() as conn:
            for run_id, pipeline, started, status, detail in conn.execute(
                    "select run_id, pipeline, started_at, status, detail from pipeline_runs "
                    "order by started_at desc limit 5").fetchall():
                print(f"{started:%Y-%m-%d %H:%M} UTC  {pipeline:<8} {status:<9} {run_id}")
                for stage, mandatory, s, error in conn.execute(
                        "select stage, mandatory, status, error from pipeline_stages where run_id = %s "
                        "order by started_at", (run_id,)).fetchall():
                    tail = (error or "").strip().splitlines()[-1:] or [""]
                    print(f"    {'*' if mandatory else ' '} {stage:<16} {s:<8} {tail[0][:100]}")
                if (detail or {}).get("verdict"):
                    print(f"    verdict: {detail['verdict']}")
                for problem in (detail or {}).get("not_ready", []):
                    print(f"    not ready: {problem}")
        return
    stages = train_stages(args.if_stale) if args.pipeline == "train" else deadline_stages(args.state, args.critique)
    trigger = f"github {os.environ['GITHUB_RUN_ID']}" if os.environ.get("GITHUB_RUN_ID") else "local"
    started = time.time()
    result = run(get_connection, args.pipeline, stages, season=season, force=args.force, trigger=trigger)
    if result["status"] == "refused":
        print(f"Refused: {result['reason']} (use --force if it crashed)")
        sys.exit(2)
    if os.environ.get("GITHUB_ACTIONS"):
        annotate(result)
    print(f"\n{args.pipeline}: {result['status'].upper()} in {time.time() - started:.0f} s (run {result['run_id']})")
    for name, r in result["results"].items():
        if r["status"] != "ok":
            print(f"  {'MANDATORY' if r['mandatory'] else 'optional'} {name}: {r['status']}")
    if args.pipeline == "deadline":
        label, items = verdict(result["not_ready"], result["snapshot"])
        if label == "READY":
            print("READY: every mandatory stage succeeded, the brief is ready and the inputs are fresh.")
        elif label == "CHECK FIRST":
            print("CHECK FIRST: every mandatory stage succeeded and the inputs are fresh. Look at each flag in the "
                  "brief before acting:")
        else:
            print("NOT READY: do not act on this brief until these are fixed:")
        for item in items:
            print(f"  - {item}")
    sys.exit(1 if result["status"] == "failed" else 0)


if __name__ == "__main__":
    main()
