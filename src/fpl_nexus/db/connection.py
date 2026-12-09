import argparse
from importlib import resources

import psycopg

from fpl_nexus.config import DATABASE_URL

REQUIRED_COLUMNS = {
    "data_refresh_status": {"open_gameweek", "open_deadline"},
    "gameweek_briefs": {"recorded_at"},
    "match_forecasts": {"odds_snapshot_id"},
    "odds_snapshots": {"snapshot_id", "fixture_gameweek", "kickoff_time", "source_kickoff_time", "recorded_at"},
    "forecast_runs": {"input_digest", "output_digest", "information_cutoff", "pipeline_run_id", "recorded_at"},
    "forecast_payloads": {"digest", "content"},
    "brief_decision_details": {"detail"},
    "pipeline_runs": {"schema_version", "detail"},
    "pipeline_stages": {"mandatory", "status"},
    "pipeline_brief_drafts": {"brief"},
    "transfer_flow_batches": {"deadline_time", "recorded_at", "player_count"},
    "price_outcomes": {"forecast_id", "actual_digest"},
    "news_collection_runs": {"completed_at", "sources"},
    "minutes_forecasts": {"recorded_at", "deadline_time", "fixture_ids"},
}


def get_connection() -> psycopg.Connection:
    if not DATABASE_URL:
        raise ValueError("Set DATABASE_URL (or SUPABASE_DATABASE_URL) before using the warehouse.")
    return psycopg.connect(DATABASE_URL, connect_timeout=15)


def init_schema() -> None:
    schema_sql = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with get_connection() as conn:
        conn.execute(schema_sql)
        conn.commit()


def check_schema(conn) -> None:
    """Check that the additive upgrade is present without acquiring DDL locks."""
    present = {(table, column) for table, column in conn.execute(
        """select table_name,column_name from information_schema.columns
           where table_schema='public' and table_name=any(%s)""", (list(REQUIRED_COLUMNS),))}
    missing = sorted(f"{table}.{column}" for table, columns in REQUIRED_COLUMNS.items()
                     for column in columns if (table, column) not in present)
    if missing:
        raise ValueError("Apply the additive schema before running the pipeline. Missing " + ", ".join(missing))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Apply or verify the FPL warehouse schema.")
    parser.add_argument("--check", action="store_true", help="verify required objects without applying migrations")
    if parser.parse_args().check:
        with get_connection() as conn:
            conn.execute("set transaction read only")
            check_schema(conn)
        print("Required schema is present.")
    else:
        init_schema()
        print("Schema applied.")
