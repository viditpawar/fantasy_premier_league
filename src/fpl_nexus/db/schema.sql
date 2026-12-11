-- Every table is scoped by `season` (e.g. '2025-26') so historical seasons and
-- the current live season can coexist. `player_code` is FPL's stable player
-- identifier across seasons; `player_id`/element ids are only stable within a
-- single season, so cross-season joins should go through `player_code`.

CREATE TABLE IF NOT EXISTS teams (
    season TEXT NOT NULL,
    id INT NOT NULL,
    code INT,
    name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    strength_overall_home INT,
    strength_overall_away INT,
    strength_attack_home INT,
    strength_attack_away INT,
    strength_defence_home INT,
    strength_defence_away INT,
    PRIMARY KEY (season, id)
);

ALTER TABLE teams ADD COLUMN IF NOT EXISTS code INT;

CREATE TABLE IF NOT EXISTS players (
    season TEXT NOT NULL,
    id INT NOT NULL,
    code INT NOT NULL,
    first_name TEXT,
    second_name TEXT,
    web_name TEXT NOT NULL,
    team_id INT NOT NULL,
    element_type INT NOT NULL,
    now_cost INT NOT NULL,
    status TEXT,
    news TEXT,
    chance_of_playing_next_round INT,
    PRIMARY KEY (season, id),
    FOREIGN KEY (season, team_id) REFERENCES teams (season, id)
);

ALTER TABLE players ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS news TEXT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS chance_of_playing_next_round INT;

CREATE TABLE IF NOT EXISTS gameweeks (
    season TEXT NOT NULL,
    id INT NOT NULL,
    name TEXT NOT NULL,
    deadline_time TIMESTAMPTZ,
    finished BOOLEAN NOT NULL DEFAULT FALSE,
    is_current BOOLEAN NOT NULL DEFAULT FALSE,
    is_next BOOLEAN NOT NULL DEFAULT FALSE,
    average_entry_score INT,
    highest_score INT,
    PRIMARY KEY (season, id)
);

CREATE TABLE IF NOT EXISTS fixtures (
    season TEXT NOT NULL,
    id INT NOT NULL,
    gameweek INT,
    team_h INT NOT NULL,
    team_a INT NOT NULL,
    team_h_score INT,
    team_a_score INT,
    kickoff_time TIMESTAMPTZ,
    finished BOOLEAN NOT NULL DEFAULT FALSE,
    team_h_difficulty INT,
    team_a_difficulty INT,
    PRIMARY KEY (season, id),
    FOREIGN KEY (season, team_h) REFERENCES teams (season, id),
    FOREIGN KEY (season, team_a) REFERENCES teams (season, id)
);

-- True once the match has ended, before FPL's final data check sets
-- `finished`. Lets the advisor use a gameweek's results the same day.
ALTER TABLE fixtures ADD COLUMN IF NOT EXISTS finished_provisional BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE fixtures ADD COLUMN IF NOT EXISTS team_h_difficulty INT;
ALTER TABLE fixtures ADD COLUMN IF NOT EXISTS team_a_difficulty INT;

-- One row per player per gameweek: the core historical fact table the AI
-- advisor reasons over.
CREATE TABLE IF NOT EXISTS player_gameweek_stats (
    season TEXT NOT NULL,
    player_code INT NOT NULL,
    player_id INT NOT NULL,
    gameweek INT NOT NULL,
    fixture_id INT,
    team_id INT,
    opponent_team_id INT,
    was_home BOOLEAN,
    minutes INT NOT NULL DEFAULT 0,
    goals_scored INT NOT NULL DEFAULT 0,
    assists INT NOT NULL DEFAULT 0,
    clean_sheets INT NOT NULL DEFAULT 0,
    goals_conceded INT NOT NULL DEFAULT 0,
    own_goals INT NOT NULL DEFAULT 0,
    penalties_saved INT NOT NULL DEFAULT 0,
    penalties_missed INT NOT NULL DEFAULT 0,
    yellow_cards INT NOT NULL DEFAULT 0,
    red_cards INT NOT NULL DEFAULT 0,
    saves INT NOT NULL DEFAULT 0,
    bonus INT NOT NULL DEFAULT 0,
    bps INT NOT NULL DEFAULT 0,
    influence NUMERIC,
    creativity NUMERIC,
    threat NUMERIC,
    ict_index NUMERIC,
    total_points INT NOT NULL DEFAULT 0,
    value INT,
    selected NUMERIC,
    transfers_in INT,
    transfers_out INT,
    PRIMARY KEY (season, player_code, gameweek)
);

-- Nullable for seasons/sources without underlying data. NULL is not zero.
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS expected_goals NUMERIC;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS expected_assists NUMERIC;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS fixture_count INT;

-- Underlying match numbers for the component models. Starts and expected
-- goals conceded exist from 2022-23; defensive contributions (the 2025-26
-- scoring rule) and their parts from 2025-26. NULL means not reported.
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS starts INT;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS expected_goals_conceded NUMERIC;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS defensive_contribution INT;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS clearances_blocks_interceptions INT;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS recoveries INT;
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS tackles INT;
-- FPL's expected points from the historical archive, recorded after each
-- gameweek, so they include its result. Not a fair baseline and never a model
-- input; the ledger's fpl-ep is FPL's real pre-deadline forecast.
ALTER TABLE player_gameweek_stats ADD COLUMN IF NOT EXISTS fpl_xp NUMERIC;

-- `selected` holds FPL's selected_by_percent (e.g. 42.3), not a raw count —
-- was originally INT, which truncated/rejected the decimal. v_player_season
-- (defined further down) depends on this column, so it must be dropped first
-- and is recreated by this same script's CREATE OR REPLACE VIEW below.
DROP VIEW IF EXISTS v_player_season;
ALTER TABLE player_gameweek_stats ALTER COLUMN selected TYPE NUMERIC;

CREATE TABLE IF NOT EXISTS managers (
    team_id INT PRIMARY KEY,
    name TEXT,
    player_first_name TEXT,
    player_last_name TEXT
);

CREATE TABLE IF NOT EXISTS manager_gameweek_history (
    team_id INT NOT NULL REFERENCES managers (team_id),
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    points INT,
    total_points INT,
    overall_rank INT,
    bank INT,
    team_value INT,
    event_transfers INT,
    event_transfers_cost INT,
    points_on_bench INT,
    PRIMARY KEY (team_id, season, gameweek)
);

CREATE TABLE IF NOT EXISTS manager_picks (
    team_id INT NOT NULL REFERENCES managers (team_id),
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_id INT NOT NULL,
    player_code INT,
    squad_position INT,
    multiplier INT NOT NULL DEFAULT 1,
    is_captain BOOLEAN NOT NULL DEFAULT FALSE,
    is_vice_captain BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (team_id, season, gameweek, player_id)
);

-- Only populated for the most recent gameweek, and only when FPL_EMAIL /
-- FPL_PASSWORD are configured — the real sell price (after FPL's
-- profit-sharing rule) is exposed solely via the authenticated my-team
-- endpoint, never the public picks endpoint this table is otherwise filled
-- from. NULL means unknown; market price is not a verified selling value.
ALTER TABLE manager_picks ADD COLUMN IF NOT EXISTS selling_price INT;

-- Latest manually generated, validated advisor output. Written by --apply
-- and read by the frontend; no LLM API or scheduled generation is involved.
CREATE TABLE IF NOT EXISTS advisor_suggestions (
    team_id INT NOT NULL REFERENCES managers (team_id),
    season TEXT NOT NULL,
    for_gameweek INT NOT NULL,
    free_transfers INT NOT NULL,
    suggestion JSONB NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (team_id, season, for_gameweek)
);

-- Committed atomically with a successful live ingest; never a page-view time.
CREATE TABLE IF NOT EXISTS data_refresh_status (
    season TEXT PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ NOT NULL
);
ALTER TABLE data_refresh_status ADD COLUMN IF NOT EXISTS open_gameweek INT;
ALTER TABLE data_refresh_status ADD COLUMN IF NOT EXISTS open_deadline TIMESTAMPTZ;

-- Every classic/h2h league the manager belongs to, with their own current
-- and previous rank in it (from the FPL entry endpoint).
CREATE TABLE IF NOT EXISTS manager_leagues (
    team_id INT NOT NULL REFERENCES managers (team_id),
    season TEXT NOT NULL,
    league_id INT NOT NULL,
    league_name TEXT NOT NULL,
    league_type TEXT NOT NULL,
    entry_rank INT,
    entry_last_rank INT,
    PRIMARY KEY (team_id, season, league_id)
);

-- Standings snapshot (top pages only) for classic leagues. Head-to-head
-- leagues aren't populated here (different scoring model) — they still
-- appear in manager_leagues, just without a standings table.
CREATE TABLE IF NOT EXISTS league_standings (
    season TEXT NOT NULL,
    league_id INT NOT NULL,
    entry_team_id INT NOT NULL,
    entry_name TEXT,
    player_name TEXT,
    rank INT,
    last_rank INT,
    total INT,
    event_total INT,
    PRIMARY KEY (season, league_id, entry_team_id)
);

-- Learned points model output, published by `advisor --train` only after
-- the evaluation gate passes. Raw per-gameweek predictions (doubles summed,
-- blanks zero) before availability; readers apply current injury status.
CREATE TABLE IF NOT EXISTS prediction_runs (
    season TEXT PRIMARY KEY,
    model_version TEXT NOT NULL,
    trained_through INT NOT NULL,
    from_gameweek INT,
    gate_passed BOOLEAN NOT NULL,
    summary JSONB NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS player_predictions (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    predicted_points NUMERIC NOT NULL,
    p60 NUMERIC,
    PRIMARY KEY (season, gameweek, player_code)
);

-- Prediction ledger (FPL Nexus). `player_predictions` is replaced by every
-- training run; the ledger keeps, per source, the last forecast made before
-- each deadline so every gameweek's accuracy can be measured afterwards.
-- `deadline_gw` is the first gameweek whose deadline had not yet passed when
-- the forecast was made; rows cover it and the gameweeks after it.
CREATE TABLE IF NOT EXISTS ledger_runs (
    season TEXT NOT NULL,
    deadline_gw INT NOT NULL,
    source TEXT NOT NULL,
    model_version TEXT,
    trained_through INT,
    gate_passed BOOLEAN,
    deadline_time TIMESTAMPTZ NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, deadline_gw, source)
);

-- `availability` is FPL's playing chance when the forecast was made
-- (0 to 1); NULL means the forecast already includes it.
CREATE TABLE IF NOT EXISTS ledger_predictions (
    season TEXT NOT NULL,
    deadline_gw INT NOT NULL,
    source TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    predicted_points NUMERIC NOT NULL,
    p60 NUMERIC,
    availability NUMERIC,
    PRIMARY KEY (season, deadline_gw, source, gameweek, player_code),
    FOREIGN KEY (season, deadline_gw, source)
        REFERENCES ledger_runs (season, deadline_gw, source) ON DELETE CASCADE
);

-- Match model forecasts (FPL Nexus phase 1), kept per deadline like the
-- ledger: the last forecast made before `deadline_gw`'s deadline for every
-- fixture in it and the following gameweeks.
CREATE TABLE IF NOT EXISTS match_forecasts (
    season TEXT NOT NULL,
    deadline_gw INT NOT NULL,
    model TEXT NOT NULL,
    fixture_id INT NOT NULL,
    gameweek INT NOT NULL,
    home_goals NUMERIC NOT NULL,
    away_goals NUMERIC NOT NULL,
    p_home NUMERIC NOT NULL,
    p_draw NUMERIC NOT NULL,
    p_away NUMERIC NOT NULL,
    home_clean_sheet NUMERIC NOT NULL,
    away_clean_sheet NUMERIC NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, deadline_gw, model, fixture_id)
);

-- Bookmaker odds per fixture (FPL Nexus), from football-data.co.uk's free
-- files: average pre-closing odds with the margin removed, and the Poisson
-- rates they imply. `collected_at` is an estimate (Friday or Tuesday
-- afternoon); the match model uses odds only if it is no later than the
-- fixture's gameweek deadline.
CREATE TABLE IF NOT EXISTS fixture_odds (
    season TEXT NOT NULL,
    fixture_id INT NOT NULL,
    source TEXT NOT NULL,
    match_date DATE NOT NULL,
    collected_at TIMESTAMPTZ NOT NULL,
    p_home NUMERIC NOT NULL,
    p_draw NUMERIC NOT NULL,
    p_away NUMERIC NOT NULL,
    p_over_2_5 NUMERIC NOT NULL,
    home_goals NUMERIC NOT NULL,
    away_goals NUMERIC NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, fixture_id, source)
);

-- Champions League matches involving Premier League clubs (FPL Nexus, D4),
-- from football-data.org's free tier (2023-24 on), for fixture congestion.
-- Clubs carry FPL's stable club code; the other side may be a foreign club (null code).
CREATE TABLE IF NOT EXISTS club_matches (
    source_id BIGINT PRIMARY KEY,
    competition TEXT NOT NULL,
    season TEXT NOT NULL,
    kickoff TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL,
    stage TEXT,
    home_code INT,
    away_code INT,
    home_name TEXT NOT NULL,
    away_name TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS club_matches_season ON club_matches (season);

-- Weekly price-change chances (FPL Nexus, models/prices.py): rise, fall or no change
-- in the week after the open deadline. Information only; replaced on each publish.
CREATE TABLE IF NOT EXISTS price_outlook (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_id INT NOT NULL,
    player_code INT,
    p_fall NUMERIC NOT NULL,
    p_none NUMERIC NOT NULL,
    p_rise NUMERIC NOT NULL,
    price NUMERIC,
    ownership NUMERIC,
    net_transfers INT,
    model TEXT NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (season, gameweek, player_id)
);

-- Timestamped player snapshots (FPL Nexus): a row whenever a player's status,
-- news, chance of playing, penalty or set-piece order, or price changes, so
-- any model can ask what was known before a deadline. Ownership is stored
-- with each row but does not by itself create one.
CREATE TABLE IF NOT EXISTS player_snapshots (
    season TEXT NOT NULL,
    taken_at TIMESTAMPTZ NOT NULL,
    player_code INT NOT NULL,
    player_id INT NOT NULL,
    status TEXT,
    news TEXT,
    news_added TIMESTAMPTZ,
    chance_of_playing_this_round INT,
    chance_of_playing_next_round INT,
    penalties_order INT,
    corners_and_indirect_freekicks_order INT,
    direct_freekicks_order INT,
    now_cost INT,
    selected_by_percent NUMERIC,
    PRIMARY KEY (season, player_code, taken_at)
);

-- How each club changes its side (descriptive; models/rotation.py).
CREATE TABLE IF NOT EXISTS club_rotation (
    season TEXT NOT NULL,
    team_id INT NOT NULL,
    matches INT NOT NULL,
    changes_per_match NUMERIC,
    changes_recent NUMERIC,
    players_started INT,
    early_off_share NUMERIC,
    subs_per_match NUMERIC,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, team_id)
);
-- Coach regimes (audit R12, models/rotation.py): the current coach from
-- `club_coaches` and, when a change was observed, the same figures over the
-- matches played after it. Additive columns; older rows keep nulls.
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS coach TEXT;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS coach_change_after TIMESTAMPTZ;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS coach_change_by TIMESTAMPTZ;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS regime_matches INT;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS regime_changes_per_match NUMERIC;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS regime_early_off_share NUMERIC;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS regime_subs_per_match NUMERIC;
ALTER TABLE club_rotation ADD COLUMN IF NOT EXISTS ambiguous_matches INT;

-- Transfer flow for a future price-change model: FPL's running transfer totals
-- for the gameweek, for the ~150 players moving most at each ingest.
CREATE TABLE IF NOT EXISTS player_transfer_flow (
    season TEXT NOT NULL,
    taken_at TIMESTAMPTZ NOT NULL,
    player_code INT NOT NULL,
    transfers_in INT NOT NULL,
    transfers_out INT NOT NULL,
    now_cost INT,
    selected_by_percent NUMERIC,
    cost_change_event INT,
    PRIMARY KEY (season, player_code, taken_at)
);

-- Similar players and unusual finishing (blueprint 06 analyses; reports, not
-- model inputs). `similar_codes` lists player codes, nearest first.
CREATE TABLE IF NOT EXISTS player_profiles (
    season TEXT NOT NULL,
    player_code INT NOT NULL,
    position TEXT NOT NULL,
    minutes INT NOT NULL,
    group_id INT,
    group_label TEXT,
    similar_codes INT[],
    goals INT,
    expected_goals NUMERIC,
    goals_tail NUMERIC,
    goals_flag TEXT,
    assists INT,
    expected_assists NUMERIC,
    assists_tail NUMERIC,
    assists_flag TEXT,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, player_code)
);

CREATE TABLE IF NOT EXISTS club_finishing (
    season TEXT NOT NULL,
    team_id INT NOT NULL,
    matches INT NOT NULL,
    goals_for INT,
    xg_for NUMERIC,
    for_tail NUMERIC,
    for_flag TEXT,
    goals_against INT,
    xg_against NUMERIC,
    against_tail NUMERIC,
    against_flag TEXT,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, team_id)
);

-- Mini-league rivals' effective ownership for a gameweek whose deadline has
-- passed (exact: picks are public then). Totals only, no rival ids.
CREATE TABLE IF NOT EXISTS league_rival_eo (
    season TEXT NOT NULL,
    league_id INT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    eo NUMERIC NOT NULL,
    owned NUMERIC NOT NULL,
    captained NUMERIC NOT NULL,
    rivals INT NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, league_id, gameweek, player_code)
);

-- The append-only experiment log: every test, its result and the decision.
-- Code only inserts; a changed decision is a new row.
CREATE TABLE IF NOT EXISTS experiment_log (
    id BIGSERIAL PRIMARY KEY,
    logged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    run_on DATE NOT NULL,
    name TEXT NOT NULL,
    tuned_on TEXT,
    result TEXT NOT NULL,
    decision TEXT NOT NULL,
    detail JSONB,
    commit_sha TEXT,
    source TEXT NOT NULL DEFAULT 'run'
);

-- Verdicts of fixed historical checks, so pages word their claims by them.
CREATE TABLE IF NOT EXISTS analysis_checks (
    name TEXT PRIMARY KEY,
    passed BOOLEAN NOT NULL,
    detail JSONB,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The open gameweek's simulated outlook for every player (FPL Nexus phase 3,
-- shadow), for the website: points range, blank (2 or fewer) and haul (10 or
-- more) chances. Replaced on every publish; only the latest gameweek is kept.
CREATE TABLE IF NOT EXISTS nexus_outlook (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    model TEXT NOT NULL,
    trained_through INT,
    mean NUMERIC NOT NULL,
    p10 NUMERIC NOT NULL,
    p50 NUMERIC NOT NULL,
    p90 NUMERIC NOT NULL,
    blank NUMERIC NOT NULL,
    haul NUMERIC NOT NULL,
    availability NUMERIC,
    fixture TEXT,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek, player_code)
);

-- Start chances for the open gameweek (FPL Nexus start model, shadow): start,
-- substitute appearance and no appearance, before team news. Only the latest
-- forecast: every publish is also appended to `minutes_forecasts` (below).
CREATE TABLE IF NOT EXISTS nexus_minutes (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    model TEXT NOT NULL,
    p_start NUMERIC NOT NULL,
    p_sub NUMERIC NOT NULL,
    p_none NUMERIC NOT NULL,
    p60_start NUMERIC NOT NULL,
    minutes_start NUMERIC NOT NULL,
    expected_minutes NUMERIC NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek, player_code)
);

-- Football news (FPL Nexus phase 6). Items are headlines and the feed's own
-- short summary with a link, never whole articles. FPL's official status
-- changes (from player_snapshots) are items too, with source 'fpl'.
CREATE TABLE IF NOT EXISTS news_items (
    id BIGSERIAL PRIMARY KEY,
    season TEXT NOT NULL,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    credibility NUMERIC NOT NULL,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    summary TEXT,
    title_key TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    retrieved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    player_codes INT[] NOT NULL DEFAULT '{}',
    club_codes INT[] NOT NULL DEFAULT '{}',
    extracted_at TIMESTAMPTZ,
    embedded_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS news_items_published ON news_items (season, published_at DESC);
CREATE INDEX IF NOT EXISTS news_items_players ON news_items USING GIN (player_codes);
CREATE INDEX IF NOT EXISTS news_items_text ON news_items
    USING GIN (to_tsvector('english', title || ' ' || coalesce(summary, '')));

-- Structured claims from news items: by rule for FPL's own news, by a local
-- language model for headlines. `quote` is verbatim from the item, checked in
-- code; claims that fail the checks are never stored.
CREATE TABLE IF NOT EXISTS news_signals (
    id BIGSERIAL PRIMARY KEY,
    item_id BIGINT NOT NULL REFERENCES news_items (id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    player_code INT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    expected_return DATE,
    confirmed BOOLEAN NOT NULL,
    quote TEXT NOT NULL,
    extractor TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (item_id, player_code, kind)
);
CREATE INDEX IF NOT EXISTS news_signals_player ON news_signals (season, player_code);

-- Embeddings for retrieval, where the pgvector extension exists (Supabase has
-- it; a plain local Postgres may not, and retrieval then uses keywords only).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        CREATE EXTENSION IF NOT EXISTS vector;
        CREATE TABLE IF NOT EXISTS news_embeddings (
            item_id BIGINT PRIMARY KEY REFERENCES news_items (id) ON DELETE CASCADE,
            model TEXT NOT NULL,
            embedding vector(768) NOT NULL
        );
        ALTER TABLE news_embeddings ENABLE ROW LEVEL SECURITY;
    END IF;
END $$;

-- Public read-only access for the frontend (Supabase anon key). The ingest
-- job connects as the table owner, which bypasses RLS, so this only
-- restricts anonymous/frontend access, never the pipeline itself. Only
-- applies on Supabase, which provisions the `anon` role; local Docker
-- Postgres has no such role and isn't exposed publicly, so this is a no-op
-- there.
DO $$
DECLARE
    t TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        FOR t IN SELECT unnest(ARRAY['teams', 'players', 'gameweeks', 'fixtures',
            'player_gameweek_stats', 'data_refresh_status',
            'prediction_runs', 'player_predictions', 'ledger_runs', 'ledger_predictions',
            'match_forecasts', 'nexus_outlook', 'fixture_odds', 'player_snapshots', 'nexus_minutes', 'news_items', 'news_signals',
            'player_transfer_flow', 'club_rotation', 'player_profiles', 'club_finishing', 'analysis_checks', 'experiment_log', 'club_matches', 'price_outlook'])
        LOOP
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('DROP POLICY IF EXISTS public_read ON %I', t);
            EXECUTE format('CREATE POLICY public_read ON %I FOR SELECT TO anon USING (true)', t);
        END LOOP;
        GRANT SELECT ON data_refresh_status TO anon;
        GRANT SELECT ON prediction_runs, player_predictions, ledger_runs, ledger_predictions,
            match_forecasts, nexus_outlook, fixture_odds, player_snapshots, nexus_minutes, news_items, news_signals,
            player_transfer_flow, club_rotation, player_profiles, club_finishing, analysis_checks, experiment_log, club_matches, price_outlook TO anon;
    END IF;
END $$;

-- Read-only aggregate views for the web frontend. Views execute with the
-- owner's privileges (security_invoker defaults to off), so they read the
-- underlying tables regardless of RLS; the frontend just needs SELECT on the
-- view itself. Season-scoped season totals per player, one row per
-- (season, player_code), including last-5-GW form and current ownership.
CREATE OR REPLACE VIEW v_player_season AS
SELECT
    p.season,
    p.code                          AS player_code,
    p.id                            AS player_id,
    p.web_name,
    p.element_type,
    p.now_cost,
    p.status,
    p.news,
    p.chance_of_playing_next_round,
    t.id                            AS team_id,
    t.short_name                    AS team_short_name,
    t.code                          AS team_code,
    COALESCE(agg.games_played, 0)   AS games_played,
    COALESCE(agg.total_points, 0)   AS total_points,
    COALESCE(agg.goals_scored, 0)   AS goals_scored,
    COALESCE(agg.assists, 0)        AS assists,
    COALESCE(agg.clean_sheets, 0)   AS clean_sheets,
    COALESCE(agg.minutes, 0)        AS minutes,
    COALESCE(agg.bonus, 0)          AS bonus,
    COALESCE(agg.bps, 0)            AS bps,
    COALESCE(agg.ict_index, 0)      AS ict_index,
    CASE WHEN COALESCE(agg.games_played, 0) > 0
         THEN ROUND(agg.total_points::numeric / agg.games_played, 2)
         ELSE 0 END                 AS points_per_game,
    CASE WHEN p.now_cost > 0
         THEN ROUND(COALESCE(agg.total_points, 0)::numeric / (p.now_cost / 10.0), 2)
         ELSE 0 END                 AS points_per_million,
    own.selected                    AS ownership,
    COALESCE(f5.form_5, 0)          AS form_5,
    COALESCE(f5.form_series, ARRAY[]::int[]) AS form_series
FROM players p
JOIN teams t ON t.season = p.season AND t.id = p.team_id
LEFT JOIN LATERAL (
    SELECT
        COUNT(*) FILTER (WHERE s.minutes > 0) AS games_played,
        SUM(s.total_points)                   AS total_points,
        SUM(s.goals_scored)                   AS goals_scored,
        SUM(s.assists)                        AS assists,
        SUM(s.clean_sheets)                   AS clean_sheets,
        SUM(s.minutes)                        AS minutes,
        SUM(s.bonus)                          AS bonus,
        SUM(s.bps)                            AS bps,
        ROUND(AVG(s.ict_index), 1)            AS ict_index
    FROM player_gameweek_stats s
    WHERE s.season = p.season AND s.player_code = p.code
) agg ON TRUE
LEFT JOIN LATERAL (
    SELECT
        SUM(x.total_points)                              AS form_5,
        array_agg(x.total_points ORDER BY x.gameweek)    AS form_series
    FROM (
        SELECT s.total_points, s.gameweek
        FROM player_gameweek_stats s
        WHERE s.season = p.season AND s.player_code = p.code
        ORDER BY s.gameweek DESC
        LIMIT 5
    ) x
) f5 ON TRUE
LEFT JOIN LATERAL (
    SELECT s.selected
    FROM player_gameweek_stats s
    WHERE s.season = p.season AND s.player_code = p.code
    ORDER BY s.gameweek DESC
    LIMIT 1
) own ON TRUE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'GRANT SELECT ON v_player_season TO anon';
    END IF;
END $$;

-- FPL Nexus gameweek briefs: one row per run of `python -m fpl_nexus.agents brief --save`.
-- Every check around the champion's recommendation, stored as JSON; earlier
-- briefs for a gameweek are kept as the decision history.
CREATE TABLE IF NOT EXISTS gameweek_briefs (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL,
    champion_model TEXT,
    headline TEXT NOT NULL,
    brief JSONB NOT NULL,
    PRIMARY KEY (season, gameweek, generated_at)
);
ALTER TABLE gameweek_briefs ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMPTZ;
ALTER TABLE gameweek_briefs ALTER COLUMN recorded_at SET DEFAULT clock_timestamp();
CREATE TABLE IF NOT EXISTS brief_decision_details (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    detail JSONB NOT NULL,
    PRIMARY KEY (season, gameweek, generated_at),
    FOREIGN KEY (season, gameweek, generated_at) REFERENCES gameweek_briefs (season, gameweek, generated_at)
);
ALTER TABLE brief_decision_details ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS news_collection_runs (
    season TEXT NOT NULL,
    completed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    sources JSONB NOT NULL,
    PRIMARY KEY (season, completed_at)
);
ALTER TABLE news_collection_runs ENABLE ROW LEVEL SECURITY;

ALTER TABLE gameweek_briefs ENABLE ROW LEVEL SECURITY;   -- owner-only: see the end of this file

-- Why each forecast is what it is (python -m fpl_nexus.evaluate.explain publish):
-- the champion's SHAP contributions and Nexus's scoring parts per player for
-- the open gameweek, and the champion's global importance.
CREATE TABLE IF NOT EXISTS player_explanations (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    source TEXT NOT NULL,
    model TEXT,
    base NUMERIC,
    prediction NUMERIC NOT NULL,
    parts JSONB NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek, player_code, source)
);

CREATE TABLE IF NOT EXISTS model_importance (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    source TEXT NOT NULL,
    model TEXT,
    trained_through INT,
    importance JSONB NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek, source)
);

DO $$
DECLARE
    t TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        FOREACH t IN ARRAY ARRAY['player_explanations', 'model_importance'] LOOP
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('DROP POLICY IF EXISTS public_read ON %I', t);
            EXECUTE format('CREATE POLICY public_read ON %I FOR SELECT TO anon USING (true)', t);
            EXECUTE format('GRANT SELECT ON %I TO anon', t);
        END LOOP;
    END IF;
END $$;

-- Monitoring (python -m fpl_nexus.evaluate.monitor run, daily in CI):
-- stored ledger scores per finished gameweek and source, the decision ledger
-- (each gameweek's saved brief against what happened) and health-check runs.
CREATE TABLE IF NOT EXISTS ledger_scores (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    source TEXT NOT NULL,
    complete BOOLEAN NOT NULL,
    metrics JSONB NOT NULL,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek, source)
);

CREATE TABLE IF NOT EXISTS decision_scores (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    brief_generated_at TIMESTAMPTZ NOT NULL,
    recommended_points INT NOT NULL,
    hindsight_points INT NOT NULL,
    regret INT NOT NULL,
    actual_points INT,
    details JSONB NOT NULL,
    scored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (season, gameweek)
);

-- Decision accounting (audit V5). `recommended_points` and `actual_points` are
-- gross; hit costs and nets are separate. A gameweek with no valid pre-deadline
-- brief is stored with status 'unavailable' and no scores (hence the relaxed
-- NOT NULLs; additive and non-destructive).
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'scored';
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS recommended_hit_cost INT;
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS recommended_net_points INT;
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS actual_hit_cost INT;
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS actual_net_points INT;
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS captain_regret INT;
ALTER TABLE decision_scores ADD COLUMN IF NOT EXISTS transfer_regret INT;
ALTER TABLE decision_scores ALTER COLUMN brief_generated_at DROP NOT NULL;
ALTER TABLE decision_scores ALTER COLUMN recommended_points DROP NOT NULL;
ALTER TABLE decision_scores ALTER COLUMN hindsight_points DROP NOT NULL;
ALTER TABLE decision_scores ALTER COLUMN regret DROP NOT NULL;

CREATE TABLE IF NOT EXISTS monitor_runs (
    season TEXT NOT NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    status TEXT NOT NULL,
    checks JSONB NOT NULL,
    PRIMARY KEY (season, checked_at)
);

DO $$
DECLARE
    t TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        FOREACH t IN ARRAY ARRAY['ledger_scores', 'monitor_runs'] LOOP
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('DROP POLICY IF EXISTS public_read ON %I', t);
            EXECUTE format('CREATE POLICY public_read ON %I FOR SELECT TO anon USING (true)', t);
            EXECUTE format('GRANT SELECT ON %I TO anon', t);
        END LOOP;
    END IF;
END $$;

-- Append-only forecast evidence (deep validation audit V1 and V2,
-- docs/nexus-gap-analysis.md section 15). Rows are only ever added: a trigger
-- refuses updates and deletes, so later evaluations can always find what was
-- known before each deadline.
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

-- Every published start-chance forecast (V1). `nexus_minutes` keeps only the
-- latest one for the website; this table keeps them all. `fixture_count` is the
-- player's club fixtures in the target gameweek (0 blank, 2 double).
CREATE TABLE IF NOT EXISTS minutes_forecasts (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    player_code INT NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deadline_time TIMESTAMPTZ NOT NULL,
    model TEXT NOT NULL,
    artifact TEXT NOT NULL,
    data_snapshot TIMESTAMPTZ,
    fixture_ids INT[] NOT NULL DEFAULT '{}',
    fixture_count INT NOT NULL,
    p_start NUMERIC NOT NULL,
    p_sub NUMERIC NOT NULL,
    p_none NUMERIC NOT NULL,
    p60 NUMERIC NOT NULL,
    p60_start NUMERIC NOT NULL,
    minutes_start NUMERIC NOT NULL,
    minutes_sub NUMERIC NOT NULL,
    expected_minutes NUMERIC NOT NULL,
    PRIMARY KEY (season, gameweek, player_code, generated_at)
);
CREATE INDEX IF NOT EXISTS minutes_forecasts_week ON minutes_forecasts (season, gameweek, generated_at);

-- Every distinct odds observation (V2). `fixture_odds` keeps the latest for the
-- match model and the website. `retrieved_at` is measured; `estimated_at` is the
-- publisher's documented collection schedule; `time_basis` says which one
-- establishes that the odds existed before the deadline: 'observed' when this
-- program downloaded them before the deadline, 'publisher' when the source
-- states its own time, 'inferred' when only the schedule estimate does.
CREATE TABLE IF NOT EXISTS odds_snapshots (
    season TEXT NOT NULL,
    fixture_id INT NOT NULL,
    source TEXT NOT NULL,
    retrieved_at TIMESTAMPTZ NOT NULL,
    market TEXT NOT NULL,
    published_at TIMESTAMPTZ,
    estimated_at TIMESTAMPTZ,
    time_basis TEXT NOT NULL CHECK (time_basis IN ('observed', 'publisher', 'inferred')),
    deadline_time TIMESTAMPTZ,
    file_url TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    match_date DATE NOT NULL,
    odds_home NUMERIC NOT NULL,
    odds_draw NUMERIC NOT NULL,
    odds_away NUMERIC NOT NULL,
    odds_over NUMERIC NOT NULL,
    odds_under NUMERIC NOT NULL,
    p_home NUMERIC NOT NULL,
    p_draw NUMERIC NOT NULL,
    p_away NUMERIC NOT NULL,
    p_over_2_5 NUMERIC NOT NULL,
    home_goals NUMERIC NOT NULL,
    away_goals NUMERIC NOT NULL,
    PRIMARY KEY (season, fixture_id, source, retrieved_at)
);
-- Older snapshots have no captured fixture schedule and cannot establish strict eligibility.
ALTER TABLE odds_snapshots ADD COLUMN IF NOT EXISTS snapshot_id BIGINT GENERATED ALWAYS AS IDENTITY;
ALTER TABLE odds_snapshots ADD COLUMN IF NOT EXISTS fixture_gameweek INT;
ALTER TABLE odds_snapshots ADD COLUMN IF NOT EXISTS kickoff_time TIMESTAMPTZ;
ALTER TABLE odds_snapshots ADD COLUMN IF NOT EXISTS source_kickoff_time TIMESTAMPTZ;
ALTER TABLE odds_snapshots ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMPTZ;
ALTER TABLE odds_snapshots ALTER COLUMN recorded_at SET DEFAULT clock_timestamp();
CREATE UNIQUE INDEX IF NOT EXISTS odds_snapshots_id ON odds_snapshots (snapshot_id);
ALTER TABLE match_forecasts ADD COLUMN IF NOT EXISTS odds_snapshot_id BIGINT REFERENCES odds_snapshots (snapshot_id);

-- Complete forecast runs. Content-addressed, compressed inputs and outputs
-- can be reused by later runs even when the versions or timestamps differ.
CREATE TABLE IF NOT EXISTS forecast_payloads (
    digest TEXT PRIMARY KEY,
    content BYTEA NOT NULL
);
CREATE TABLE IF NOT EXISTS forecast_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    season TEXT NOT NULL,
    source TEXT NOT NULL,
    origin TEXT NOT NULL,
    pipeline_run_id TEXT,
    deadline_gw INT NOT NULL,
    target_gameweeks INT[] NOT NULL,
    deadline_time TIMESTAMPTZ NOT NULL,
    information_cutoff TIMESTAMPTZ NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    model_version TEXT,
    artifact_version TEXT,
    code_commit TEXT,
    configuration JSONB NOT NULL,
    input_digest TEXT NOT NULL REFERENCES forecast_payloads (digest),
    output_digest TEXT NOT NULL REFERENCES forecast_payloads (digest),
    odds_snapshot_ids BIGINT[] NOT NULL,
    CHECK (information_cutoff <= generated_at AND generated_at < deadline_time AND recorded_at < deadline_time)
);
CREATE INDEX IF NOT EXISTS forecast_runs_lookup ON forecast_runs (season, deadline_gw, source, recorded_at DESC);
ALTER TABLE forecast_payloads ENABLE ROW LEVEL SECURITY;
ALTER TABLE forecast_runs ENABLE ROW LEVEL SECURITY;

-- Provenance for complete transfer-flow readings collected after this migration.
CREATE TABLE IF NOT EXISTS transfer_flow_batches (
    season TEXT NOT NULL,
    taken_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    gameweek INT NOT NULL,
    deadline_time TIMESTAMPTZ NOT NULL,
    player_count INT NOT NULL CHECK (player_count > 0),
    PRIMARY KEY (season, taken_at)
);
CREATE INDEX IF NOT EXISTS transfer_flow_batches_week ON transfer_flow_batches (season, gameweek, taken_at DESC);
ALTER TABLE transfer_flow_batches ENABLE ROW LEVEL SECURITY;
CREATE INDEX IF NOT EXISTS player_transfer_flow_batch ON player_transfer_flow (season, taken_at);

CREATE TABLE IF NOT EXISTS price_outcomes (
    forecast_id UUID PRIMARY KEY REFERENCES forecast_runs (id),
    start_taken_at TIMESTAMPTZ NOT NULL,
    end_taken_at TIMESTAMPTZ NOT NULL,
    actual_digest TEXT NOT NULL REFERENCES forecast_payloads (digest),
    scored_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE price_outcomes ENABLE ROW LEVEL SECURITY;

-- Every change to a ledger forecast before its deadline (audit R10). `ledger_runs`
-- and `ledger_predictions` keep the last forecast per deadline, which is what is
-- scored; this keeps the history for lead-time checks. Only the open deadline's
-- own gameweek, and only players whose forecast changed, so a run that changes
-- nothing adds nothing.
CREATE TABLE IF NOT EXISTS ledger_history (
    season TEXT NOT NULL,
    deadline_gw INT NOT NULL,
    source TEXT NOT NULL,
    player_code INT NOT NULL,
    generated_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    model_version TEXT,
    predicted_points NUMERIC NOT NULL,
    p60 NUMERIC,
    availability NUMERIC,
    PRIMARY KEY (season, deadline_gw, source, player_code, generated_at)
);

-- Each Premier League club's head coach as football-data.org names him, one
-- row per club per run (audit R12, ingest/coaches.py). The free tier gives no
-- appointment dates, so a change is only known to lie between the last
-- observation of one coach and the first of the next. Collection began on
-- 6 December 2026; earlier changes are not recorded.
CREATE TABLE IF NOT EXISTS club_coaches (
    season TEXT NOT NULL,
    club_code INT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    coach_id INT,
    coach_name TEXT,
    source TEXT NOT NULL DEFAULT 'football-data.org',
    PRIMARY KEY (season, club_code, observed_at)
);

-- The top-10k field's picks after each deadline (audit R6, advisor/field.py
-- `record`): totals per player from a random sample of managers, never manager
-- ids. Kept as training data for an effective-ownership model. A sample is
-- taken once per deadline; `standings_after` is the last completed gameweek
-- when the standings were read, so the cohort's timing is known.
CREATE TABLE IF NOT EXISTS field_samples (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    sampled_at TIMESTAMPTZ NOT NULL,
    rank_limit INT NOT NULL,
    sample_size INT NOT NULL,
    managers INT NOT NULL,
    standings_after INT,
    chips JSONB NOT NULL DEFAULT '{}',
    PRIMARY KEY (season, gameweek, sampled_at)
);
CREATE TABLE IF NOT EXISTS field_eo (
    season TEXT NOT NULL,
    gameweek INT NOT NULL,
    sampled_at TIMESTAMPTZ NOT NULL,
    player_id INT NOT NULL,
    player_code INT,
    eo NUMERIC NOT NULL,
    owned NUMERIC NOT NULL,
    captained NUMERIC NOT NULL,
    PRIMARY KEY (season, gameweek, sampled_at, player_id)
);

DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['minutes_forecasts', 'odds_snapshots', 'ledger_history', 'club_coaches', 'field_samples', 'field_eo',
                             'forecast_payloads', 'forecast_runs', 'transfer_flow_batches', 'price_outcomes',
                             'news_collection_runs', 'brief_decision_details'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS append_only ON %I', t);
        EXECUTE format('CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION forbid_change()', t);
        EXECUTE format('DROP TRIGGER IF EXISTS append_only_truncate ON %I', t);
        EXECUTE format('CREATE TRIGGER append_only_truncate BEFORE TRUNCATE ON %I '
                       'FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t);
    END LOOP;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        FOREACH t IN ARRAY ARRAY['minutes_forecasts', 'odds_snapshots', 'ledger_history', 'club_coaches', 'field_samples', 'field_eo'] LOOP
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('DROP POLICY IF EXISTS public_read ON %I', t);
            EXECUTE format('CREATE POLICY public_read ON %I FOR SELECT TO anon USING (true)', t);
            EXECUTE format('GRANT SELECT ON %I TO anon', t);
        END LOOP;
    END IF;
END $$;

-- Pipeline manifest (audit V6): every run of `python -m fpl_nexus.pipeline`,
-- its stages, and a freshness and coverage snapshot. Not readable with the
-- public key (row-level security on, no policy): error tails can mention squads.
CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id TEXT PRIMARY KEY,
    pipeline TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'degraded', 'failed')),
    commit_sha TEXT,
    schema_version TEXT,
    season TEXT,
    gameweek INT,
    deadline TIMESTAMPTZ,
    trigger TEXT,
    detail JSONB
);
CREATE INDEX IF NOT EXISTS pipeline_runs_started ON pipeline_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS pipeline_stages (
    run_id TEXT NOT NULL REFERENCES pipeline_runs (run_id),
    stage TEXT NOT NULL,
    mandatory BOOLEAN NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'timeout', 'skipped')),
    attempts INT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NOT NULL,
    error TEXT,
    PRIMARY KEY (run_id, stage)
);

ALTER TABLE pipeline_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE pipeline_stages ENABLE ROW LEVEL SECURITY;
CREATE TABLE IF NOT EXISTS pipeline_brief_drafts (
    run_id TEXT PRIMARY KEY REFERENCES pipeline_runs (run_id),
    brief JSONB NOT NULL
);
ALTER TABLE pipeline_brief_drafts ENABLE ROW LEVEL SECURITY;

-- Owner-only personal data (audit V7, approved 9 December 2026). The squad,
-- recommendations, decision scores and mini-league tables are readable only by
-- a signed-in Supabase Auth user listed in private_owners; the anon key reads
-- nothing from them. The pipeline connects as the table owner and is
-- unaffected. The owner's user id is inserted directly in the database, never
-- in this file. Without Supabase Auth (a local Postgres) no read policy is
-- created at all, so these tables stay closed to every API role.
CREATE TABLE IF NOT EXISTS private_owners (
    user_id UUID PRIMARY KEY,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE private_owners ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
    t TEXT;
    personal TEXT[] := ARRAY['managers', 'manager_gameweek_history', 'manager_picks', 'advisor_suggestions',
                             'manager_leagues', 'league_standings', 'league_rival_eo', 'gameweek_briefs',
                             'decision_scores'];
    has_auth BOOLEAN := EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
                        AND to_regprocedure('auth.uid()') IS NOT NULL;
BEGIN
    IF has_auth THEN
        DROP POLICY IF EXISTS owner_self ON private_owners;
        CREATE POLICY owner_self ON private_owners FOR SELECT TO authenticated USING (user_id = auth.uid());
        GRANT SELECT ON private_owners TO authenticated;
    END IF;
    FOREACH t IN ARRAY personal LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS public_read ON %I', t);
        IF has_auth THEN
            EXECUTE format('DROP POLICY IF EXISTS owner_read ON %I', t);
            EXECUTE format('CREATE POLICY owner_read ON %I FOR SELECT TO authenticated '
                           'USING (EXISTS (SELECT 1 FROM private_owners o WHERE o.user_id = auth.uid()))', t);
            EXECUTE format('GRANT SELECT ON %I TO authenticated', t);
        END IF;
    END LOOP;
END $$;

-- Public football data is readable by signed-in sessions too (10 December 2026).
-- A Supabase session runs as `authenticated`, not `anon`, so the anon-only
-- public_read policies above returned nothing to the signed-in owner. This
-- extends every public_read policy (personal tables no longer have one) and the
-- public view to that role. Runs last; skipped where the role does not exist.
DO $$
DECLARE
    t TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        FOR t IN SELECT tablename FROM pg_policies
                 WHERE schemaname = 'public' AND policyname = 'public_read' AND NOT ('authenticated' = ANY (roles))
        LOOP
            EXECUTE format('ALTER POLICY public_read ON %I TO anon, authenticated', t);
            EXECUTE format('GRANT SELECT ON %I TO authenticated', t);
        END LOOP;
        IF to_regclass('public.v_player_season') IS NOT NULL THEN
            EXECUTE 'GRANT SELECT ON v_player_season TO authenticated';
        END IF;
    END IF;
END $$;
