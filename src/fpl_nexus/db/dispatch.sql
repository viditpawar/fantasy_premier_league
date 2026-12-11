-- Start the hosted evidence collectors from Supabase (pg_cron + pg_net), on time.
--
-- GitHub runs this repository's scheduled workflows hours late or not at all,
-- but starts a workflow_dispatch within seconds. pg_cron calls fpl_ops.tick()
-- every few minutes; it asks GitHub to run one job of the "Deadline evidence"
-- workflow when that job is due. The GitHub token and the repository path are
-- read from Supabase Vault (secrets github_dispatch_token and
-- github_dispatch_repo) at call time, so neither is stored here or in a table.
--
-- Everything lives in schema fpl_ops, which the data API does not expose, and
-- only the database owner may execute it. Applied by
-- `python -m fpl_nexus.db.dispatch install` (which first enables pg_cron and
-- pg_net); `... dispatch remove` unschedules it. Requests and their answers are
-- kept by pg_net for six hours (net._http_response); fpl_ops.dispatches keeps
-- one row per request for the evidence record.

CREATE SCHEMA IF NOT EXISTS fpl_ops;
REVOKE ALL ON SCHEMA fpl_ops FROM PUBLIC;

CREATE TABLE IF NOT EXISTS fpl_ops.dispatches (
    id BIGSERIAL PRIMARY KEY,
    job TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id BIGINT,
    note TEXT
);

-- Is a deadline price observation due? Same window as ingest/deadline_gate.py:
-- from 2 h 20 min before a gameweek deadline until the deadline.
CREATE OR REPLACE FUNCTION fpl_ops.price_window_open(at TIMESTAMPTZ)
RETURNS BOOLEAN LANGUAGE sql STABLE SET search_path = '' AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.gameweeks g
        WHERE g.deadline_time > at AND g.deadline_time - interval '2 hours 20 minutes' <= at
    )
$$;

-- Which jobs are due in the five-minute slot starting at `at` (UTC). Mirrors the
-- workflow's own cron lines, which stay as a fallback: each collector is
-- idempotent, so a GitHub run that does start as well records nothing twice.
CREATE OR REPLACE FUNCTION fpl_ops.due_jobs(at TIMESTAMPTZ)
RETURNS TEXT[] LANGUAGE plpgsql STABLE SET search_path = '' AS $$
DECLARE
    t TIMESTAMPTZ := date_trunc('minute', at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
    h INT := extract(hour FROM t AT TIME ZONE 'UTC');
    m INT := extract(minute FROM t AT TIME ZONE 'UTC')::int / 5 * 5;  -- a start a minute or two late keeps its slot
    jobs TEXT[] := '{}';
BEGIN
    IF m IN (15, 45) AND fpl_ops.price_window_open(t) THEN jobs := jobs || 'prices'::text; END IF;
    IF m = 35 THEN jobs := jobs || 'hourly'::text; END IF;
    IF m = 20 AND h IN (1, 9, 17) THEN jobs := jobs || 'news'::text; END IF;
    IF m = 25 AND h IN (5, 20) THEN jobs := jobs || 'overnight'::text; END IF;
    RETURN jobs;
END $$;

CREATE OR REPLACE FUNCTION fpl_ops.dispatch(job TEXT)
RETURNS BIGINT LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    token TEXT;
    repo TEXT;
    request BIGINT;
BEGIN
    IF job NOT IN ('all', 'prices', 'overnight', 'news', 'hourly') THEN
        RAISE EXCEPTION 'unknown evidence job %', job;
    END IF;
    SELECT decrypted_secret INTO token FROM vault.decrypted_secrets WHERE name = 'github_dispatch_token';
    SELECT decrypted_secret INTO repo FROM vault.decrypted_secrets WHERE name = 'github_dispatch_repo';
    IF token IS NULL OR repo IS NULL THEN
        INSERT INTO fpl_ops.dispatches (job, note) VALUES (job, 'not configured: Vault secret missing');
        RETURN NULL;
    END IF;
    SELECT net.http_post(
        url := 'https://api.github.com/repos/' || repo || '/actions/workflows/evidence.yml/dispatches',
        body := jsonb_build_object('ref', 'main', 'inputs', jsonb_build_object('job', job)),
        headers := jsonb_build_object(
            'Authorization', 'Bearer ' || token,
            'Accept', 'application/vnd.github+json',
            'Content-Type', 'application/json',
            'User-Agent', 'fpl-nexus-dispatch',
            'X-GitHub-Api-Version', '2022-11-28'),
        timeout_milliseconds := 10000
    ) INTO request;
    INSERT INTO fpl_ops.dispatches (job, request_id) VALUES (job, request);
    RETURN request;
END $$;

CREATE OR REPLACE FUNCTION fpl_ops.tick(at TIMESTAMPTZ DEFAULT now())
RETURNS TEXT[] LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    jobs TEXT[] := fpl_ops.due_jobs(at);
    job TEXT;
BEGIN
    FOREACH job IN ARRAY jobs LOOP
        PERFORM fpl_ops.dispatch(job);
    END LOOP;
    RETURN jobs;
END $$;

-- What GitHub answered (204 = accepted), joined while pg_net still holds it.
CREATE OR REPLACE VIEW fpl_ops.recent_dispatches AS
    SELECT d.id, d.job, d.requested_at, d.request_id, d.note, r.status_code, r.error_msg
    FROM fpl_ops.dispatches d
    LEFT JOIN net._http_response r ON r.id = d.request_id
    ORDER BY d.id DESC;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA fpl_ops FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA fpl_ops FROM PUBLIC;
