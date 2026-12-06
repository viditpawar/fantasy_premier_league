"""Pipeline manifest (audit V6): failures are visible, mandatory ones stop dependents, runs never overlap."""

import os
import subprocess
from datetime import UTC, datetime, timedelta
from importlib import resources
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus import pipeline
from fpl_nexus.pipeline import Stage


def fake_runner(behaviour):
    """behaviour: stage module -> list of outcomes per attempt: 'ok', 'fail' or 'timeout'."""
    calls = []

    def run(command, **kwargs):
        module = command[2]
        calls.append(module)
        outcomes = behaviour.get(module, ["ok"])
        result = outcomes[min(sum(1 for c in calls if c == module) - 1, len(outcomes) - 1)]
        if result == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return SimpleNamespace(returncode=0 if result == "ok" else 1, stdout="", stderr="Traceback\nValueError: boom")

    return run, calls


STAGES = [
    Stage("ingest", ("m.ingest",), mandatory=True),
    Stage("odds", ("m.odds",), retries=1),
    Stage("champion", ("m.champion",), mandatory=True, depends=("ingest",)),
    Stage("shadow", ("m.shadow",), depends=("champion",)),
    Stage("brief", ("m.brief",), mandatory=True, depends=("champion",)),
]


def test_all_ok():
    runner, _ = fake_runner({})
    results = pipeline.run_all(STAGES, runner=runner, log=lambda *_: None)
    assert pipeline.outcome(results) == "ok" and [r["status"] for r in results.values()] == ["ok"] * 5


def test_an_optional_failure_degrades_but_does_not_stop_the_champion():
    runner, _ = fake_runner({"m.odds": ["fail", "fail"]})
    results = pipeline.run_all(STAGES, runner=runner, log=lambda *_: None)
    assert results["odds"]["status"] == "failed" and results["odds"]["attempts"] == 2   # retried once
    assert "ValueError: boom" in results["odds"]["error"]
    assert results["brief"]["status"] == "ok" and pipeline.outcome(results) == "degraded"


def test_a_retry_that_succeeds_is_ok():
    runner, _ = fake_runner({"m.odds": ["fail", "ok"]})
    results = pipeline.run_all(STAGES, runner=runner, log=lambda *_: None)
    assert results["odds"]["status"] == "ok" and results["odds"]["attempts"] == 2


def test_a_mandatory_failure_skips_its_dependents_and_fails_the_run():
    runner, calls = fake_runner({"m.ingest": ["fail"]})
    results = pipeline.run_all(STAGES, runner=runner, log=lambda *_: None)
    assert results["champion"]["status"] == "skipped" and results["brief"]["status"] == "skipped"
    assert results["shadow"]["status"] == "skipped"
    assert "m.champion" not in calls and "m.brief" not in calls      # never published on failed inputs
    assert pipeline.outcome(results) == "failed"


def test_a_timeout_is_recorded_as_such():
    runner, _ = fake_runner({"m.shadow": ["timeout"]})
    results = pipeline.run_all(STAGES, runner=runner, log=lambda *_: None)
    assert results["shadow"]["status"] == "timeout" and pipeline.outcome(results) == "degraded"


def test_readiness_lists_every_reason_a_deadline_run_is_not_ready():
    now = datetime(2026, 12, 12, 10, tzinfo=UTC)
    snap = {"fpl_data_at": now - timedelta(hours=8), "brief": {"status": "check"},
            "odds": {"fixtures": 10, "observed_before_deadline": 4}, "ledger": {"learned": {}, "nexus": {}}}
    problems = pipeline.readiness("degraded", snap, now)
    assert any("pipeline degraded" in p for p in problems)
    assert any("brief status is check" in p for p in problems)
    assert any("older than 6 hours" in p for p in problems)
    assert any("4 of 10 fixtures" in p for p in problems)
    assert any("no ensemble forecast" in p for p in problems)
    fresh = {"fpl_data_at": now, "brief": {"status": "ready"}, "odds": {"fixtures": 10, "observed_before_deadline": 10},
             "ledger": {s: {} for s in ("learned", "nexus", "ensemble", "fpl-ep")}}
    assert pipeline.readiness("ok", fresh, now) == []


def test_the_deadline_pipeline_makes_data_champion_and_brief_mandatory():
    stages = {s.name: s for s in pipeline.deadline_stages("state.json")}
    assert {n for n, s in stages.items() if s.mandatory} == {"schema", "ingest", "champion", "brief"}
    assert "--state" in stages["brief"].args and "state.json" in stages["brief"].args
    assert {s.name for s in pipeline.train_stages(True) if s.mandatory} == {"champion"}
    assert "--if-stale" in pipeline.train_stages(True)[0].args


# --- database ---------------------------------------------------------------------------------------------

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")


@pytest.fixture
def factory():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as conn:
        conn.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        conn.execute(schema)
        conn.execute("delete from pipeline_stages")
        conn.execute("delete from pipeline_runs")
        conn.commit()
    yield lambda: psycopg.connect(URL, connect_timeout=15)
    with psycopg.connect(URL, connect_timeout=15) as conn:
        conn.execute("delete from pipeline_stages")
        conn.execute("delete from pipeline_runs")


@needs_db
def test_a_run_writes_its_manifest_and_a_second_concurrent_run_is_refused(factory):
    runner, _ = fake_runner({"m.odds": ["fail", "fail"]})
    result = pipeline.run(factory, "train", STAGES, season="2099-00", runner=runner, log=lambda *_: None)
    assert result["status"] == "degraded"
    with factory() as conn:
        run = conn.execute("select status, schema_version from pipeline_runs where run_id = %s",
                           (result["run_id"],)).fetchone()
        stages = dict(conn.execute("select stage, status from pipeline_stages where run_id = %s",
                                   (result["run_id"],)).fetchall())
        assert run[0] == "degraded" and run[1] == pipeline.schema_version()
        assert stages["odds"] == "failed" and stages["brief"] == "ok"
        conn.execute("insert into pipeline_runs (run_id, pipeline, started_at, status) values ('x', 'deadline', now(), 'running')")
        conn.commit()
    refused = pipeline.run(factory, "train", STAGES, season="2099-00", runner=runner, log=lambda *_: None)
    assert refused["status"] == "refused"
    forced = pipeline.run(factory, "train", STAGES, season="2099-00", force=True, runner=runner, log=lambda *_: None)
    assert forced["status"] == "degraded"


@needs_db
def test_anon_cannot_read_the_manifest(factory):
    with factory() as conn:
        conn.execute("insert into pipeline_runs (run_id, pipeline, started_at, status) values ('y', 'train', now(), 'ok')")
        conn.execute("set local role anon")
        try:
            rows = conn.execute("select * from pipeline_runs").fetchall()
        except psycopg.errors.InsufficientPrivilege:
            rows = []
        assert rows == []
        conn.rollback()


def test_each_stage_report_stays_in_the_run_log():
    def runner(command, **kwargs):
        assert kwargs["encoding"] == "utf-8" and kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
        return SimpleNamespace(returncode=0, stdout="Gate passed: MAE 0.97\n", stderr="")

    lines = []
    result = pipeline.run_stage(Stage("champion", ("m.champion",), mandatory=True), runner=runner, log=lines.append)
    assert result["status"] == "ok" and any("Gate passed: MAE 0.97" in line for line in lines)


@needs_db
def test_an_interrupted_run_is_closed_as_failed_and_does_not_block_the_next(factory):
    def interrupted(command, **kwargs):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        pipeline.run(factory, "train", STAGES, season="2099-00", runner=interrupted, log=lambda *_: None)
    with factory() as conn:
        assert conn.execute("select status from pipeline_runs").fetchall() == [("failed",)]
    runner, _ = fake_runner({})
    assert pipeline.run(factory, "train", STAGES, season="2099-00", runner=runner, log=lambda *_: None)["status"] == "ok"
