"""A run can wait for another pipeline's lock; a lock that never frees is still a refusal."""

from fpl_nexus import pipeline

REFUSED = {"status": "refused", "reason": "another pipeline owns the warehouse lock"}


def wait(results, minutes):
    now, calls, results = [0.0], [], iter(results)

    def attempt():
        calls.append(now[0])
        return next(results, REFUSED)

    def sleep(seconds):
        now[0] += seconds

    return pipeline.run_when_free(attempt, minutes, sleep=sleep, clock=lambda: now[0], log=lambda *_: None), calls


def test_it_runs_once_the_lock_is_free():
    result, calls = wait([REFUSED, REFUSED, {"status": "ok"}], 30)
    assert result["status"] == "ok" and calls == [0, 20, 40]


def test_a_lock_that_never_frees_is_still_refused():
    result, calls = wait([], 1)
    assert result == REFUSED and calls == [0, 20, 40, 60]


def test_without_a_wait_it_refuses_at_once():
    assert wait([], 0) == (REFUSED, [0])


def test_a_failed_run_is_never_retried():
    result, calls = wait([{"status": "failed"}], 30)
    assert result["status"] == "failed" and calls == [0]
