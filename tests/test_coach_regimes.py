"""Coach regimes in the club rotation profiles (audit R12): changes only as observed, never guessed."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.ingest import coaches
from fpl_nexus.models import rotation

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
DAY = datetime(2026, 12, 6, 12, tzinfo=UTC)


def at(days: float) -> datetime:
    return DAY + timedelta(days=days)


def match(days: float, starters, early=0, subs=3) -> dict:
    return {"fixture": int(days * 10), "kickoff": at(days), "starters": set(starters), "early": early, "subs": subs}


def test_no_change_while_recorded_means_no_regime():
    found = rotation.regimes([(7, at(0), 1, "Coach A"), (7, at(1), 1, "Coach A")])
    assert found[7]["coach"] == "Coach A" and found[7]["change_by"] is None and found[7]["change_after"] is None
    split = rotation.coach_split([match(-3, range(11))], found[7])
    assert split["coach"] == "Coach A" and split["regime_matches"] is None


def test_a_change_lies_between_the_last_old_and_the_first_new_sighting():
    found = rotation.regimes([(7, at(2), 2, "Coach B"), (7, at(0), 1, "Coach A"), (7, at(1), 1, "Coach A"),
                              (7, at(3), 2, "Coach B")])
    assert found[7]["coach"] == "Coach B" and found[7]["previous"] == "Coach A"
    assert found[7]["change_after"] == at(1) and found[7]["change_by"] == at(2) and found[7]["recorded_from"] == at(0)


def test_a_return_counts_from_the_latest_arrival_and_a_missing_id_falls_back_to_the_name():
    rows = [(7, at(0), 1, "Coach A"), (7, at(1), None, "Caretaker"), (7, at(2), 1, "Coach A"),
            (8, at(0), None, None), (8, at(1), None, None)]
    found = rotation.regimes(rows)
    assert found[7]["change_after"] == at(1) and found[7]["change_by"] == at(2) and found[7]["previous"] == "Caretaker"
    assert found[8]["coach"] is None and found[8]["change_by"] is None     # none listed both times: no change


def test_the_regime_profile_uses_matches_after_the_change_and_only_counts_the_window():
    matches = [match(0, range(11)), match(1.5, range(11)),                 # 1.5 is inside the change window
               match(4, [*range(9), 20, 21], early=2, subs=5),             # 2 changes from the match before
               match(8, [*range(8), 20, 21, 22], subs=4)]                  # 1 change
    regime = {"coach": "Coach B", "change_after": at(1), "change_by": at(2), "previous": "Coach A"}
    split = rotation.coach_split(matches, regime)
    assert split["regime_matches"] == 2 and split["ambiguous_matches"] == 1
    assert split["regime_changes_per_match"] == 1.5 and split["regime_subs_per_match"] == 4.5
    assert split["regime_early_off_share"] == round(2 / 22, 3)
    assert split["coach_change_after"] == at(1) and split["coach_change_by"] == at(2)


def test_a_first_match_under_the_new_coach_compares_with_the_predecessors_last():
    matches = [match(0, range(11)), match(5, [*range(6), 30, 31, 32, 33, 34])]
    split = rotation.coach_split(matches, {"coach": "B", "change_after": at(1), "change_by": at(2), "previous": "A"})
    assert split["regime_matches"] == 1 and split["regime_changes_per_match"] == 5


def test_no_matches_yet_under_the_new_coach():
    split = rotation.coach_split([match(0, range(11))], {"coach": "B", "change_after": at(1), "change_by": at(2),
                                                         "previous": "A"})
    assert split["regime_matches"] == 0 and split["regime_changes_per_match"] is None
    assert split["regime_subs_per_match"] is None and split["ambiguous_matches"] == 0


def test_observations_keep_only_matched_clubs_and_never_invent_a_coach():
    teams = [{"id": 57, "coach": {"id": 9, "name": "Coach A"}}, {"id": 58, "coach": None}, {"id": 99}]
    rows = coaches.observations(teams, {57: 3, 58: 7}, "2026-27", DAY)
    assert [(r["club_code"], r["coach_id"], r["coach_name"]) for r in rows] == [(3, 9, "Coach A"), (7, None, None)]


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        yield connection
        connection.rollback()


@needs_db
def test_coach_observations_are_append_only(conn):
    coaches.store(conn, [{"season": "2099-00", "club_code": 3, "observed_at": DAY, "coach_id": 9,
                          "coach_name": "Coach A"}])
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("update club_coaches set coach_name = 'Someone else' where season = '2099-00'")


@needs_db
def test_rotation_columns_accept_a_regime(conn):
    item = {**rotation.profile([match(0, range(11)), match(4, range(11))]),
            **rotation.coach_split([match(0, range(11)), match(4, range(11))],
                                   {"coach": "B", "change_after": at(1), "change_by": at(2), "previous": "A"})}
    rotation.publish(conn, "2099-00", {1: item})
    row = conn.execute("select coach, regime_matches, ambiguous_matches from club_rotation where season = '2099-00'"
                       ).fetchone()
    assert row == ("B", 1, 0)
