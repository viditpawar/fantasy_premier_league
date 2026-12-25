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
- An advisory lock serializes runs that share warehouse outputs. An interrupted
  run's manifest is closed when a successor acquires the locks.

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
import runpy
import signal
import subprocess
import sys
import textwrap
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from importlib import resources

ERROR_TAIL = 1500
LOCK_OWNER = (1302614092, 1)
LOCK_STAGE = (1302614092, 2)
LOCK_POLL_SECONDS = 20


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
        Stage("schema", ("fpl_nexus.db.connection", "--check"), mandatory=True, timeout_minutes=5),
        Stage("champion", train, mandatory=True, depends=("schema",), timeout_minutes=25,
              note="retrain if stale, gate, publish"),
        Stage("web_preview", ("fpl_nexus.agents.web_preview",), depends=("champion",),
              note="refresh the conditional website comparison from the last locked squad"),
        Stage("news", ("fpl_nexus.news", "collect"), retries=1, note="RSS and FPL status"),
        Stage("match_ledger", ("fpl_nexus.models.match", "predict", "--save"), note="shadow forecast to the ledger"),
        Stage("nexus_ledger", ("fpl_nexus.models.nexus", "predict", "--save"), note="shadow forecast to the ledger"),
        Stage("ensemble_ledger", ("fpl_nexus.models.ensemble", "predict", "--save"), depends=("nexus_ledger",),
              timeout_minutes=25, note="shadow forecast to the ledger"),
        Stage("starts", ("fpl_nexus.models.starts", "publish"), note="start chances (ledger + website)"),
        Stage("joint_xi", ("fpl_nexus.models.joint_xi", "publish"), depends=("starts",), timeout_minutes=3),
        Stage("coaches", ("fpl_nexus.ingest.coaches",), retries=1, note="football-data.org; skipped without a key"),
        Stage("rotation", ("fpl_nexus.models.rotation", "publish")),
        Stage("prices", ("fpl_nexus.models.prices", "publish", "--prepare-artifact", "--once"), timeout_minutes=15),
        Stage("price_outcomes", ("fpl_nexus.models.prices", "score")),
        Stage("profiles", ("fpl_nexus.models.profiles", "publish"), timeout_minutes=15),
        Stage("explain", ("fpl_nexus.evaluate.explain", "publish"), depends=("champion",)),
        Stage("simulate", ("fpl_nexus.simulate", "publish")),
        Stage("field_eo", ("fpl_nexus.advisor.field", "record"), retries=1, timeout_minutes=15,
              note="top-10k EO for the last deadline, once (totals only)"),
        Stage("monitor", ("fpl_nexus.evaluate.monitor", "run"), note="ledger and decision scores, health"),
    ]


def deadline_stages(state: str | None, critique: bool = False, *, quick: bool = False) -> list[Stage]:
    """Everything a deadline decision needs, freshest first, ending with the saved, verified brief."""
    brief = ("fpl_nexus.agents", "brief", "--save") + (() if quick else ("--sensitivity",)) \
        + (("--state", state) if state else ()) \
        + (("--critique",) if critique else ())
    stages = [
        Stage("schema", ("fpl_nexus.db.connection", "--check"), mandatory=True, timeout_minutes=5),
        Stage("ingest", ("fpl_nexus.ingest.live",), mandatory=True, depends=("schema",), timeout_minutes=20,
              retries=1, note="FPL data"),
        Stage("odds", ("fpl_nexus.ingest.odds", "--current", "--alert"), retries=1,
              note="observed odds need a download before the deadline; fails only if published odds were not stored"),
        Stage("live_odds", ("fpl_nexus.ingest.live_odds", "--if-due", "--min-hours", "2"), retries=1,
              note="The Odds API, recorded as its own source (not a model input); skipped without a key"),
        Stage("news", ("fpl_nexus.news", "collect"), retries=1),
        Stage("news_extract", ("fpl_nexus.news", "run", "--no-collect", "--no-embed", "--start-ollama", "--limit",
                               "15" if quick else "150"),
              depends=("news",), timeout_minutes=6 if quick else 20,
              note="local Ollama; skipped claims stay unread"),
        Stage("champion", ("fpl_nexus.advisor", "--train", "--if-stale"), mandatory=True, depends=("ingest",),
              timeout_minutes=25, note="champion predictions published"),
        Stage("match_ledger", ("fpl_nexus.models.match", "predict", "--save"), depends=("ingest",)),
        Stage("nexus_ledger", ("fpl_nexus.models.nexus", "predict", "--save"), depends=("ingest",)),
        Stage("ensemble_ledger", ("fpl_nexus.models.ensemble", "predict", "--save"), depends=("nexus_ledger",),
              timeout_minutes=25),
        Stage("starts", ("fpl_nexus.models.starts", "publish"), mandatory=True, depends=("ingest",)),
        Stage("joint_xi", ("fpl_nexus.models.joint_xi", "publish"), depends=("starts",), timeout_minutes=3),
        Stage("coaches", ("fpl_nexus.ingest.coaches",), depends=("ingest",), retries=1,
              note="football-data.org; skipped without a key"),
        Stage("rotation", ("fpl_nexus.models.rotation", "publish"), depends=("ingest",)),
        Stage("prices", ("fpl_nexus.models.prices", "publish", "--prepare-artifact", "--once"),
              depends=("ingest",), timeout_minutes=15),
        Stage("brief", brief, mandatory=True, depends=("champion", "starts"), timeout_minutes=20,
              note="decision, checks and verification, saved"),
    ]
    if quick:
        return [stage for stage in stages if stage.mandatory or stage.name in {"news", "news_extract", "odds"}]
    return stages


# --- running ---------------------------------------------------------------------------------------------


def run_stage(stage: Stage, runner=subprocess.run, log=print) -> dict:
    """One stage as its own process, retried up to `retries` times; never raises."""
    started = datetime.now(UTC)
    attempts, status, error = 0, "failed", ""
    command = [sys.executable, "-m", *stage.args]
    if runner is subprocess.run and stage.env.get("FPL_PIPELINE_RUN_ID"):
        command = [sys.executable, "-m", "fpl_nexus.pipeline", "_stage", *stage.args]
    for attempts in range(1, stage.retries + 2):
        try:
            done = runner(command, capture_output=True, text=True, encoding="utf-8",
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


def try_lock(conn, key: tuple[int, int]) -> bool:
    # Transaction-scoped locks work with a transaction pooler and drop on disconnect.
    conn.execute("set local idle_in_transaction_session_timeout = 0")
    return conn.execute("select pg_try_advisory_xact_lock(%s, %s)", key).fetchone()[0]


def execute_stage(args: list[str]) -> None:
    """Fence a child process that could survive abrupt termination of its parent."""
    from fpl_nexus.db.connection import get_connection

    run_id = os.environ["FPL_PIPELINE_RUN_ID"]
    with get_connection() as guard:
        if not try_lock(guard, LOCK_STAGE):
            raise SystemExit("another pipeline stage still owns the warehouse")
        # Release the manifest's relation lock before a schema stage can alter it.
        with get_connection() as conn:
            row = conn.execute("select status from pipeline_runs where run_id = %s", (run_id,)).fetchone()
        if row != ("running",):
            raise SystemExit("pipeline run is no longer active")
        module, *module_args = args
        sys.argv = [module, *module_args]
        runpy.run_module(module, run_name="__main__", alter_sys=True)


def snapshot(conn, season: str, run_id: str | None = None) -> dict:
    """Inputs and coverage for the current official deadline."""
    from fpl_nexus.advisor import learned
    from fpl_nexus.evaluate.ledger import open_deadline
    from fpl_nexus.ingest.odds import strict_odds
    from fpl_nexus.models.starts import MODEL_NAME as STARTS_VERSION

    refresh = conn.execute("select completed_at, open_gameweek, open_deadline from data_refresh_status where season = %s",
                           (season,)).fetchone()
    out = {"fpl_data_at": refresh[0] if refresh else None, "fpl_deadline": refresh[1:] if refresh else None}
    deadline = open_deadline(conn, season)
    if deadline is None:
        return out
    gameweek, deadline_time = deadline
    out.update(gameweek=gameweek, deadline=deadline_time)
    now = datetime.now(UTC)
    prediction = conn.execute(
        "select model_version, generated_at, gate_passed, from_gameweek, trained_through from prediction_runs "
        "where season = %s", (season,)).fetchone()
    if prediction:
        horizon_end = min(gameweek + learned.PUBLISH_HORIZON - 1, 38)
        expected, present = conn.execute(
            """select count(*), count(p.player_code) from players u
               cross join generate_series(%s::int, %s::int) as w(id)
               left join player_predictions p on p.season = u.season and p.gameweek = w.id
                 and p.player_code = u.code and p.predicted_points not in ('NaN', 'Infinity', '-Infinity')
               where u.season = %s and u.element_type between 1 and 4""",
            (gameweek, horizon_end, season)).fetchone()
        latest = conn.execute(learned.LATEST_COMPLETED, (season,)).fetchone()[0]
        out["champion"] = {"model": prediction[0], "published_at": prediction[1], "gate_passed": prediction[2],
                           "target": prediction[3], "through": prediction[4], "latest_completed": latest or 0,
                           "schedule_current": learned.schedule_is_current(conn, season, gameweek),
                           "expected": expected, "present": present}
    players, start_count = conn.execute(
        """select count(*), count(m.player_code) from players p
           left join lateral (
             select mf.player_code from minutes_forecasts mf
             where mf.season = p.season and mf.player_code = p.code and mf.gameweek = %s
               and mf.deadline_time = %s and mf.model = %s and mf.data_snapshot = %s
               and mf.generated_at >= mf.data_snapshot and mf.generated_at <= %s and mf.recorded_at < %s
               and mf.p_start between 0 and 1
               and mf.fixture_ids = array(select f.id from fixtures f where f.season = p.season and f.gameweek = %s
                    and p.team_id in (f.team_h, f.team_a) order by f.id)
             order by mf.generated_at desc limit 1
           ) m on true where p.season = %s and p.element_type between 1 and 4""",
        (gameweek, deadline_time, STARTS_VERSION, out["fpl_data_at"], now, deadline_time, gameweek, season)).fetchone()
    out["start_chances"] = {"covered": start_count, "expected": players}
    out["odds"] = {"observed": sum(row["gameweek"] == gameweek for row in strict_odds(conn, season, now).values())}
    # The Odds API is recorded beside football-data but no model reads it yet: shown, never a readiness input.
    out["odds"]["the_odds_api"] = conn.execute(
        """select count(distinct fixture_id) from odds_snapshots where season = %s and source = 'the-odds-api'
           and fixture_gameweek = %s and time_basis = 'observed' and retrieved_at < %s""",
        (season, gameweek, now)).fetchone()[0]
    out["shadow_sources"] = [r[0] for r in conn.execute(
        "select source from ledger_runs where season = %s and deadline_gw = %s order by source", (season, gameweek))]
    news_count, pending = conn.execute(
        """select count(*), count(*) filter (where extracted_at is null or extracted_at > %s)
           from news_items where season = %s and source <> 'fpl' and cardinality(player_codes) > 0
             and retrieved_at <= %s and coalesce(published_at, retrieved_at) between %s and %s""",
        (now, season, now, now - timedelta(days=4), now)).fetchone()
    collection = conn.execute(
        """select completed_at, sources from news_collection_runs where season = %s and completed_at <= %s
           order by completed_at desc limit 1""", (season, now)).fetchone()
    out["news"] = {"items": news_count, "pending": pending, "collected_at": collection[0] if collection else None,
                   "sources": collection[1] if collection else {}}
    if run_id:
        row = conn.execute("select brief from pipeline_brief_drafts where run_id = %s", (run_id,)).fetchone()
        if row:
            brief = row[0]
            out["brief"] = {k: brief.get(k) for k in ("gameweek", "deadline", "generated_at", "status", "to_check",
                                                    "state_verified", "free_transfers_confirmed", "bank")}
            out["brief"]["free_transfers"] = brief.get("steps", {}).get("champion", {}).get("free_transfers")
            out["brief"]["model"] = brief.get("steps", {}).get("champion", {}).get("model")
            out["brief"]["verification"] = brief.get("steps", {}).get("verify", {}).get("status")
    return out


def readiness(status: str, snap: dict, now: datetime, *, started: datetime | None = None,
              stages: dict | None = None) -> list[str]:
    """Blocking checks followed by conditions that require manual review."""
    from fpl_nexus.advisor.learned import LEARNED_VERSION, MAX_PREDICTION_AGE_HOURS
    from fpl_nexus.advisor.rules import MAX_FREE_TRANSFERS

    problems = []
    if status not in {"ok", "degraded"}:
        problems.append(f"pipeline {status}")
    gameweek, deadline = snap.get("gameweek"), snap.get("deadline")
    if deadline is None or deadline <= now or snap.get("fpl_deadline") != (gameweek, deadline):
        problems.append("open gameweek and deadline must agree with the current FPL ingest")
    fpl = snap.get("fpl_data_at")
    if fpl is None or not timedelta(0) <= now - fpl <= timedelta(hours=6) or (started and fpl < started):
        problems.append("FPL data missing, stale or outside this run")
    champ = snap.get("champion") or {}
    if champ.get("model") != LEARNED_VERSION or champ.get("gate_passed") is not True:
        problems.append("champion model version or gate is invalid")
    published = champ.get("published_at")
    if (published is None or not timedelta(0) <= now - published <= timedelta(hours=MAX_PREDICTION_AGE_HOURS)
            or (deadline and published >= deadline) or champ.get("through") != champ.get("latest_completed")):
        problems.append("champion forecasts are missing or stale")
    if champ.get("target") != gameweek or not champ.get("schedule_current"):
        problems.append("champion forecast schedule does not match the open decision")
    if not champ.get("expected") or champ.get("present") != champ["expected"]:
        problems.append("champion forecast coverage is incomplete")
    starts = snap.get("start_chances") or {}
    if not starts.get("expected") or starts.get("covered") != starts["expected"]:
        problems.append("start-probability coverage is incomplete for the current data and fixture schedule")
    brief = snap.get("brief")
    if not brief:
        problems.append("no brief generated by this run")
    else:
        if brief.get("model") != LEARNED_VERSION:
            problems.append("brief did not use the gated champion")
        if brief.get("gameweek") != gameweek or not deadline or brief.get("deadline") != deadline.isoformat():
            problems.append("brief gameweek or deadline disagrees with FPL")
        generated = brief.get("generated_at")
        when = datetime.fromisoformat(generated) if generated else None
        if when is None or (started and when < started) or (deadline and when >= deadline):
            problems.append("brief was generated outside this run or deadline")
        bank, free = brief.get("bank"), brief.get("free_transfers")
        if (brief.get("state_verified") is not True or brief.get("free_transfers_confirmed") is not True
                or type(bank) is not int or bank < 0 or type(free) is not int or not 0 <= free <= MAX_FREE_TRANSFERS):
            problems.append("current squad, bank and free transfers require verification")
        if brief.get("status") == "blocked" or brief.get("verification") not in {"ok", "warn"}:
            problems.append("brief failed verification")
        elif any(flag.split(":", 1)[0] in {"verify", "news", "minutes"} for flag in brief.get("to_check") or []):
            problems.append(BRIEF_CHECK)
    news = snap.get("news") or {}
    collected = news.get("collected_at")
    coverage = news.get("sources") or {}
    if (stages is not None and (stages.get("news_extract", {}).get("status") != "ok" or collected is None
            or not timedelta(0) <= now - collected <= timedelta(hours=6)
            or not coverage.get("fpl") or not any(ok for source, ok in coverage.items() if source != "fpl"))
            or news.get("pending")):
        problems.append(NEWS_CHECK)
    return problems


BRIEF_CHECK = "review the current brief flags"
NEWS_CHECK = "review current team news: extraction was unavailable or incomplete"


def verdict(problems: list[str], snap: dict) -> tuple[str, list[str]]:
    manual = {BRIEF_CHECK, NEWS_CHECK}
    blocking = [p for p in problems if p not in manual]
    if blocking:
        return "NOT READY", problems
    if problems:
        flags = list((snap.get("brief") or {}).get("to_check") or []) if BRIEF_CHECK in problems else []
        return "CHECK FIRST", flags + ([NEWS_CHECK] if NEWS_CHECK in problems else [])
    return "READY", []


def finalize_brief(conn, season: str, run_id: str, snap: dict, problems: list[str], label: str) -> None:
    from fpl_nexus.agents.brief import save

    if not snap.get("gameweek") or not snap.get("deadline"):
        return
    draft = conn.execute("select brief from pipeline_brief_drafts where run_id = %s", (run_id,)).fetchone()
    brief = draft[0] if draft and (snap.get("brief") or {}).get("gameweek") == snap["gameweek"] else {}
    if brief.get("deadline") != snap["deadline"].isoformat():
        brief = {}
    brief.setdefault("steps", {})
    brief.pop("decision_state", None)
    brief.setdefault("headline", "No verified recommendation from this run.")
    brief.setdefault("generated_at", datetime.now(UTC).isoformat())
    brief.update(season=season, gameweek=snap["gameweek"], deadline=snap["deadline"].isoformat(),
                 pipeline_run_id=run_id, readiness=label)
    brief["status"] = {"READY": "ready", "CHECK FIRST": "check", "NOT READY": "blocked"}[label]
    if label == "NOT READY":
        brief["headline"] = "No actionable recommendation from this run."
    brief["to_check"] = list(dict.fromkeys((brief.get("to_check") or []) + problems))
    save(conn, brief, commit=False)


def run(conn_factory, pipeline: str, stages: list[Stage], *, season: str, trigger: str = "local",
        runner=subprocess.run, log=print) -> dict:
    with conn_factory() as guard:
        if not try_lock(guard, LOCK_OWNER):
            return {"status": "refused", "reason": "another pipeline owns the warehouse lock"}
        return run_locked(conn_factory, guard, pipeline, stages, season, trigger, runner, log)


def run_when_free(attempt, wait_minutes: float, *, sleep=time.sleep, clock=time.monotonic, log=print) -> dict:
    """Call `attempt` until it is not refused, for up to `wait_minutes`; the last refusal is returned.

    Each attempt opens its own connections, so a waiting run holds no transaction.
    """
    limit = clock() + wait_minutes * 60
    result = attempt()
    if result["status"] == "refused" and clock() < limit:
        log(f"Waiting up to {wait_minutes:g} minutes: {result['reason']}.")
    while result["status"] == "refused" and (left := limit - clock()) > 0:
        sleep(min(LOCK_POLL_SECONDS, left))
        result = attempt()
    return result


def run_locked(conn_factory, guard, pipeline: str, stages: list[Stage], season: str, trigger: str, runner, log) -> dict:
    now = datetime.now(UTC)
    run_id = uuid.uuid4().hex[:16]
    with conn_factory() as conn:
        if not try_lock(conn, LOCK_STAGE):
            return {"status": "refused", "reason": "an earlier stage is still running"}
        if trigger.startswith("github "):
            prior = conn.execute(
                """select run_id from pipeline_runs where pipeline = %s and season = %s and trigger = %s
                   and status in ('ok', 'degraded') limit 1""", (pipeline, season, trigger)).fetchone()
            if prior:
                return {"status": "duplicate", "run_id": prior[0]}
        conn.execute(
            """update pipeline_runs set finished_at = %s, status = 'failed', detail = %s
               where status = 'running'""",
            (now, json.dumps({"interrupted": "warehouse lock released before finalization"})))
        conn.execute(
            """insert into pipeline_runs (run_id, pipeline, started_at, status, commit_sha, schema_version, season, trigger)
               values (%s, %s, %s, 'running', %s, %s, %s, %s)""",
            (run_id, pipeline, now, commit_sha(), schema_version(), season, trigger))
        conn.commit()

    def record(result: dict) -> None:
        guard.execute("select 1")
        with conn_factory() as conn:
            conn.execute(
                """insert into pipeline_stages (run_id, stage, mandatory, status, attempts, started_at, finished_at, error)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (run_id, result["stage"], result["mandatory"], result["status"], result["attempts"],
                 result["started_at"], result["finished_at"], result["error"]))
            conn.commit()

    log(f"Pipeline {pipeline} ({run_id}): {len(stages)} stages")
    stages = [replace(stage, env={**stage.env, "FPL_PIPELINE_RUN_ID": run_id}) for stage in stages]
    try:
        results = run_all(stages, record, runner, log)
    except BaseException as exc:      # interrupted, cancelled or timed out: never leave the run marked active
        with conn_factory() as conn:
            conn.execute("update pipeline_runs set finished_at = %s, status = 'failed', detail = %s where run_id = %s",
                         (datetime.now(UTC), json.dumps({"interrupted": type(exc).__name__}), run_id))
            conn.commit()
        raise
    status = outcome(results)
    decision_run = pipeline in {"deadline", "private_deadline", "preview"}
    with conn_factory() as conn:
        try:
            snap = snapshot(conn, season, run_id if decision_run else None)
        except Exception as exc:  # noqa: BLE001 - a snapshot failure must not hide the run's status
            conn.rollback()
            snap = {"error": f"{type(exc).__name__}: {exc}"}
        problems = readiness(status, snap, datetime.now(UTC), started=now, stages=results) if decision_run else []
        label = verdict(problems, snap)[0] if decision_run else None
        if pipeline == "deadline":
            finalize_brief(conn, season, run_id, snap, problems, label)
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
    if sys.argv[1:2] == ["_stage"]:
        execute_stage(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="run a pipeline with its manifest")
    go.add_argument("pipeline", choices=["train", "deadline", "ingest"])
    go.add_argument("--if-stale", action="store_true", help="train: retrain only when a gameweek finished")
    go.add_argument("--state", help="deadline: the confirmed current-state JSON")
    go.add_argument("--critique", action="store_true", help="deadline: add a model's critique to the brief")
    visibility = go.add_mutually_exclusive_group()
    visibility.add_argument("--preview", dest="deadline_mode", action="store_const", const="preview",
                            help="deadline: smoke-test the full readiness path")
    visibility.add_argument("--private", dest="deadline_mode", action="store_const", const="private_deadline",
                            help="deadline: render locally and keep the brief private")
    go.add_argument("--quick", action="store_true", help="deadline: skip challenger forecasts and extra analyses")
    go.add_argument("--wait-minutes", type=float, default=0,
                    help="wait this long for another pipeline to finish before refusing (default: refuse at once)")
    sub.add_parser("show", help="the latest runs and their stages")
    args = parser.parse_args()
    if args.command == "run" and (args.deadline_mode or args.quick) and args.pipeline != "deadline":
        parser.error("--preview, --private and --quick require the deadline pipeline")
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
    if args.pipeline == "train":
        stages = train_stages(args.if_stale)
    elif args.pipeline == "deadline":
        stages = deadline_stages(args.state, args.critique, quick=args.quick)
    else:
        stages = [
            Stage("schema", ("fpl_nexus.db.connection", "--check"), mandatory=True, timeout_minutes=5),
            Stage("ingest", ("fpl_nexus.ingest.live",), mandatory=True, depends=("schema",), timeout_minutes=25,
                  retries=1),
            Stage("rivals", ("fpl_nexus.advisor.field", "league"), depends=("ingest",), timeout_minutes=15),
        ]
    trigger = "local"
    if os.environ.get("GITHUB_RUN_ID"):
        trigger = f"github {os.environ['GITHUB_RUN_ID']} attempt {os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
    started = time.time()
    mode = args.deadline_mode or args.pipeline
    result = run_when_free(lambda: run(get_connection, mode, stages, season=season, trigger=trigger),
                           args.wait_minutes)
    if result["status"] == "refused":
        print(f"Refused: {result['reason']}")
        sys.exit(2)
    if result["status"] == "duplicate":
        print(f"Already completed by run {result['run_id']}.")
        return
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
        if mode == "private_deadline" and label != "NOT READY":
            from fpl_nexus.agents.__main__ import render

            with get_connection() as conn:
                brief = conn.execute("select brief from pipeline_brief_drafts where run_id=%s",
                                     (result["run_id"],)).fetchone()
            print(render(brief[0]))
    sys.exit(1 if result["status"] == "failed" or (args.pipeline == "deadline" and label == "NOT READY") else 0)


if __name__ == "__main__":
    main()
