"""Deadline verdicts enforce current inputs and allow optional model failures."""

from datetime import UTC, datetime, timedelta

import pytest

from fpl_nexus import pipeline
from fpl_nexus.advisor.learned import LEARNED_VERSION

NOW = datetime(2026, 12, 12, 10, tzinfo=UTC)
DEADLINE = NOW + timedelta(hours=3)


def snap():
    return {"fpl_data_at": NOW, "gameweek": 16, "deadline": DEADLINE, "fpl_deadline": (16, DEADLINE),
            "champion": {"model": LEARNED_VERSION, "gate_passed": True, "published_at": NOW,
                         "target": 16, "schedule_current": True, "through": 15, "latest_completed": 15,
                         "expected": 4200, "present": 4200},
            "start_chances": {"expected": 700, "covered": 700},
            "brief": {"status": "ready", "verification": "ok", "gameweek": 16, "deadline": DEADLINE.isoformat(),
                      "generated_at": NOW.isoformat(), "model": LEARNED_VERSION,
                      "state_verified": True, "free_transfers_confirmed": True,
                      "bank": 0, "free_transfers": 0, "to_check": []}}


def judge(status, s, **kwargs):
    return pipeline.verdict(pipeline.readiness(status, s, NOW, **kwargs), s)


def test_a_clean_run_and_optional_model_failure_both_allow_the_champion():
    assert judge("ok", snap()) == ("READY", [])
    assert judge("degraded", snap()) == ("READY", [])


def test_flags_and_unread_news_require_review():
    s = snap()
    flags = ["minutes: 1 starter below a 60% start chance"]
    s["brief"]["to_check"] = flags
    assert judge("ok", s) == ("CHECK FIRST", flags)
    assert judge("degraded", s, stages={}) == ("CHECK FIRST", flags + [pipeline.NEWS_CHECK])


@pytest.mark.parametrize(("key", "value", "problem"), [
    ("fpl_data_at", NOW - timedelta(hours=8), "FPL data missing"),
    ("fpl_deadline", (15, DEADLINE), "open gameweek"),
    ("start_chances", {"covered": 699, "expected": 700}, "start-probability"),
    ("brief", None, "no brief generated"),
])
def test_blocking_inputs(key, value, problem):
    s = snap()
    s[key] = value
    label, problems = judge("degraded", s)
    assert label == "NOT READY" and any(problem in p for p in problems)


def test_output_from_an_older_run_cannot_pass():
    s = snap()
    s["brief"]["generated_at"] = (NOW - timedelta(minutes=10)).isoformat()
    label, problems = judge("ok", s, started=NOW - timedelta(minutes=5))
    assert label == "NOT READY" and any("brief was generated outside" in p for p in problems)


def test_mandatory_failure_or_unconfirmed_bank_blocks_a_ready_draft():
    assert judge("failed", snap())[0] == "NOT READY"
    s = snap()
    s["brief"]["bank"] = None
    assert judge("ok", s)[0] == "NOT READY"
