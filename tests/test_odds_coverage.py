"""Open-gameweek odds coverage: not yet published is the source's timing; published but not stored is a failure."""

from fpl_nexus.ingest.odds import coverage_status


def test_full_coverage_is_ok():
    assert coverage_status(listed=10, incomplete=0, observed=10, fixtures=10, hours_left=20)[0] == "ok"


def test_published_but_not_stored_is_an_error():
    level, message = coverage_status(listed=10, incomplete=0, observed=0, fixtures=10, hours_left=40)
    assert level == "error" and "collection or matching failure" in message
    assert coverage_status(listed=10, incomplete=0, observed=7, fixtures=10, hours_left=40)[0] == "error"


def test_not_yet_published_is_a_notice_then_a_warning_in_the_last_day():
    assert coverage_status(listed=0, incomplete=0, observed=0, fixtures=10, hours_left=64)[0] == "notice"
    level, message = coverage_status(listed=0, incomplete=0, observed=0, fixtures=10, hours_left=12)
    assert level == "warning" and "statistical fallback" in message


def test_rows_without_full_odds_warn_without_failing():
    assert coverage_status(listed=0, incomplete=2, observed=0, fixtures=10, hours_left=40)[0] == "warning"


def test_partial_publication_counts_only_what_is_missing():
    level, message = coverage_status(listed=8, incomplete=0, observed=8, fixtures=10, hours_left=30)
    assert level == "notice" and "2 of 10" in message


def test_the_deadline_pipeline_downloads_the_source_that_strict_odds_read():
    from fpl_nexus import pipeline
    from fpl_nexus.ingest import odds

    for quick in (False, True):
        stage = next(s for s in pipeline.deadline_stages(None, quick=quick) if s.name == "odds")
        assert stage.args[:2] == ("fpl_nexus.ingest.odds", "--current"), stage.args
    assert odds.SOURCE == "football-data"   # strict selection reads this source only
