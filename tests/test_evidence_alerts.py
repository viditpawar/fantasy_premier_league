"""Alerts for missing time-critical evidence; data that only needs more gameweeks never alerts."""

from datetime import UTC, datetime, timedelta

from fpl_nexus.evaluate.evidence import alerts

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def result(states: dict, open_deadline=(15, NOW + timedelta(hours=10))):
    return {"rows": [{"dataset": name, "state": state, "evidence": f"{name} evidence"} for name, state in states.items()],
            "open_deadline": open_deadline}


def test_waiting_for_gameweeks_is_not_an_alert():
    quiet = result({"Forecast × optimizer": "missing", "News-adjusted minutes": "missing",
                    "Prospective forecast comparison": "missing", "Open price observation window": "pending",
                    "Minutes forecasts": "collecting"})
    assert alerts(quiet, NOW, (14, NOW - timedelta(days=7)), {14}) == []


def test_hosted_collection_failures_are_errors():
    found = alerts(result({"Open price observation window": "missing", "Minutes forecasts": "missing"}),
                   NOW, (14, NOW - timedelta(hours=9)), set())
    assert [level for level, _ in found] == ["error", "error", "error"]
    assert "GW14 effective ownership" in found[2][1]


def test_effective_ownership_has_a_grace_period():
    assert alerts(result({}), NOW, (14, NOW - timedelta(hours=2)), set()) == []


def test_a_missing_decision_run_warns_only_close_to_the_deadline():
    far = result({"Deadline preparation": "pending"})
    near = result({"Deadline preparation": "blocked"}, open_deadline=(15, NOW + timedelta(hours=2)))
    ready = result({"Deadline preparation": "ready"}, open_deadline=(15, NOW + timedelta(hours=2)))
    assert alerts(far, NOW, None, set()) == []
    assert alerts(near, NOW, None, set())[0][0] == "warning"
    assert alerts(ready, NOW, None, set()) == []
