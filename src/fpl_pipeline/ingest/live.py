"""Ingest the current season's live FPL data into Postgres."""

from datetime import UTC, datetime

import psycopg

from fpl_pipeline.api.fpl_client import FPLClient
from fpl_pipeline.config import FPL_EMAIL, FPL_PASSWORD, FPL_TEAM_ID, current_season
from fpl_pipeline.db.connection import get_connection


def ingest_teams(conn: psycopg.Connection, season: str, bootstrap: dict) -> None:
    rows = [
        (
            season,
            t["id"],
            t["code"],
            t["name"],
            t["short_name"],
            t["strength_overall_home"],
            t["strength_overall_away"],
            t["strength_attack_home"],
            t["strength_attack_away"],
            t["strength_defence_home"],
            t["strength_defence_away"],
        )
        for t in bootstrap["teams"]
    ]
    conn.cursor().executemany(
        """
        INSERT INTO teams (season, id, code, name, short_name, strength_overall_home,
            strength_overall_away, strength_attack_home, strength_attack_away,
            strength_defence_home, strength_defence_away)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            code = EXCLUDED.code,
            name = EXCLUDED.name,
            short_name = EXCLUDED.short_name,
            strength_overall_home = EXCLUDED.strength_overall_home,
            strength_overall_away = EXCLUDED.strength_overall_away,
            strength_attack_home = EXCLUDED.strength_attack_home,
            strength_attack_away = EXCLUDED.strength_attack_away,
            strength_defence_home = EXCLUDED.strength_defence_home,
            strength_defence_away = EXCLUDED.strength_defence_away
        """,
        rows,
    )


def ingest_players(conn: psycopg.Connection, season: str, bootstrap: dict) -> None:
    rows = [
        (
            season,
            p["id"],
            p["code"],
            p["first_name"],
            p["second_name"],
            p["web_name"],
            p["team"],
            p["element_type"],
            p["now_cost"],
            p["status"],
            p["news"],
            p["chance_of_playing_next_round"],
        )
        for p in bootstrap["elements"]
    ]
    conn.cursor().executemany(
        """
        INSERT INTO players (season, id, code, first_name, second_name, web_name,
            team_id, element_type, now_cost, status, news, chance_of_playing_next_round)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            code = EXCLUDED.code,
            first_name = EXCLUDED.first_name,
            second_name = EXCLUDED.second_name,
            web_name = EXCLUDED.web_name,
            team_id = EXCLUDED.team_id,
            element_type = EXCLUDED.element_type,
            now_cost = EXCLUDED.now_cost,
            status = EXCLUDED.status,
            news = EXCLUDED.news,
            chance_of_playing_next_round = EXCLUDED.chance_of_playing_next_round
        """,
        rows,
    )


def ingest_gameweeks(conn: psycopg.Connection, season: str, bootstrap: dict) -> None:
    rows = [
        (
            season,
            e["id"],
            e["name"],
            e["deadline_time"],
            e["finished"],
            e["is_current"],
            e["is_next"],
            e["average_entry_score"],
            e["highest_score"],
        )
        for e in bootstrap["events"]
    ]
    conn.cursor().executemany(
        """
        INSERT INTO gameweeks (season, id, name, deadline_time, finished,
            is_current, is_next, average_entry_score, highest_score)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            name = EXCLUDED.name,
            deadline_time = EXCLUDED.deadline_time,
            finished = EXCLUDED.finished,
            is_current = EXCLUDED.is_current,
            is_next = EXCLUDED.is_next,
            average_entry_score = EXCLUDED.average_entry_score,
            highest_score = EXCLUDED.highest_score
        """,
        rows,
    )


def ingest_fixtures(conn: psycopg.Connection, season: str, fixtures: list[dict]) -> None:
    rows = [
        (
            season,
            f["id"],
            f["event"],
            f["team_h"],
            f["team_a"],
            f["team_h_score"],
            f["team_a_score"],
            f["kickoff_time"],
            f["finished"],
            f.get("finished_provisional", f["finished"]),
            f["team_h_difficulty"],
            f["team_a_difficulty"],
        )
        for f in fixtures
    ]
    conn.cursor().executemany(
        """
        INSERT INTO fixtures (season, id, gameweek, team_h, team_a, team_h_score,
            team_a_score, kickoff_time, finished, finished_provisional,
            team_h_difficulty, team_a_difficulty)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (season, id) DO UPDATE SET
            gameweek = EXCLUDED.gameweek,
            team_h = EXCLUDED.team_h,
            team_a = EXCLUDED.team_a,
            team_h_score = EXCLUDED.team_h_score,
            team_a_score = EXCLUDED.team_a_score,
            kickoff_time = EXCLUDED.kickoff_time,
            finished = EXCLUDED.finished,
            finished_provisional = EXCLUDED.finished_provisional,
            team_h_difficulty = EXCLUDED.team_h_difficulty,
            team_a_difficulty = EXCLUDED.team_a_difficulty
        """,
        rows,
    )


def ingest_player_gameweek_stats(
    conn: psycopg.Connection,
    season: str,
    client: FPLClient,
    bootstrap: dict,
    fixtures: list[dict],
) -> None:
    player_team = {p["id"]: p["team"] for p in bootstrap["elements"]}
    player_code = {p["id"]: p["code"] for p in bootstrap["elements"]}
    fixture_by_id = {f["id"]: f for f in fixtures}
    element_by_id = {p["id"]: p for p in bootstrap["elements"]}

    played_gameweeks = [e["id"] for e in bootstrap["events"] if e["finished"] or e["is_current"]]
    # `selected_by_percent` / `transfers_in_event` / `transfers_out_event` / `now_cost` are
    # only exposed as a live snapshot on bootstrap-static elements (not per-gameweek via
    # event_live), so they're only meaningful for the most recent gameweek — applying them
    # to older, already-finished gameweeks would misrepresent them as historical values.
    latest_gameweek = played_gameweeks[-1] if played_gameweeks else None

    for gw in played_gameweeks:
        live = client.event_live(gw)
        rows = []
        for element in live["elements"]:
            player_id = element["id"]
            stats = element["stats"]
            explain = element.get("explain") or []
            fixture_id = explain[0]["fixture"] if explain else None
            team_id = player_team.get(player_id)
            fixture_count = sum(
                f.get("event") == gw and team_id in (f["team_h"], f["team_a"])
                for f in fixtures
            )
            if fixture_count > 1:
                # The statistics below are event totals, not one match's facts.
                fixture_id = None
            fixture = fixture_by_id.get(fixture_id) if fixture_id else None
            was_home = fixture["team_h"] == team_id if fixture else None
            opponent_team_id = None
            if fixture and was_home is not None:
                opponent_team_id = fixture["team_a"] if was_home else fixture["team_h"]

            element = element_by_id.get(player_id) if gw == latest_gameweek else None

            rows.append(
                (
                    season,
                    player_code.get(player_id),
                    player_id,
                    gw,
                    fixture_id,
                    team_id,
                    opponent_team_id,
                    was_home,
                    stats["minutes"],
                    stats["goals_scored"],
                    stats["assists"],
                    stats["clean_sheets"],
                    stats["goals_conceded"],
                    stats["own_goals"],
                    stats["penalties_saved"],
                    stats["penalties_missed"],
                    stats["yellow_cards"],
                    stats["red_cards"],
                    stats["saves"],
                    stats["bonus"],
                    stats["bps"],
                    stats["influence"],
                    stats["creativity"],
                    stats["threat"],
                    stats["ict_index"],
                    stats["total_points"],
                    element.get("now_cost") if element else None,
                    float(element["selected_by_percent"]) if element else None,
                    element.get("transfers_in_event") if element else None,
                    element.get("transfers_out_event") if element else None,
                    stats.get("expected_goals"),
                    stats.get("expected_assists"),
                    fixture_count,
                )
            )

        conn.cursor().executemany(
            """
            INSERT INTO player_gameweek_stats (season, player_code, player_id,
                gameweek, fixture_id, team_id, opponent_team_id, was_home,
                minutes, goals_scored, assists, clean_sheets, goals_conceded,
                own_goals, penalties_saved, penalties_missed, yellow_cards,
                red_cards, saves, bonus, bps, influence, creativity, threat,
                ict_index, total_points, value, selected, transfers_in,
                transfers_out, expected_goals, expected_assists, fixture_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s)
            ON CONFLICT (season, player_code, gameweek) DO UPDATE SET
                player_id = EXCLUDED.player_id,
                fixture_id = EXCLUDED.fixture_id,
                team_id = EXCLUDED.team_id,
                opponent_team_id = EXCLUDED.opponent_team_id,
                was_home = EXCLUDED.was_home,
                minutes = EXCLUDED.minutes,
                goals_scored = EXCLUDED.goals_scored,
                assists = EXCLUDED.assists,
                clean_sheets = EXCLUDED.clean_sheets,
                goals_conceded = EXCLUDED.goals_conceded,
                own_goals = EXCLUDED.own_goals,
                penalties_saved = EXCLUDED.penalties_saved,
                penalties_missed = EXCLUDED.penalties_missed,
                yellow_cards = EXCLUDED.yellow_cards,
                red_cards = EXCLUDED.red_cards,
                saves = EXCLUDED.saves,
                bonus = EXCLUDED.bonus,
                bps = EXCLUDED.bps,
                influence = EXCLUDED.influence,
                creativity = EXCLUDED.creativity,
                threat = EXCLUDED.threat,
                ict_index = EXCLUDED.ict_index,
                total_points = EXCLUDED.total_points,
                -- Snapshot fields are only supplied for the latest gameweek.
                -- Keep the first value (captured just after its deadline) so
                -- later runs neither erase it nor overwrite it with next
                -- week's price.
                value = COALESCE(player_gameweek_stats.value, EXCLUDED.value),
                selected = COALESCE(player_gameweek_stats.selected, EXCLUDED.selected),
                transfers_in = COALESCE(player_gameweek_stats.transfers_in, EXCLUDED.transfers_in),
                transfers_out = COALESCE(player_gameweek_stats.transfers_out, EXCLUDED.transfers_out),
                expected_goals = EXCLUDED.expected_goals,
                expected_assists = EXCLUDED.expected_assists,
                fixture_count = EXCLUDED.fixture_count
            """,
            rows,
        )


def backfill_gameweek_prices(
    conn: psycopg.Connection, season: str, client: FPLClient, limit: int | None = 150
) -> int:
    """Fill missing per-gameweek prices from each player's FPL history.

    Prices are a model feature; the live snapshot only covers the latest
    gameweek. Bounded per run so the scheduled ingest stays quick; it
    converges over a few runs and then does nothing.
    """
    missing = [
        row[0]
        for row in conn.execute(
            """
            select distinct s.player_id from player_gameweek_stats s
            join gameweeks g on g.season = s.season and g.id = s.gameweek
            where s.season = %s and g.finished and s.value is null
            order by s.player_id
            """,
            (season,),
        ).fetchall()
    ]
    updates = []
    for player_id in missing[:limit] if limit else missing:
        try:
            history = client.player_summary(player_id).get("history", [])
        except Exception as exc:  # noqa: BLE001 - one missing player must not fail the ingest
            print(f"  [prices] player {player_id}: {exc}")
            continue
        first = {}
        for match in history:
            first.setdefault(match["round"], match["value"])
        updates += [(value, season, player_id, gw) for gw, value in first.items()]
    if updates:
        conn.cursor().executemany(
            """
            update player_gameweek_stats set value = %s
            where season = %s and player_id = %s and gameweek = %s and value is null
            """,
            updates,
        )
    return len(missing)


def live_entry_totals(row: tuple, entry: dict) -> tuple:
    """Use the entry summary's live totals for the current gameweek.

    FPL's history endpoint keeps a gameweek's early points until its final
    data check, while the entry summary follows live scoring. Finished
    gameweeks are unchanged, and the next ingest replaces provisional values.
    """
    if row[2] != entry.get("current_event") or entry.get("summary_event_points") is None:
        return row
    live = list(row)
    live[3] = entry["summary_event_points"]
    live[4] = entry.get("summary_overall_points", row[4])
    live[5] = entry.get("summary_overall_rank", row[5])
    return tuple(live)


def ingest_manager(conn: psycopg.Connection, season: str, client: FPLClient, team_id: int, entry: dict) -> None:
    conn.cursor().execute(
        """
        INSERT INTO managers (team_id, name, player_first_name, player_last_name)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (team_id) DO UPDATE SET
            name = EXCLUDED.name,
            player_first_name = EXCLUDED.player_first_name,
            player_last_name = EXCLUDED.player_last_name
        """,
        (team_id, entry["name"], entry["player_first_name"], entry["player_last_name"]),
    )

    history = client.entry_history(team_id)
    rows = [
        (
            team_id,
            season,
            h["event"],
            h["points"],
            h["total_points"],
            h["overall_rank"],
            h["bank"],
            h["value"],
            h["event_transfers"],
            h["event_transfers_cost"],
            h["points_on_bench"],
        )
        for h in history["current"]
    ]
    rows = [live_entry_totals(row, entry) for row in rows]
    conn.cursor().executemany(
        """
        INSERT INTO manager_gameweek_history (team_id, season, gameweek, points,
            total_points, overall_rank, bank, team_value, event_transfers,
            event_transfers_cost, points_on_bench)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (team_id, season, gameweek) DO UPDATE SET
            points = EXCLUDED.points,
            total_points = EXCLUDED.total_points,
            overall_rank = EXCLUDED.overall_rank,
            bank = EXCLUDED.bank,
            team_value = EXCLUDED.team_value,
            event_transfers = EXCLUDED.event_transfers,
            event_transfers_cost = EXCLUDED.event_transfers_cost,
            points_on_bench = EXCLUDED.points_on_bench
        """,
        rows,
    )

    played_gameweeks = [h["event"] for h in history["current"]]
    for gw in played_gameweeks:
        picks = client.entry_picks(team_id, gw)
        pick_rows = [
            (
                team_id,
                season,
                gw,
                pick["element"],
                pick["position"],
                pick["multiplier"],
                pick["is_captain"],
                pick["is_vice_captain"],
            )
            for pick in picks["picks"]
        ]
        conn.cursor().executemany(
            """
            INSERT INTO manager_picks (team_id, season, gameweek, player_id,
                squad_position, multiplier, is_captain, is_vice_captain)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (team_id, season, gameweek, player_id) DO UPDATE SET
                squad_position = EXCLUDED.squad_position,
                multiplier = EXCLUDED.multiplier,
                is_captain = EXCLUDED.is_captain,
                is_vice_captain = EXCLUDED.is_vice_captain
            """,
            pick_rows,
        )

    if client.authenticated and played_gameweeks:
        ingest_selling_prices(conn, season, client, team_id, played_gameweeks[-1])


def ingest_selling_prices(
    conn: psycopg.Connection, season: str, client: FPLClient, team_id: int, gameweek: int
) -> None:
    """Real sell value (post profit-sharing) for the most recent gameweek's
    squad — only available once logged in. Best-effort: if the endpoint's
    shape doesn't match what's expected, skip quietly rather than fail the
    whole ingest over a budget-accuracy nicety.
    """
    try:
        my_team = client.my_team(team_id)
        rows = [
            (team_id, season, gameweek, pick["element"], pick.get("selling_price"))
            for pick in my_team.get("picks", [])
            if pick.get("selling_price") is not None
        ]
    except Exception as exc:  # noqa: BLE001 - best-effort enrichment, never fatal
        print(f"  [selling_price] skipped: {exc}")
        return

    if not rows:
        return

    conn.cursor().executemany(
        """
        UPDATE manager_picks SET selling_price = %s
        WHERE team_id = %s AND season = %s AND gameweek = %s AND player_id = %s
        """,
        [(selling_price, team_id, season, gameweek, player_id) for team_id, season, gameweek, player_id, selling_price in rows],
    )


def ingest_leagues(conn: psycopg.Connection, season: str, client: FPLClient, team_id: int, entry: dict) -> None:
    league_rows = [
        (team_id, season, league["id"], league["name"], league_type, league.get("entry_rank"), league.get("entry_last_rank"))
        for league_type in ("classic", "h2h")
        for league in entry["leagues"][league_type]
    ]
    conn.cursor().executemany(
        """
        INSERT INTO manager_leagues (team_id, season, league_id, league_name,
            league_type, entry_rank, entry_last_rank)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (team_id, season, league_id) DO UPDATE SET
            league_name = EXCLUDED.league_name,
            league_type = EXCLUDED.league_type,
            entry_rank = EXCLUDED.entry_rank,
            entry_last_rank = EXCLUDED.entry_last_rank
        """,
        league_rows,
    )

    for league in entry["leagues"]["classic"]:
        league_id = league["id"]
        results = []
        page = 1
        while page <= 3:
            standings = client.classic_league_standings(league_id, page)["standings"]
            results.extend(standings["results"])
            if not standings["has_next"]:
                break
            page += 1

        conn.cursor().execute("DELETE FROM league_standings WHERE season = %s AND league_id = %s", (season, league_id))
        # Standings re-rank between page fetches, so the same entry can appear on
        # two consecutive pages. Keep one row per entry (last one wins).
        by_entry = {
            r["entry"]: (season, league_id, r["entry"], r["entry_name"], r["player_name"],
                         r["rank"], r["last_rank"], r["total"], r.get("event_total"))
            for r in results
        }
        conn.cursor().executemany(
            """
            INSERT INTO league_standings (season, league_id, entry_team_id,
                entry_name, player_name, rank, last_rank, total, event_total)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (season, league_id, entry_team_id) DO UPDATE SET
                entry_name = EXCLUDED.entry_name,
                player_name = EXCLUDED.player_name,
                rank = EXCLUDED.rank,
                last_rank = EXCLUDED.last_rank,
                total = EXCLUDED.total,
                event_total = EXCLUDED.event_total
            """,
            list(by_entry.values()),
        )


def run_full_ingest() -> None:
    started_at = datetime.now(UTC)
    season = current_season()
    client = FPLClient()
    if FPL_EMAIL and FPL_PASSWORD:
        try:
            client.login(FPL_EMAIL, FPL_PASSWORD)
        except Exception as exc:  # noqa: BLE001 - login is a nicety (real sell price),
            # never worth failing the whole ingest over: a bad password, a network
            # blip, or FPL changing their login endpoint should all degrade to the
            # unauthenticated snapshot with unknown selling values, not crash here.
            print(f"  [auth] FPL login failed, continuing unauthenticated: {exc}")
    bootstrap = client.bootstrap_static()
    fixtures = client.fixtures()

    with get_connection() as conn:
        ingest_teams(conn, season, bootstrap)
        ingest_players(conn, season, bootstrap)
        ingest_gameweeks(conn, season, bootstrap)
        ingest_fixtures(conn, season, fixtures)
        ingest_player_gameweek_stats(conn, season, client, bootstrap, fixtures)
        backfill_gameweek_prices(conn, season, client)
        if FPL_TEAM_ID:
            team_id = int(FPL_TEAM_ID)
            entry = client.entry(team_id)
            ingest_manager(conn, season, client, team_id, entry)
            ingest_leagues(conn, season, client, team_id, entry)
        conn.execute(
            """
            INSERT INTO data_refresh_status (season, started_at, completed_at)
            VALUES (%s, %s, clock_timestamp())
            ON CONFLICT (season) DO UPDATE SET
                started_at = EXCLUDED.started_at,
                completed_at = EXCLUDED.completed_at
            """,
            (season, started_at),
        )
        conn.commit()


if __name__ == "__main__":
    run_full_ingest()
    print("Live ingest complete.")
