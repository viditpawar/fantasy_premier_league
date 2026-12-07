# FPL Nexus data sources

Every source is free. Each entry says what it gives, whether it is deadline-safe, how it is used, and its limits. A source is used in a backtest only if its values were known before the deadline being replayed.

## In use

### FPL API (official, public)

- **Endpoints:** `bootstrap-static` (players, clubs, gameweeks, prices, ownership, status, news, chance of playing, penalty and set-piece order), `fixtures`, `element-summary`, `event/{gw}/live`, `entry/{id}`, `leagues-classic`.
- **Deadline safety:** values are current only. Per-gameweek history (points, minutes, starts, xG, xA, xGC, defensive contribution) is final once the gameweek ends. Status, news and set-piece order are overwritten, so they are kept in `player_snapshots` from 6 December 2026: a row whenever any of them changes.
- **Used for:** everything. Ingested by `fpl_nexus.ingest.live` (scheduled, plus by hand before advice).
- **Manager picks (`entry/{id}/event/{gw}/picks`):** read after a deadline only, so they are what was locked. The top-10k field sample (500 managers) is kept as per-player totals in `field_samples` and `field_eo` (append-only, from GW14 of 2026-27; no manager ids), mini-league rivals as totals in `league_rival_eo`, and the local mini-league test's raw picks only under the git-ignored `data/private/`.
- **Limits:** unofficial use of a public API; no published rate limit. The client sends a generic user agent and spaces requests. The manager picks endpoint returns 503 for about 30 minutes after a deadline.

### Historical archive (vaastav/Fantasy-Premier-League on GitHub)

- **Gives:** per-gameweek player history from 2016-17.
- **Deadline safety:** the stats are final results. The archive's `xP` column was recorded **after** each gameweek, so it includes the result. It correlates 0.60-0.66 with that week's points and 0.23-0.25 with the next week's. It is never used as a forecast.
- **Used by:** `fpl_nexus.ingest.historical`. The 2022-23 GW1-15 expected stats were stored as 0 instead of unknown; the import now marks them unknown.

### football-data.co.uk (free files)

- **Gives:** a CSV per season (`mmz4281/{yyyy}/E0.csv`) with results, match stats and odds from several bookmakers, plus `fixtures.csv` for the coming week. Used columns: average pre-closing 1X2 odds (`AvgH`, `AvgD`, `AvgA`) and over/under 2.5 goals odds (`Avg>2.5`, `Avg<2.5`).
- **Deadline safety:** the publisher collects pre-closing odds on Friday afternoon for weekend matches and on Tuesday afternoon for midweek ones. Each match's odds are treated as collected at 16:00 UTC that day, and used only if that time is no later than its gameweek deadline. In 2022-23 to 2026-27, 90 of 1,657 matches fail the check and fall back to the model. **Closing odds (`...C...` columns) are never read.**
- **Timing is estimated, not measured (audit V2, 6 Dec 2026).** FPL deadlines fall only hours after the Friday 16:00 UTC estimate. If the files were collected a day later than estimated, 10 of 380 matches in 2025-26 and none in 2026-27 would be usable, and the model's 2025-26 gain from odds (goals log loss 1.4491 → 1.4350) disappears. Historical results with odds are therefore **reconstructions** that rest on the publisher's schedule. This season the odds did not help (1.4730 without, 1.4766 with).
- **Snapshots:** every distinct download is kept in `odds_snapshots` (append-only) with the original odds, the measured download time, the file's SHA-256 and a time basis: `observed` when downloaded before the deadline, `inferred` otherwise. All 1,660 rows held on 6 Dec 2026 are `inferred`. Strict prospective evaluation uses only `observed` rows (`ingest.odds.strict_odds`); the match model's live forecasts read the latest odds, which were downloaded before the deadline they serve. To catch a weekend's odds before its deadline, the odds ingest must run after the Friday collection.
- **Used by:** `fpl_nexus.ingest.odds` → `fixture_odds` → `match-poisson-odds-v1` (weight 0.75).
- **Limits:**
  - no player-level odds (anytime scorer, assists, cards), so none are used and none are invented;
  - the files are updated about twice a week.

### openfootball (public domain)

- **Gives:** fixtures and results for major leagues by season (`football.json`), and the Champions League up to 2025-26 (`champions-league`).
- **Status:** checked, not integrated. There is no 2026-27 Champions League file, and no domestic cups.

### RSS headlines (major outlets)

- **Gives:** headline, short summary, link and publication time.
- **Use:** stored as excerpts with source, URL and times. Full articles are never copied. See the news pipeline.
- **Feeds and prior reliability** (`news/sources.py`): BBC Sport Premier League 0.85, Sky Sports 0.80, ESPN 0.75, Fantasy Football Scout 0.70, football.london 0.60. FPL's own status is 1.0.
- **Left out:** the Guardian, whose feed returns 403 to automated clients. The block is respected, not worked around.
- **Limits:** one request per feed per run, every three hours locally and once a day in CI.

### ChatGPT through the Codex CLI (existing subscription)

- **Gives:** live web research for team news with cited URLs (`advisor/news.py`).
- **Model:** `FPL_CODEX_MODEL`, default `gpt-6.2-astra` (Codex lists it as its most capable model).
- **Limits:** optional. Nothing depends on it, and it counts against the user's own plan.

### Local models (Ollama, free, on this laptop)

- `qwen2.5:3b` for structured news extraction, and `nomic-embed-text` for embeddings.
- They run on the RTX 3050 (4 GB). They are not available in GitHub Actions, so news jobs run locally.

## football-data.org (free key, in use from 6 December 2026)

- **What:**
  - Champions League matches involving Premier League clubs, 2023-24 onward (`python -m fpl_nexus.ingest.calendar`, table `club_matches`);
  - each club's current head coach, from 6 December 2026 (`python -m fpl_nexus.ingest.coaches`, table `club_coaches`, append-only, one row per club per run; a stage of both pipelines, skipped without the key).
- **Free tier, as listed for this key on 6 December 2026:** the Premier League, Championship, Bundesliga, Serie A, La Liga, Ligue 1, Eredivisie, Primeira Liga, Brazil's Série A, the Champions League, the World Cup and the European Championship, at 10 requests a minute. The client follows the API's throttling headers.
- **Key:** a free registration; the key goes in `.env` as `FOOTBALL_DATA_API_KEY` and is never committed. Without it the command skips itself.
- **Matching:** clubs are matched to FPL's club codes through each season's Premier League matches (kickoff and pairing), not by hand; every season matched all 20 clubs.
- **Gaps:**
  - seasons before 2023-24, the Europa League, the Conference League and the domestic cups are not in the free tier, and there are no player minutes. Clubs in the other European competitions therefore look like clubs without Europe;
  - free-tier match details have no line-ups, formations, goals, substitutions or bookings (checked 6 December 2026);
  - a coach comes with an empty contract (no start or end date), so the source gives no appointment dates and no history. A change is known only to lie between two runs.
- **Use:**
  - congestion features for the minutes model were tested under a fixed rule (D4, `docs/nexus-roadmap.md`) and rejected on 6 December 2026; the calendar is still collected for a later test, and nothing uses it;
  - coaches name each club on `/nexus/minutes`, and split its rotation profile when a new coach is recorded (descriptive; no model reads it).
- **Runs:** the key is not in GitHub Actions, so both commands run only on this laptop (the deadline pipeline records coaches each time it runs). Adding the key as an Actions secret would make the record daily; that is the owner's choice.

## Investigated for audit R12 (6 December 2026)

The brief asked for free, legally accessible sources of other football information. Each was checked; what could not be had for free is kept as a known limitation, and nothing is filled in by guesswork.

| Information | Free, permitted source | Outcome |
| --- | --- | --- |
| Europa League, Conference League | None found: not in football-data.org's free tier; openfootball has no 2026-27 folder, and its 2025-26 one holds only these competitions' qualifying rounds | Limitation: those clubs look like clubs without Europe |
| FA Cup, EFL Cup | None found: not in football-data.org's free tier; openfootball has no domestic cups | Limitation: a cup match between league rounds is invisible |
| International fixtures | football-data.org: World Cup and European Championship tournaments only, no qualifiers or friendlies | Not integrated: no international window this season is covered |
| Player appearances outside the league | None free and licensed | Limitation: non-league minutes are unknown |
| Actual formations and tactical positions | Not in the FPL API; not in football-data.org's free match details | Not available |
| Manager changes | football-data.org's current coach per club (no dates) | In use from 6 December 2026: `club_coaches`; rotation profiles split at a recorded change |
| Player transfers between clubs | FPL: every match row belongs to a fixture, so a January move shows in the history; `bootstrap-static` gives the current club | Already covered |
| Penalty and set-piece duties | FPL's set-piece order | Already collected: `player_snapshots` from 6 December 2026 (the archive keeps only an end-of-season value, which would leak) |

## Not used, and why

| Source | Reason |
| --- | --- |
| FBref, WhoScored, Sofascore, FotMob, Transfermarkt | The terms forbid automated scraping, or there is no stable public API |
| Understat | No official API; scraping it is fragile and unlicensed |
| StatsBomb open data | Does not cover recent Premier League seasons |
| Player prop odds | No free historical source |
| Paid feeds (Opta, Sportmonks paid tiers, API-Football paid) | Paid |
| Community sentiment (Reddit, X) | Low reliability, and access limits |

## Not reconstructible

- **Team news, penalty order and price-change pressure before 6 December 2026.** Snapshots start then, so news-based models can be validated only on later gameweeks.
- **Coach changes before 6 December 2026**, and the exact date of any later one: the free source gives the current coach only.
- **Confirmed line-ups:** they arrive about an hour before kickoff, after the FPL deadline.
