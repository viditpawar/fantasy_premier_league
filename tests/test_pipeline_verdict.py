"""The deadline run's verdict: READY, CHECK FIRST (the brief's flags only) or NOT READY."""

from datetime import UTC, datetime, timedelta

from fpl_nexus import pipeline

NOW = datetime(2026, 12, 12, 10, tzinfo=UTC)
SOURCES = ("learned", "nexus", "ensemble", "fpl-ep")


def snap(brief_status="ready", hours=0, observed=10, to_check=()):
    return {"fpl_data_at": NOW - timedelta(hours=hours), "odds": {"fixtures": 10, "observed_before_deadline": observed},
            "brief": {"status": brief_status, "to_check": list(to_check)}, "ledger": {s: {} for s in SOURCES}}


def judge(status, s):
    return pipeline.verdict(pipeline.readiness(status, s, NOW), s)


def test_a_clean_run_is_ready():
    assert judge("ok", snap()) == ("READY", [])


def test_flags_alone_mean_check_first_and_list_the_flags():
    flags = ["decisions: nexus would roll", "minutes: 1 starter below a 60% start chance"]
    assert judge("ok", snap("check", to_check=flags)) == ("CHECK FIRST", flags)


def test_anything_else_is_not_ready_even_with_flags():
    label, problems = judge("ok", snap("check", hours=8))
    assert label == "NOT READY" and any("older than 6 hours" in p for p in problems)
    assert judge("degraded", snap("check"))[0] == "NOT READY"
    assert judge("ok", snap("check", observed=4))[0] == "NOT READY"
    label, problems = judge("ok", snap("blocked"))
    assert label == "NOT READY" and problems == ["brief status is blocked"]
    no_brief = {**snap(), "brief": None}
    assert judge("ok", no_brief) == ("NOT READY", ["no brief saved for the open deadline"])
