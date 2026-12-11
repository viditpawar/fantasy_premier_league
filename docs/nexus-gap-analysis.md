# FPL Nexus: repository audit and gap analysis (6 December 2026)

This audit maps the full upgrade brief (December 2026) onto the repository as of commit `b2d084e`. The plan of record stays in [nexus-roadmap.md](nexus-roadmap.md): this file says what exists, what does not, what is broken, and in what order the rest should be built.

Every capability carries one status from this ladder. Nothing moves up the ladder because a file, class or page exists.

| Status | Meaning |
| --- | --- |
| Planned | Designed or listed; no working code |
| Implemented | Code exists and runs |
| Tested | Unit or integration tests cover it |
| Historically validated | Beat a baseline on held-out past data, with the rule fixed before the run |
| Prospectively validated | Beat a baseline on gameweeks recorded before their deadline (the ledger) |
| Promoted | Drives the live advice |

## 1. Already implemented

| Area | Capability | Status | Where |
| --- | --- | --- | --- |
| Data | FPL API ingest (players, fixtures, gameweeks, stats, prices, manager, leagues) | Tested, in production | `ingest/live.py`, `ingest.yml` |
| Data | Historical seasons 2016-17 onwards (vaastav archive), defensive stats, starts, xG/xA/xGC | Tested | `ingest/historical.py`, `ingest/stats.py` |
| Data | Bookmaker odds per fixture, deadline-checked (2022-23 onwards, plus coming fixtures) | Historically validated (match model) | `ingest/odds.py`, `fixture_odds` |
| Data | Timestamped player snapshots: status, news, chance of playing, penalty and set-piece order, price, ownership | Tested; collecting since 6 Dec 2026 | `ingest/snapshots.py`, `player_snapshots` |
| Data | Prediction ledger (every source's pre-deadline forecast, scored after the gameweek) | Tested; live from GW15 | `evaluate/ledger.py` |
| Data | Transfer flow: FPL's running transfer totals for every player at every ingest (for a nightly price-change model; the 150 biggest movers only until 6 Dec 2026, see V11) | Implemented; collecting since 6 Dec 2026 | `ingest/snapshots.py`, `player_transfer_flow` |
| Minutes | Club rotation profiles: XI changes, players used, early substitutions, substitutes per match | Tested; descriptive, on `/nexus/minutes` | `models/rotation.py`, `club_rotation` |
| Analysis | Similar players (k-means groups, five nearest neighbours) and unusual finishing (players and clubs, Poisson tails) | Similarity historically checked (beats price neighbours in 2023-26); reports only, on `/nexus/profiles` | `models/profiles.py`, `player_profiles`, `club_finishing` |
| Champion model | `learned-hgb-v3`: gradient boosting over 40 features, held-out gate, daily retraining | Historically validated, **promoted** | `advisor/learned.py`, `train.yml` |
| Match model | `match-poisson-odds-v1`: Poisson attack and defence, time decay, promoted clubs, odds blend 0.75 | Historically validated (2025-26 held out) | `models/match.py` |
| Player model | `nexus-components-v1`: minutes classes, goal and assist shares, clean sheets, saves, defensive contribution, bonus, cards; FPL scoring by season | Historically validated as forecasts; in shadow | `models/components.py`, `models/nexus.py`, `models/scoring.py` |
| Ensemble | `nexus-ensemble-v1`: boosted trees over learned features plus Nexus components | Backtested; fails the top-five test (4.439 against 4.486 after the A4 rerun; by 0.002 before it); in shadow | `models/ensemble.py` |
| Simulation | 10,000 correlated gameweeks, BPS bonus with FPL's tie rule, blank and haul chances, captaincy odds | Historically validated (80% interval coverage); in shadow | `simulate/` |
| Optimization (champion) | MILP squad plans over 4 weeks: transfers, Wildcard, captain, bench, club and budget rules | Tested, **promoted** | `advisor/optimizer.py` |
| Optimization (challenger) | 1-6 week plans, banked transfers, all four chips, hits, safe/balanced/aggressive modes, legality replay | Season-replayed (D1): +33 planning and +69 chip points over the one-week optimizer, within noise; in shadow | `optimize/`, `evaluate/plan_replay.py` |
| Evaluation | Deadline-by-deadline backtest with season replays and a pre-registered promotion rule | Tested | `evaluate/backtest.py` |
| LLM | Codex (ChatGPT) team-news scout: schema-checked, sourced, can only lower availability | Tested, used manually | `advisor/news.py` |
| Advice | Rules checks, evidence check, ban risk, dossier, elite benchmark, differential strategy | Tested, promoted | `advisor/` |
| Web | 24 pages including the Nexus decision, projections, match odds, minutes, profiles, news and accuracy pages | Tested (68 web tests) | `web/` |
| Decision pipeline | Gameweek brief: freshness, champion, challengers, market, news, minutes and verification; optional critique stored as opinion; optional sensitivity what-ifs (injury and rotation per starter) | Tested | `agents/brief.py`, `agents/sensitivity.py`, `gameweek_briefs` |
| News | RSS and FPL status collection, Ollama extraction with code checks, credibility, pgvector retrieval, `ask` with citations | Tested; in shadow, not a model input | `news/` |
| Monitoring | Ledger scoring, decision ledger with regret, freshness, data-quality, drift, disagreement and bias checks; CI annotations | Tested; runs daily in CI | `evaluate/monitor.py` |
| Ops | GitHub Actions ingest, train and checks; Docker; Supabase; Vercel; Grafana | In production | `.github/workflows/`, `Dockerfile` |

## 2. Partly implemented

| Capability | What exists | What is missing |
| --- | --- | --- |
| Starting XI prediction | Start, bench and no-appearance chances, 60+ given a start (calibrated, published in shadow); Nexus's points keep the 0/1-59/60+ classifier, which the start model did not beat | Team news as an input (needs stored history) |
| Team news in models | FPL availability flags; the Codex scout lowers availability by rule | Stored history of news; calibrated adjustments; ablation (A1 started the history) |
| Penalty and set-piece duties | FPL publishes the current order; snapshots began on 6 Dec 2026 | Deadline-safe history before 6 Dec; any model use (needs history to validate) |
| Explainability | SHAP for the champion and the shadow ensemble, Nexus parts per player; global importance; disagreement in the brief; similar players and unusual finishing (`models/profiles.py`) | Whether finishing gaps close is untested (too few flags at the half-season) |
| Decision ledger | `gameweek_briefs` holds each deadline's forecasts, plan and rejected options; `decision_scores` scores it after the gameweek (points with automatic substitutions, hindsight best XI, regret, the manager's actual points) | The user's actual transfers are read from FPL's public picks only when a team ID is configured; first scores after GW15 |
| Experiment tracking | JSON reports per run; the append-only `experiment_log` (backfilled from the record table; fixed-rule runs record themselves; shown on `/nexus/accuracy`) | MLflow itself (not needed at this scale) |
| Mini-league and rank | League standings, top-50 benchmark; top-10k effective ownership after each deadline and rank odds as reports; mini-league rival swings after each deadline, exact (`advisor/field.py`, `/leagues/[id]`) | A pre-deadline EO estimate that passes validation (last week's picks failed, D3); simulated rank odds against a mini-league |

## 3. Missing

- **Full football calendar:** Champions League, Europa League, Conference League, FA Cup and EFL Cup fixtures and minutes. See section 8 for the data blocker.
- **Formations and football roles:** these need lineup and position data that the free FPL API does not give (formation, tactical position). Club rotation habits are covered descriptively (`models/rotation.py`).
- **A usable effective-ownership estimate:** D3 built the field sample and rank odds, but estimating the coming EO from last week's picks failed its validation.
- **Price-change prediction:** the weekly model (`models/prices.py`) passed its fixed rule on 6 Dec 2026 and is published as information on `/nexus/prices`. The nightly version (whether a price moves tonight) needs the hourly transfer flow collected since 6 Dec 2026.
- **Adaptive (scenario-tree) planning.**

## 4. Bugs and weaknesses found

| Weakness | Evidence | Severity | Status |
| --- | --- | --- | --- |
| Elite players under-forecast when they play | £10m+ who played 60+ in 2025-26: actual 5.74; learned 4.69, Nexus 5.17, ensemble 4.90 | High: captaincy and premium transfers | Two component fixes rejected; odds lifted the top-five return; still open |
| The top-five ranking is weaker than the champion's in 2025-26 | Ensemble 4.39 against 4.54 (with odds) | High: blocks promotion | Open; the live ledger decides |
| 60+ minutes is treated as "starter" | Classifier classes are 0, 1-59 and 60+ | Medium | A3 built: start chances published; the classifier was not beaten on minutes log loss, so it stays |
| Hauls under-predicted about 5% | 474 against 497 in 2025-26, 169 against 177 this season (with odds) | Medium | Open: two fixes tested and rejected (D5) |
| Bonus leans to goalkeepers and defenders | 2025-26: GKP +12%, DEF +6%, MID −8% | Medium | Open: per-position BPS offsets tested and rejected (D5) |
| Clean sheets 17% low this season | Goals fell short of xG league-wide | Low-medium | Odds partly correct it; recheck |
| Suspension weeks read as lost minutes | Was fixed by hand by dropping rows | Medium | Fixed (A4): bans rebuilt from cards and FPL's status are skipped in the history |
| Archive FPL xP leaks results | Correlation 0.60-0.66 with the same week | Was high; fixed | Dropped as a baseline (Phase 5) |
| Codex default model changed silently | Default became gpt-6.2-sol | Low | Fixed: `FPL_CODEX_MODEL`, default gpt-6.2-astra |
| Scheduled ingest runs every 6-24 hours, not every 2 | GitHub throttles scheduled runs | Medium before deadlines | Ingest by hand before advice; the training workflow refreshes odds |
| 2025-26 shaped some design choices | Both models' features chosen with it known | Methodological | Treated as development evidence; ledger is the clean test |
| Replays have no chips, hits or news | By design (phase 5) | Medium | D1 replayed chips; hits and news still not replayed |

## 5. Reuse as is

The FPL client and ingest, the scoring rules, the ledger, the match model, the components, the simulator, both optimizers and their legality checks, the backtest and its promotion rule, the evidence check, the news scout's schema and the web app's shell and design system.

## 6. Rewrite or replace

- **Minutes model:** replace the 0/1-59/60+ classifier with start, substitute and no-appearance probabilities, plus minutes given a start (A3).
- **News handling:** move from a one-off Codex file to stored items, extraction and retrieval (B1-B3). Keep the Codex scout as a research tool.
- **Advice flow:** the advisor CLI prints a prompt for a chat model. The decision pipeline (B4) should assemble the brief deterministically, and leave the chat model to research and critique.

## 7. Free data that can be integrated

See [data-sources.md](data-sources.md) for licences, limits and deadline safety. In short:
- FPL API, including news and set-piece order (live, now snapshotted);
- the vaastav archive (history; FPL xP excluded);
- football-data.co.uk odds (pre-closing, integrated);
- openfootball league fixtures (public domain; Champions League only up to 2025-26);
- RSS headlines from major outlets (headline, summary and link only);
- football-data.org's free tier (needs a free API key, see below).

## 8. Unavailable or unreliable

- **Player-level odds** (anytime scorer) are not in any free historical file. They are not used, and no values are fabricated.
- **European and cup minutes per player:** no free, licensed source. FBref, Sofascore, FotMob, Understat and WhoScored either forbid automated access in their terms or have no stable API. Club-level congestion (fixture dates) is possible with a football-data.org key; player minutes are not.
- **Historical team news before 6 December 2026:** cannot be reconstructed deadline-safe. The snapshots start the record.
- **Confirmed line-ups** arrive an hour before kickoff, after the FPL deadline: useless for deadline decisions.
- **Formations and tactical positions:** not in the FPL API, so Manager DNA and role intelligence are not possible without event data.

## 9. Architecture changes proposed

1. **Keep the champion-challenger split.** `learned-hgb-v3` and `advisor/optimizer.py` advise. Every Nexus model stays in shadow until it passes a rule fixed before its test.
2. **A deterministic decision pipeline** (`fpl_nexus.agents`). Each "agent" is a Python function with typed input and output, a timeout and a fallback. Only research and summaries use an LLM: Ollama locally, Codex optionally. LangGraph is not adopted: a plain pipeline is easier to test and needs no new dependency.
3. **News store** in Supabase: `news_items` (with pgvector embeddings) and `news_signals`, filled by a local job, because Ollama runs on this laptop.
4. **One brief per deadline** (`gameweek_briefs`) feeding a consolidated website page.

## 10. Prioritised backlog

| ID | Task | Depends on | Acceptance criterion | Status (6 Dec) |
| --- | --- | --- | --- | --- |
| A1 | Player snapshots each ingest | – | Rows only on change; idempotent | Tested, collecting |
| A2 | Bookmaker odds in the match model | – | Match gate on 2025-26 held out | Historically validated |
| A3 | Start / substitute / no-appearance model | – | Lower multiclass log loss and Brier than the current classifier on 2022-25, then on 2025-26 held out | Historically validated as start chances (calibration error ≤ 0.010); not better on minutes classes, so not wired into points |
| A4 | Skip known suspension weeks in `features.py` | A1 for future weeks | Retrain gate passes; a served ban no longer lowers the next forecast without manual row drops | Historically validated and adopted in the champion's features (first match after a ban: MAE 2.43 → 2.05) |
| B1 | News collector (RSS, FPL news) | A1 | Items stored with URL, publication and retrieval time; duplicates merged | Tested (`news/collect.py`) |
| B2 | Local LLM extraction (Ollama) | B1 | Schema-valid output; names matched to FPL ids; instructions inside articles ignored (test) | Tested (`news/extract.py`) |
| B3 | Retrieval and `ask` with citations | B1, B2 | Every answer cites stored items; says "no evidence" when there is none | Tested (`news/retrieve.py`) |
| B4 | Decision pipeline and gameweek brief | A2, B3 | Runs end to end; fails safe per step; legality verified | Tested (`agents/brief.py`, `docs/decision-engine.md`) |
| C1 | Website: decision, odds, news and minutes pages | B4 | Pages show only stored data, with shadow labels | Tested (`/nexus/decision`, `/nexus/matches`, `/nexus/news`, `/nexus/minutes`) |
| C3 | Monitoring and decision ledger | B4 | Every finished gameweek scored automatically; health checks with thresholds; alerts in CI and the brief | Tested (`evaluate/monitor.py`); first scores after GW15 |
| C2 | Explainability (permutation importance, component breakdown) | – | Published per model version | Tested (`evaluate/explain.py`: TreeSHAP for the champion and the ensemble, Nexus parts; on the website) |
| C4 | Prospective check on ledger gameweeks | Ledger from GW15 | The promotion tests on unseen gameweeks; nothing judged before 10 | Tested (`evaluate/prospective.py`); waiting for data |
| D1 | Season replay of the phase 4 optimizer with chips and hits | – | Same promotion rule; about 3 minutes per deadline, so run overnight | Historically replayed: planning gain +33 (95% interval −136 to +203), chip gain +69; preferred by the fixed reading, not significant. Hits not replayed |
| D2 | News ablation | B1-B2 and 10+ gameweeks of history | Start-probability Brier improves with news | Harness built, mechanism and rule fixed (`evaluate/ablation.py`); waiting for 12 qualifying gameweeks from GW16 |
| D3 | Effective ownership and rank odds | Elite samples | EO estimate within 5 points of the top-10k sample | Tested; **failed** (23.8 points: 15% of the field played a Free Hit in GW14 and captaincy moved). Report only, not used in advice |
| D4 | Calendar and congestion features | football-data.org key (received 6 Dec) | Minutes log loss improves on rows next to a Champions League match | Rejected: affected-row gain −0.0048 in 2024-25, +0.0020 in 2025-26 (95% −0.0027 to +0.0013); calendar still collected |
| D5 | Haul and bonus calibration fixes | – | Haul count within 3%; bonus by position within 10% | Tested, both candidates rejected (rate uncertainty lowered hauls; BPS offsets left forwards at +11%); simulator unchanged |

## 11. Dependencies

A1 feeds A3 (future weeks), B1, D2 and A4. A2 feeds every Nexus model. B1 → B2 → B3 → B4 → C1. D2 needs B1-B2 and time. D1 is independent but expensive.

## 12. Metrics and acceptance criteria

See [model-evaluation.md](model-evaluation.md). In short:
- forecasts: MAE, RMSE, rank correlation, top five per position, captaincy and calibration;
- probabilities: Brier, log loss and calibration error;
- decisions: replay points, transfer gain and net points after hits;
- promotion: the rule in the roadmap, unchanged.

## 13. Compute

| Job | Time on this laptop | Where it runs |
| --- | --- | --- |
| Ingest | About 1 minute | GitHub Actions |
| Learned retrain and gate | About 5 minutes | GitHub Actions |
| Nexus walk-forward (5 seasons) | About 12 minutes, cached | GitHub Actions cache, local |
| Ensemble walk-forward (2 seasons) | About 7 minutes | Local, CI for the live forecast |
| Backtest (cached) | About 2 minutes; 15-25 to rebuild | Local |
| Phase 4 optimizer | About 3 minutes per deadline | Local |
| Ollama `qwen2.5:3b` extraction | About 1-3 seconds per item on the RTX 3050 (4 GB) | Local only |
| Embeddings `nomic-embed-text` | Well under a second per item | Local only |

## 14. Risks, limitations and assumptions

- **Multiple testing:** every new candidate tested on 2025-26 and this season raises the chance of a lucky pass. The ledger, from GW15, is the clean test.
- **Small samples:** this season's 13 gameweeks give intervals of about ±100 replay points.
- **Odds timing** is estimated (Friday or Tuesday at 16:00 UTC) from the publisher's notes, not measured.
- **The local LLM is small** (3B parameters). Its extractions are checked against a schema and FPL's own flags, and they never raise availability.
- **GitHub's scheduled runs are unreliable.** Deadline-critical steps are also run by hand.
- **Free-tier limits:** Supabase 500 MB. Snapshots add rows only on change; news items store excerpts, not articles.

## 15. Deep validation audit (6 December 2026, second pass)

A second brief ("Deep Validation, Critical Bug Fixes and Predictive Performance Upgrade") listed suspected correctness problems found by reading the code. Each one was checked against the code and the production database at commit `a368155` before anything was changed. **Confirmed** means it was reproduced; **disproved** means the code or data shows it cannot happen. "Verification" is filled in as each fix lands, with the commit.

### V1. Start chances are deleted on every publish (P0, confirmed)

- **Where:** `models/starts.py` `publish()`; `evaluate/ablation.py` `load_weeks()`.
- **Cause:** `publish()` runs `delete from nexus_minutes where season = …` and then inserts the open gameweek. `load_weeks()` reads `nexus_minutes` for every completed gameweek and does not check that the forecast was made before the deadline.
- **Reproduction:** on 6 Dec 19:50 UTC the table held one gameweek (GW15, 679 rows, published 14:38 UTC). Publishing GW16 would delete GW15.
- **Lost data:** start chances were first published on 6 Dec, for GW15 only, so nothing older existed to lose. Nothing is reconstructed: a walk-forward rerun is not a forecast that existed before the deadline.
- **Fix:** an append-only `minutes_forecasts` ledger. Each row carries:
  - the deadline and the generation and recording times;
  - the model version and an artifact fingerprint;
  - a data snapshot id;
  - every probability and expected-minutes value, with the fixture count stated.

  `nexus_minutes` stays as the latest forecast for the website. The ablation selects the last forecast recorded before each deadline.
- **Regression tests:**
  - publishing GW16 and GW17 keeps GW15;
  - several forecasts in one gameweek are all kept;
  - the evaluation picks the last pre-deadline forecast and ignores later ones;
  - blank and double gameweeks are stated explicitly.
- **Verification (6 Dec):**
  - `tests/test_minutes_ledger.py`: 7 tests, 4 of them on an isolated Postgres 16 (Docker), all pass.
  - Production migration applied (additive: two tables, append-only triggers). The first ledger forecast is GW15: 679 players, generated 19:45 UTC, deadline 12 Dec 13:30 UTC.
  - The news ablation reads the ledger.

### V2. Odds are overwritten and their timing is inferred (P0, confirmed)

- **Where:** `ingest/odds.py` `store()` and `collected_at()`; `models/match.py`, which uses odds when `collected_at <= deadline`.
- **Cause:**
  - The upsert on `(season, fixture_id, source)` replaces the earlier probabilities and timestamps.
  - `collected_at` is an estimate (Friday or Tuesday, 16:00 UTC) from the publisher's notes, not a measured time.
- **Reproduction:** all 140 rows for 2026-27 were downloaded on 6 Dec 14:37 UTC, after the deadline of every fixture they cover. Their estimated collection times are all before the deadlines, so the match model treats them as pre-deadline information.
- **Fix:** an append-only `odds_snapshots` table. Each row carries:
  - the original decimal odds;
  - the margin-free probabilities and the derived goal rates;
  - the retrieval time, any time the publisher provides, the estimated time, and a time basis (`observed`, `publisher` or `inferred`);
  - the source file and its SHA-256;
  - the market coverage and the deadline.

  `fixture_odds` stays as the latest view. Strict prospective evaluation uses only `observed` snapshots retrieved before the deadline; historical results that use `inferred` times are labelled "reconstructed". Quality checks are added.
- **Regression tests:**
  - a revised file adds a snapshot and keeps the old one;
  - re-reading an unchanged file adds nothing;
  - the strict selection rejects inferred or post-deadline rows;
  - the quality checks catch bad sums, missing odds, duplicates and extreme goal rates.
- **Verification (6 Dec):**
  - `tests/test_odds_snapshots.py`: 8 tests, 3 on an isolated Postgres, all pass.
  - Production migration applied. The first ingest stored 1,660 snapshots, all `inferred` (every file was downloaded after its matches' deadlines) and with no quality issues.
  - Timing sensitivity, fixed settings (`match odds-timing`): with collection a day later than estimated, almost no odds are deadline-safe (10 of 380 in 2025-26) and the 2025-26 gain disappears (goals log loss 1.4350 against 1.4491 with no odds). This season the odds did not help (1.4766 against 1.4730). Odds-based historical results are labelled reconstructed. The live forecasts stay deadline-safe because they read odds downloaded before the deadline.

### V3. Prospective evaluation counts calendar weeks and compares unequal samples (P0, confirmed in part)

- **Where:** `evaluate/prospective.py` `complete_weeks()` and `check()`; `evaluate/backtest.py` `season_table()`, `errors()`, `ranking()` and `replay()`.
- **Confirmed:**
  - `complete_weeks()` counts finished gameweeks, with no check of coverage, model version or source presence.
  - `season_table()` marks a row "core" when `nexus` and `learned` exist, so `ensemble` and `fpl-ep` can be missing inside the core. `errors()` takes a pandas mean, which skips missing values, so those sources are scored on fewer rows than the champion.
  - `replay()` reads a missing forecast as 0.0 points.
- **Disproved:**
  - **Duplicate forecasts:** the ledger's primary key `(season, deadline_gw, source, gameweek, player_code)` allows one forecast per source, player and gameweek, so `aggfunc="last"` never chooses between duplicates.
  - **Post-deadline forecasts:** `ledger.record()` writes nothing once the deadline has passed (checked at record time), so post-deadline forecasts cannot enter the ledger.
  - **Historical backtests:** `available()` drops any source with a missing core row, so historical comparisons use identical samples.
- **Limitation kept:** `ledger_predictions` keeps only the last forecast before each deadline per source, and that is the forecast the rule scores. Since R10 (6 Dec), the append-only `ledger_history` also keeps every earlier version of the deadline week's forecast that changed, with its time and model version.
- **Fix:** eligibility at gameweek and player level. A gameweek qualifies for a comparison only when:
  - the results are complete;
  - the champion and the challenger were both recorded before the deadline, with model versions;
  - each covers at least 95% of the players who played.

  Comparisons use the common player-gameweek rows only. Missing counts and reasons, coverage and versions are reported. The minimum stays at 10 qualifying gameweeks.
- **Regression tests:**
  - a challenger missing a gameweek, or with low coverage, gets a smaller qualifying count;
  - accuracy uses identical rows;
  - a missing forecast is never scored as zero;
  - finished gameweeks alone do not reach the minimum.
- **Verification (6 Dec):**
  - `tests/test_prospective_eligibility.py`: 6 tests, all pass, with the earlier prospective tests unchanged.
  - Run on production: 0 of 10 ledger gameweeks complete (GW15 not yet played).
  - The coverage threshold (95%) was fixed before any ledger week was played, and is written next to the rule in `model-evaluation.md`.
  - A duplicate forecast now raises an error instead of being resolved silently.

### V4. The champion's backtest forecasts predate the A4 fix (P0, confirmed)

- **Where:** `evaluate/backtest.py` `cached()`; the GitHub cache key in `.github/workflows/train.yml`.
- **Cause:** `cached()` reuses any stored pickle that covers the needed gameweeks. Locally it records no code, data or configuration fingerprint. In CI the key hashes code only, and `restore-keys` accepts older entries.
- **Reproduction:**
  - The local `backtest-*-learned.pkl` files were written on 5 Dec, 23:04-23:23 Arizona time.
  - A4 (suspension weeks skipped in the champion's history) was committed on 6 Dec at 03:44 Arizona time.
  - Every comparison run since then reused pre-A4 champion forecasts: the GRU, D4 and the ensemble checks.
- **Fix:** each cached frame stores a fingerprint of the model code, settings and source data (row counts and latest ingest per season). A mismatch rebuilds the frame. Then the comparisons are rerun against the A4 champion and any difference from earlier reports is recorded.
- **Regression tests:** a cache with a different fingerprint is rebuilt; an identical one is reused.
- **Verification (6 Dec):**
  - Each frame now carries a fingerprint: the model code's hash, the settings, and a digest of the finished results the frame was built from (every season up to its own). A frame without one, or with a different one, is rebuilt. Live points and odds for coming fixtures do not change it.
  - The CI cache can still restore an older entry, but a stale frame inside it is rebuilt.
  - `tests/test_backtest_cache.py`: 4 tests pass.
  - Rerun against the A4 champion (R1), with every frame rebuilt: still no switch. The ensemble's top-five gap is 0.047, not 0.002, and the GRU is still rejected. Both runs are in `experiment_log` and `docs/model-evaluation.md`, beside the earlier entries, which are kept.
  - The old and shared lineup scoring were compared on the same tables: identical in every week. The differences come from A4 itself, which changed the champion and the shared history features.

### V5. Decision scoring misses Bench Boost, chips that change the squad, hits and validity (P0, confirmed)

- **Where:** `evaluate/monitor.py` `score_brief()` and `score_decisions()`; `agents/brief.py` `choose()`.
- **Correct already:** automatic substitutions (keeper for keeper, legal formations, bench order), vice-captain fallback, Triple Captain, negative points, blanks and doubles. Chip names match between `advisor/context.py` and the scorer.
- **Confirmed:**
  - Bench Boost: the bench is never counted.
  - Free Hit and Wildcard: the brief does not carry the chip's squad, so scoring the old squad would be wrong.
  - Recommended hit cost is not computed. `verify` blocks unplanned hits only when free transfers are known.
  - Actual manager points are stored gross and never netted.
  - `score_decisions()` scores the last pre-deadline brief whatever its status, so a blocked brief would be scored.
  - Alternatives are stored as moves without lineups, so rolling and rejected bundles are never scored.
  - Captaincy, transfer and chip regret are not computed.
  - Two scoring implementations exist: `monitor.lineup_points` and `backtest.week_points`.
- **Fix:**
  - one FPL scoring module;
  - `score_brief()` handles Bench Boost, and marks Free Hit and Wildcard briefs unavailable unless the chip's squad is stored;
  - gross, hit and net are computed for both the recommendation and the manager;
  - lineup, captaincy, transfer and chip regret, each labelled as hindsight;
  - blocked briefs are recorded as unavailable;
  - new briefs store the roll option's and each alternative's lineup and captain, so they can be scored. Briefs saved before this cannot be.
- **Regression tests:** Bench Boost, Triple Captain, vice fallback, double absences, a goalkeeper substitution, a hit deduction, a blocked brief, and a roll alternative scored.
- **Verification (6 Dec):**
  - `evaluate/team_points.py` holds the rules. The decision ledger and both replays use it. The replays' bench-order substitution gave the same XI as the starter-order rule in 200,000 random gameweeks, so replay results are unchanged.
  - `tests/test_decision_scoring.py`: 10 tests, one on an isolated Postgres, all pass, with the earlier monitor tests unchanged.
  - FPL's stored gameweek points were confirmed gross: total = previous total + points − transfer cost in every gameweek with a hit.
  - The migration (additive columns, relaxed NOT NULLs) passed on the isolated database.
  - Briefs saved before this change hold no alternative lineups, so their options cannot be scored; the GW15 brief must be re-saved to carry them.

### V6. A green workflow does not mean the pipeline worked (P0, confirmed)

- **Where:** `.github/workflows/train.yml` and `ingest.yml`.
- **Cause:** 13 steps have `continue-on-error: true`, including the steps that record shadow forecasts to the ledger. Nothing records which stages ran, failed or produced how many rows. There is no single deadline command.
- **Already in place:**
  - GitHub concurrency groups stop overlapping runs.
  - The champion retrains only when a gameweek has finished (`--if-stale`).
  - The brief's freshness step checks the age of the ingest, predictions, odds, news and ledger.
- **Partly confirmed:** the ensemble step refits its model on every run (a cost issue, not a correctness one; P2).
- **Fix:**
  - a `pipeline_runs` / `pipeline_stages` manifest (commit, times, stage status, errors, row counts, coverage, model versions, gameweek, deadline);
  - mandatory and optional stages;
  - one `python -m fpl_nexus.pipeline deadline` command that runs the deadline workflow and reports anything missing or stale;
  - the workflows run their steps through it, so failures are visible.
- **Regression tests:** a failed optional stage is recorded and does not stop the run; a failed mandatory stage marks the run failed and keeps the brief from showing as ready; a second run while one is active is refused.
- **Verification (6 Dec):**
  - `python -m fpl_nexus.pipeline run train|deadline` runs each stage as its own process, with a timeout and a retry limit. Each stage is recorded in `pipeline_stages` and the run in `pipeline_runs`.
  - Mandatory stages fail the run and skip the stages that depend on them.
  - A deadline run lists every reason it is not ready, and ends READY, CHECK FIRST (the brief's flags are the only reason, listed) or NOT READY (`tests/test_pipeline_verdict.py`). Added 6 Dec: every GW15 brief came out `check`, so before this a run with fresh inputs still printed NOT READY.
  - `python -m fpl_nexus.pipeline show` prints the latest run.
  - `tests/test_pipeline.py`: 9 tests pass. Two of them run on an isolated Postgres: the manifest is written, a concurrent run is refused, and the public key cannot read the manifest.
  - The tables were applied to production on 6 Dec, after the isolated test database. Row-level security is on, with no public policy.
  - `train.yml` now runs one step, `python -m fpl_nexus.pipeline run train`, and the job timeout is 90 minutes. That step replaced 13 `continue-on-error` steps.
  - Each stage's own output is copied into the run log.
  - An interrupted, cancelled or timed-out run is closed as failed (SIGTERM is handled), so it cannot block later runs.
  - Two more tests cover this.
  - First CI run through the pipeline (6 Dec, GitHub run 47698722284): all 13 stages ok in 955 s, the gate passed, and each stage's output is in the log.

### V7. Personal strategy is publicly readable (P0, confirmed; fix needs approval)

- **Where:** `db/schema.sql` row-level security; `web/lib/supabase.ts`; the deployed website.
- **Confirmed:** the website reads the database with the public key, and the personal tables (recommendations, saved team, decision history, league data) have public read policies, as do the public pages that show them. Details are kept out of this public repository until the fix is approved.
- **Not exposed:** the service-role key (server and CI only) and the football-data.org key (`.env` and GitHub secrets).
- **Proposal:** given to the owner directly. Not applied: it changes access and needs the owner's approval.

### V8. News confidence counts one outlet many times and adds up contradictions (P1, confirmed)

- **Where:** `news/extract.py` `combine()`.
- **Cause:**
  - The independence key is `(source, title_key)`, so an outlet's several articles count as several sources.
  - The same statement under different headlines counts again.
  - Every claim, whatever its status, multiplies into one confidence, so a contradicting report raises the confidence of the reported status.
- **Fix:** cluster evidence by player, claim and original statement; take at most one weight per outlet per cluster; compute a separate score for each competing status; label the score as heuristic, not a probability.
- **Regression tests:** five outlets repeating one quote count once; an outlet's three articles count once; a contradiction lowers the selected status's score.
- **Verification (6 Dec):**
  - `combine()` groups evidence into clusters: the same outlet, the same syndicated headline, or the same quote (its first twelve words after folding accents and case; quotes under three words are not matched). Each cluster counts once, at its strongest claim's weight.
  - Each status (out, doubt, available, back) gets its own score. A report of a different status never raises it, and the score is labelled a heuristic, not a probability.
  - Doubt against available now counts as a contradiction.
  - The contradiction stays flagged unless the newest report is confirmed and newer than every conflicting one.
  - FPL's own status still wins. A newer confirmed report that disagrees with it is returned as `newer_than_official` instead of being dropped.
  - `tests/test_news_evidence.py`: 7 tests on the evidence rules pass. The 22 earlier news tests pass unchanged.
  - The news ablation (R4) recomputes these scores at each deadline it judges, so every judged gameweek uses the same rule. Its first gameweek is GW16, so the rule changed before any qualifying week.

### V9. RAG citations are checked for range, not support (P1, confirmed)

- **Where:** `news/retrieve.py` `check_citations()`.
- **Cause:**
  - The check passes when the numbers are in range.
  - `[FPL]` passes even when no FPL fact was supplied.
  - No sentence-level check exists.
- **Fix:**
  - structured claim-level answers (claim, sources, quote, time, certainty);
  - checks that each cited item names the player, that the quote appears in it and is no later than the question time, and that `[FPL]` cites facts actually supplied;
  - unsupported claims removed or qualified;
  - a small labelled evaluation set.
- **Verification (6 Dec):**
  - `ask` now asks the model for its answer as claims. Each claim carries its text, the items it cites, a word-for-word quote and a certainty (confirmed, reported or speculation): Ollama with a JSON schema, or Codex with the same instruction.
  - `claim_problem()` checks each claim. It must:
    - cite only items that exist, and cite `[FPL]` only when FPL facts were supplied;
    - cite only items published before the question;
    - carry a quote of three or more words that appears word for word in a cited item;
    - name only players that a cited item also names, in its text or its linked players;
    - state only numbers, injury terms and clubs (aliases included) that a cited item states.
  - Failing claims are removed and listed with their reason. Speculation is kept but marked "Unconfirmed". The answer is rebuilt from the claims that pass, or says the evidence does not support one.
  - Player names in questions and claims are now also matched loosely, as whole words. Short names such as "Saka" were missed before, so a question about him got no FPL facts.
  - Live check on 6 Dec with the local model, asked "Is Saka fit for the weekend?":
    - before the fix, it answered from an item about another player;
    - after it, the supported claim was kept and "a thigh injury", taken from FPL facts the claim did not cite, was removed.
  - `tests/data/news_grounding_cases.json` holds 24 hand-labelled claims. The check agrees with every label (`tests/test_news_grounding.py`).
  - **Limit:** presence is checked, not meaning. A claim can still misread an item it quotes correctly. The labelled set tests the check, not the model's answers.

### V10. Confirmed news only warns (P1, confirmed)

- **Where:** `agents/brief.py` `news()` and `verify()`.
- **Cause:**
  - `verify` blocks a starter only on FPL's own status.
  - A credible, confirmed "out" from a club or press conference not yet reflected by FPL is only a warning.
- **Fix:** confirmed unavailability (club or manager statement, high-credibility source) requires a rerun with that player out, or blocks the brief. Uncertain news stays scenario analysis; the champion's forecast is unchanged and kept for evaluation.
- **Verification (6 Dec):**
  - The brief's news items now carry the player code, the confirmation flag and any `newer_than_official` report.
  - `confirmed_absences()` lists recommended starters and incoming players with a confirmed, uncontradicted report that they are out (injury or suspension). It also lists those whose FPL status is older than a confirmed report saying they are out.
  - `verify` fails on any of them: the brief is not ready until it is rerun with the player out.
  - Unconfirmed, contradicted and doubtful reports stay warnings.
  - The champion's own forecast is not edited, so the ledger still scores it as published.
  - Tested in `tests/test_news_evidence.py`.

### V11. Transfer flow covers only the 150 biggest movers (P1, confirmed)

- **Where:** `ingest/snapshots.py` `transfer_rows()` (`TRANSFER_PLAYERS = 150`).
- **Cause:** players enter the sample only after they are already moving, so a nightly price model trained on it would miss the start of a move. The weekly price model does not use this table: it uses the archive and each player's FPL history, the full universe.
- **Fix:** record every player each ingest (about 700 rows; well within the free tier).
- **Verification (6 Dec):** `transfer_rows` keeps everyone by default; regression test in `tests/test_snapshots.py`. Rows before the fix stay as they are, a documented biased sample.

### Other items in the brief

The following are improvement work, not defects, and are listed in the register below. Each is judged under its own fixed rule:
- the predictive work (§12-13, §17, §19);
- optimizer replay with hits and opportunity cost (§14);
- price timing (§15);
- effective ownership (§16);
- more football data (§18);
- the decision center (§20-21).

## 16. Issue register

P0: correctness, data loss, temporal leakage, critical reliability. P1: predictive quality and actionable decisions. P2: advanced capabilities and experiments. P3: optional.

| ID | Priority | Issue | Status |
| --- | --- | --- | --- |
| V1 | P0 | Start chances deleted on publish | Fixed 6 Dec: `minutes_forecasts` ledger (append-only trigger), migration tested on an isolated Postgres, applied; GW15 recorded |
| V2 | P0 | Live models used inferred bookmaker timing | Fixed locally. Strict observation and schedule checks flow through forecasts. Historical sensitivity repeated. |
| V3 | P0 | Prospective eligibility and unequal samples | Fixed 6 Dec: per-week eligibility (pre-deadline, versioned, 95% coverage), identical samples, missing counted |
| V4 | P0 | Stale backtest caches (pre-A4 champion) | Fixed 6 Dec: frames fingerprinted by code, settings and results; comparisons rerun (R1) |
| V5 | P0 | Decision scoring: Bench Boost, Free Hit, hits, validity, alternatives | Fixed 6 Dec: shared FPL rules, gross/hit/net, regrets, blocked and squad-chip briefs unavailable, options scored |
| V6 | P0 | Pipeline manifest, mandatory stages, deadline command | Fixed 6 Dec: manifest (applied to production), mandatory stages, deadline readiness; the train workflow runs through it |
| V7 | P0 | Personal strategy publicly readable | Anonymous access reconfirmed. Local-only cutover specified below and awaiting approval. |
| V8 | P1 | News evidence independence and contradictions | Fixed 6 Dec: evidence clusters, a score per status (heuristic), contradictions kept, newer reports flagged |
| V9 | P1 | Claim-level RAG grounding | Fixed 6 Dec: structured claims; citation, time, quote, player and specifics checks; unsupported claims removed; 24-case labelled set |
| V10 | P1 | Confirmed news only warns | Fixed 6 Dec: a confirmed out for a starter or incoming player blocks the brief until it is rerun |
| V11 | P1 | Transfer flow sample of 150 movers | Fixed 6 Dec: every player recorded |
| R1 | P1 | Reproduce champion, Nexus and ensemble comparisons against the A4 champion | Done 6 Dec: no switch (every challenger fails the top five; ensemble by 0.047); GRU still rejected; logged |
| R2 | P1 | Premium-player error, split by component (appearance, team goals, share, bonus) | Diagnosed 6 Dec: champion unbiased unconditionally (low by 0.3-0.6 for nailed starters who play); Nexus bonus too high for £10m+ in all five seasons; nothing changed. Follow-up not pursued: premium bonus per 90 swings 0.83-1.10 between seasons, as much as the gap, so a fix sized on the tuning seasons would fit noise (roadmap) |
| R3 | P1 | Optimizer replay with hits, horizons 1-6 and transfer opportunity cost | Done 6 Dec under its fixed rule: chose a 6-week horizon without hits on 2023-25; its one-time test scored 2,822 against D1's 2,869 (−47; 95% −213 to +102), so D1's setting stays. The value of a hit flips sign between horizons (+85, −1, −104, +40): noise. Solver settings (discount, margins, bench weight, chip timing) are still unvalidated |
| R4 | P1 | Calibrated news adjustment to minutes (news ablation) | Collecting data |
| R5 | P1 | Price timing in transfer advice | Not before validation |
| R6 | P2 | Effective ownership model (D3 failed) and rival simulation | Rival simulation tested 7 Dec under its fixed rule: both modes failed (after the deadline Brier 0.2044 against the independent baseline's 0.2050, but near-even pairs were won 60% of the time against 50% predicted; before the deadline 0.2171 against 0.2157), so nothing is shown. EO observations recorded from GW14 (`field_samples`, `field_eo`, append-only; migration tested on an isolated Postgres, applied); an EO model waits for them |
| R7 | P2 | Simulator: formation-aware lineups, joint availability, correlated bonus | Line-ups done 6 Dec under fixed rules: simulated 60-minute counts per position were too spread out (six or more defenders 5.0% against 0.7% observed). Sampling each position apart was rejected (impossible draws rose in all three seasons); position-ordered blocks were adopted (distance 0.530 → 0.323 and 0.440 → 0.243 on two unseen seasons, impossible draws unchanged, calibration held). Forecasts are unchanged. Keepers done 7 Dec under a fixed rule: their 60-minute chances per club-match now sum to 0.99 (keeper Brier lower in all four test seasons, two-keeper draws about 2% → 0, calibration held); adopted. Diagnosed, nothing to test: team goals are not over-spread (dispersion 0.86-1.07), and teammates' BPS residuals barely correlate (0.02 in four of five seasons; 0.14 in 2024-25, unexplained). Joint availability beyond the club remains open |
| R8 | P2 | Learning-to-rank and other targeted experiments | Triaged 6 Dec. **Dixon–Coles: not run**, because it cannot change an FPL forecast: its adjustment to the 0-0, 1-0, 0-1 and 1-1 scorelines cancels in every marginal (for example −λμρ·e^(−λ−μ) + μρ·λe^(−λ−μ) = 0 for a home clean sheet), so each side's goals and clean-sheet chance are unchanged and only draw chances move, which FPL does not score. **Ranking and other new architectures wait**: the brief puts new information first (prospective check from GW15, news ablation from GW16), and Nexus, the blend, the ensemble and the GRU have already been judged on 2025-26 and this season, so each further candidate weakens that test |
| R9 | P2 | Decision-level disagreement and ablation (prediction against optimizer) | Live part done 6 Dec: the brief's `decisions` step runs Nexus and the ensemble through the champion's rules and values both calls under both forecasts. Historical ablation scoped, not run: the cells that exist are the one-week optimizer with each model (learned 2,769, Nexus 2,767) and the phase 4 optimizer with Nexus (D1). The missing cell, the champion through the phase 4 optimizer, needs his multi-week forecasts as of each past deadline (feasible: `learned.upcoming_examples` reads only rows known before the deadline), but the phase 4 replay chooses and re-scores plans on Nexus's simulated draws, so the champion's means would need those draws rescaled per player: an approximation whose result would mix both models |
| R10 | P0 | Complete multi-gameweek forecast provenance | Implemented locally. Full runs and immutable payloads complement legacy lead-time history. |
| R11 | P2 | Ensemble refits on every run | Measured 6 Dec, no change: with the walk-forward cache warm the stage takes about 80 s, of which the refit is 18 s. The first pipeline run took 330 s because a component code change invalidated the CI cache key, so all five seasons' Nexus frames were rebuilt once (252 s) and stored; later runs rebuild only the current season after a gameweek finishes (about 45 s). Caching the fitted model would save 18 s and risk serving a stale fit |
| R12 | P2 | More free competition data (Europa, cups) and manager tenure | Investigated 6 Dec (`docs/data-sources.md`): no free, permitted source for the Europa and Conference Leagues, domestic cups, non-league minutes or formations, so these stay known limitations. Coaches recorded from football-data.org (`club_coaches`, append-only; migration tested on an isolated Postgres, applied); rotation profiles split at a recorded change. Change dates are only bounded between runs, and changes before 6 Dec are unknown |
| R13 | P3 | Decision center consolidation and labels | Labels done 6 Dec: every Nexus page states its role (production, shadow, flags only, flags and safety, information only, evaluation), checked against what the advice and brief actually read; the decision page shows each challenger's call. Consolidating pages is open |
| V12 | P1 | Single transfers valued without the captain's armband (plans counted it; `choose` compared them) | Fixed 6 Dec: found while building R9; single moves now count the captain's second score. GW15's pick unchanged; selling the captain now shows −10.82 instead of −7.01 over four weeks |

### Final audit follow-up

Reviewed `main` and `origin/main` through `e4964bdbb347639448df06b77a2ded611083fa1c` before editing. Both matched. The following changes and checks are local to this working tree. The deployed warehouse was queried read-only, and the legacy schema migration and historical evaluations ran against isolated PostgreSQL 16 databases.

| Work | Result or outstanding evidence |
| --- | --- |
| V2 strict odds | Match forecasts, Nexus components, the ensemble, simulations, the advanced planner and brief market checks now use immutable observations captured before cutoff and the recorded deadline. Market rows that fail mapping, kickoff, decimal odds, probability or goal-rate validation are skipped. Each eligible reobservation can establish new provenance. Later schedule revisions invalidate eligibility for a new forecast, while the original decision remains tied to its captured inputs. Four-mode results are in [the experiment record](model-evaluation.md). |
| R5 price forecasts | Weekly private shadow runs preserve exact feature snapshots, observed cutoffs, the two scheduled endpoints, model parameters, the historical artifact digest and actual movements where both endpoint readings qualify. The live forecast uses the cached warehouse and a fresh bootstrap near the deadline. Historical match records lack verified deadline price timestamps. The revised archive check passed its original thresholds. Prospective outcomes are still unavailable, so the ledger remains private and price chances have no role in transfer recommendations. |
| V6 orchestration | Parent and stage transaction advisory locks fence local and CI runs sharing the warehouse. Ingest and train use the same lock. An orphaned stage prevents takeover until its lock releases. A successful GitHub run attempt is accepted once. A failed mandatory stage produces a blocked revision for the current deadline. Optional model failures can coexist with a ready champion. Incomplete news extraction requires manual review. |
| R10 complete provenance | Forecast runs store every target and model revision. Content-addressed compressed payloads hold schedules, the player universe, available forecasts and availability. Model sources record their training or artifact identity when available, and odds-driven sources retain exact snapshot IDs. Full text and underlying signals remain in the news ledger. The old lead-time history stays available. |
| V7 privacy | Confirmed anonymous strategy access in the deployed database. A local-only cutover is specified below. Access changes and deployment remain pending approval. New private manifests, detailed chip states, draft briefs and price outcomes use RLS with no anonymous read policy. |
| V5 decisions and chips | The final eligible saved revision controls actionable scoring. Superseded, blocked and conditional revisions remain in the history, and the last technically valid brief can be scored as a counterfactual. Wildcard and Free Hit store their playing squad, bank, prices and post-chip state privately. Scoring applies the rule change in 2024?25. If a Free Hit was already active and the pre-window squad is unknown, its reversion and benefit remain unknown. Subsequent points are calculated against fixed pre-deadline lineups when outcomes exist. |
| V3 prospective replay | Uses the pre-deadline player universe and captured prices, checks fixture IDs and row counts, and rejects missing forecasts for owned players. The first contiguous ten-week block with comparable model versions enters each decision replay. The minimum and promotion tests stay as preregistered. The isolated run is waiting for evidence. |
| R4 news ablation | Uses version-compatible start chances, 95% single-fixture forecast coverage, feed sweeps on three of the four preceding days including the last day, 90% extraction completion, and at least five matched news-bearing player examples. The fixed two initial fitting weeks and ten judged weeks apply. The isolated run has zero judged weeks. |
| V10 team news recovery | Credible confirmed absences trigger a champion rerun with deterministic current-gameweek availability constraints. The original decision and evidence are preserved. The replacement must pass verification. Uncertain news remains a flag and is eligible for a what-if. |
| V9 semantic grounding | The checker uses the quoted clause in context for availability and injury claims. The hand-labelled set covers negation, conditionals, speculative updates, another player, historical injuries, clipped manager quotes, conflicting reports and ambiguous dates. Of 38 authored cases it accepted all 14 supported claims and abstained on all 24 unsupported claims. Precision and recall were 100% and abstention was 63.2% on this regression set. Accuracy on live article queries remains unmeasured. |
| R9 forecast × optimizer | The seven-cell deterministic test is implemented on shared, archived deadline runs. It waits for ten complete paired gameweeks. There are zero eligible weeks in the isolated run. Risk-aware cells still need source-specific, validated predictive distributions. |
| R13 decision center | The existing decision route uses the open gameweek and the latest revision. It exposes pipeline readiness and distinguishes verified, conditional and unverified results. The six-gameweek comparison holds the chosen squad and the roll alternative fixed. Scenario-dependent value of waiting and calibrated price uncertainty remain open. |
| Storage | The deployed database measured 77,745,299 bytes, about 74.1 MiB. Main evidence collections measured about 2.71 MiB for ledger predictions, 1.70 MiB for news embeddings, 0.76 MiB for minutes forecasts, 0.69 MiB for lead-time history and 0.66 MiB for odds snapshots, including indexes. Monitoring now reports database and evidence-table sizes. Indexes cover forecast runs and transfer batch lookups. Payloads are compressed and deduplicated. An archival export should verify checksums, row identities and recovery before any future storage reclamation. |

#### Verification

The PostgreSQL-backed suite passed 571 tests. The final mapping-rejection change also passed all ten isolated odds tests. The frontend passed 74 tests, ESLint and the Next.js production build. Ruff and the Git whitespace check passed. The reviewed schema was upgraded twice in PostgreSQL 16 with legacy rows retained and anonymous access to new private tables denied. The process tests covered simultaneous startup, timeout, abrupt process termination, an orphaned stage, duplicate execution and blocked finalization after a mandatory failure.

The football-data clone exercised the open-GW15 paths with strict odds enabled. It produced 40 match forecasts, 2,716 Nexus player-gameweek forecasts, 4,074 ensemble player-gameweek forecasts and 679 simulated player outlooks. A three-week optimizer problem loaded successfully from a synthetic squad. These runs used the statistical fallback because the clone contained zero eligible observed odds. The integration tests separately verify exact observation selection and persistence.

#### Privacy cutover awaiting approval

A zero-cost local-only cutover can keep the public website for generic football statistics and use the existing local PostgreSQL and loopback development server for private strategy.

1. Back up the private tables to an ignored local directory, restore them to local PostgreSQL and verify counts, keys, sample history and replay. Keep both copies through verification.
2. Remove manager lookups from shared public rendering. Use the public key for teams, gameweeks, fixtures, player statistics, generic model forecasts and aggregated field effective ownership. Audit `v_player_season` for its underlying relation privileges and keep generic experiment output free of manager details.
3. On the local workspace, retain manager lookups and private routes. The public deployment should require no manager identity for generic routes and should have no private recommendation, squad, rival or decision data in HTML, RSC responses, build caches or API calls.
4. After approval, revoke anonymous SELECT and drop anonymous read policies for `advisor_suggestions`, `gameweek_briefs`, `decision_scores`, `managers`, `manager_picks`, `manager_gameweek_history`, `manager_leagues`, `league_standings` and `league_rival_eo`. Review `monitor_runs`, `analysis_checks` and `experiment_log` for personal values before treating them as generic. Preserve the rows and owner access. Private manifests, drafts, chip details, price outcomes and forecast payloads should continue to have no anonymous policy.
5. Check anonymous database role access and HTTP responses on `/dashboard`, `/gameweek`, `/squad`, `/lineup`, `/planner`, `/transfers`, `/live`, `/leagues/*` and `/nexus/decision`, along with generic routes that use the shared workspace. Search the build and public workflow artifacts for private exports and exclude local model reports or raw inputs that include squad state. The inspected Next.js build kept data-dependent routes dynamic. Dynamic rendering still serves data to any visitor the route admits. No tracked environment, state or private-data file was found at the audited paths in Git history.

#### Remaining research

- Joint XI forecasting needs timestamped manager and availability histories spanning enough coach changes, along with substitute outcomes. The current starts model remains in place. Continue role, keeper and start snapshots without inferring past penalty or set-piece duties from current ownership of a role.
- Learning-to-rank, targeted losses, dynamic ensemble weights and quantiles need a fresh chronological evaluation window. The inspected historical holdouts have already informed model choices. The paired forecast × optimizer test above is the next comparison without retuning those seasons.
- Adaptive plans and fixture scenarios need timestamped information releases, checkable schedules, and price or injury scenario data. A reconstructed future schedule cannot establish the value of waiting. Existing plan replay and failed rival and EO evaluations remain in the experiment record.
- Continue collecting immutable post-deadline effective ownership. Compare new cohort estimates with simple baselines and quantify uncertainty once there is enough data. Keep private rival histories local. The prior model still has no calibrated rank-gain probabilities.

## Production readiness, 9 December 2026

The reviewed baseline is `72d79a2d3fa50feb0de2ae9223ef1e7b82bc4c9b`. Its Python, schema and web jobs passed. The production ingest succeeded. The follow-on production training completed all 17 stages in 20 minutes 47 seconds. The `learned-hgb-v3` gate was still passing for GW15, trained through GW14. Quality checks (Actions run 47762109253) · Production ingest (Actions run 47763122088) · Production training (Actions run 47763343429)

| Issue | Production verification and remaining work |
| --- | --- |
| V2, V6, R4, R5, R9, R10 · Additive schema | The preflight found missing archive, news, price and decision objects. The public application schema was backed up outside the repo in `%LOCALAPPDATA%\FPLNexus\backups` on 6 December. The custom PostgreSQL dump is 5,495,556 bytes and its SHA-256 is `288256dead3cab6cbf7b4890e385af48b392270da140f62332af3bb739a14a7f`. The dump contains private data and has a local checksum sidecar. The restored PostgreSQL 17 copy accepted the migration twice and retained sampled historical rows. The production transaction applied the upgrade under the pipeline locks, verified the new objects against the restored catalog and preserved sampled legacy rows and existing policy definitions. This backup covers the application schema. |
| V2 · Strict bookmaker odds | Production downloaded the source and exercised fallback when upcoming observations were absent. GW15 had 0 of 10 qualifying fixtures on 9 December. Inferred rows remain in the archive. A real strict-odds write and a production forecast linked to it still need a source observation before the deadline. |
| V1, R10 · Forecast archives and minutes | Production has immutable `learned`, `fpl-ep`, `match`, `nexus`, `ensemble` and `simulation` runs for GW15. The minutes ledger covers all 679 players in the open gameweek. Production scoring needs completed future weeks. |
| V6 · Deadline runs and overlapping jobs | Reapplying DDL during a routine job deadlocked with the local news embeddings writer. The local pipeline now checks the schema read-only. Explicit migration remains available. GitHub production ingest dispatches were more than 14 hours apart on 9 December despite the two-hour cron. Begin the full preparation before the last two hours and use the private fallback if the hosted queue is delayed. [GitHub schedule behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) |
| R9 · Forecast × optimizer | 0/10 qualifying completed weeks. The production preview completed all 14 stages in 13 minutes 5 seconds, wrote one private draft, and published no website brief. Its learned, Nexus and ensemble archives matched on the 40 fixtures, the player universe and availability for 2,716 player-gameweeks over the evaluation horizon. The readiness verdict was `NOT READY` because current squad, bank and free transfers need verification. The existing client could not complete the authenticated read. The full `--private` deadline command can qualify with a fresh My Team state. The latest pre-deadline decision for each week controls eligibility. |
| R4 · News ablation | 0/12 qualifying gameweeks. Collection had two of the required three 24-hour bins for the open GW15 window. Restarting the local Ollama path recovered the extraction backlog and reached 21/21 linked articles at the check. GW16 is the first defined evaluation week. Hosted RSS collection is independent of extraction. The local Windows news task now starts the installed Ollama service when necessary and returns a failure code if the batch fails. The laptop must be available for extraction. |
| R5, V11 · Price observations | An ordinary production batch and the evening smoke capture on 9 December each stored 679 priced players. There were 0/6 qualifying deadline windows, no live weekly price archive and no matched evening/morning pair at the check. The next two-hour window is 04:30–06:30 Phoenix time on Saturday, 12 December. The local Windows price task runs every 20 minutes while the machine is awake and logged in. It captures independently of training, checks the official cutoff, records evening/morning evidence and attempts one shadow forecast in the deadline window. Its out-of-window run completed successfully. The hosted evidence workflow (`.github/workflows/evidence.yml`) runs the price capture at :17 and :47 each hour, so the window has four scheduled slots; GitHub can delay or drop scheduled runs, so the laptop task stays as the backup. Scheduled in-window capture and weekly outcome scoring still need real deadlines. |
| P2 · Competitive evidence | Production holds one sampled effective-ownership week and one week of aggregated rival data. The evening price collector now archives FPL's official overnight indications. The first production archive has 679 player records with observed progress, projection fields and lock status. A matched morning outcome is still pending. The coach ledger reached 60 observations across 20 clubs with no recorded changes. Its local collector uses the existing free coach API key. [Official FPL Price Change Predictor](https://www.premierleague.com/en/news/4680462) |

Run `python -m fpl_nexus.evaluate.evidence --json` for current counts and exclusions, and `python -m fpl_nexus.evaluate.evidence` for the scoreboard. The [deadline runbook](../README.md#deadline-readiness) has the local private command, shortened fallback, and independent price and news commands.

The current working tree passed 580 tests against isolated PostgreSQL, Ruff and the Git whitespace check. Actionlint passed for the new workflow. The production preview, collectors and archive queries above exercised the live warehouse separately.

### Predictive and optimization experiments

| Work | Evidence and next qualifying result |
| --- | --- |
| Joint starting XI and competition | A new shadow archive conditions the existing start probabilities on one goalkeeper and ten outfield starters per club. The first production archive holds 679 GW15 players. The FPL feed has 220 exact starters across 20 single-fixture sides in each of GW11–14. Those weeks establish label availability. The comparison uses the first ten new qualifying weeks, matches the same players against FPL's exact starts, requires at least ten fixture sides and 95% player-label coverage, and reports gameweek-paired Brier gain and uncertainty. Tactical positions, doubles and coach effects are outside this version. |
| Manager behavior and set pieces | Build on observed coach changes, contemporaneous squad availability and exact historical starts. The coach sample now spans more than one date, with too few changes to validate a manager-specific effect. Penalty and set-piece order snapshots only started in December. A credible role test needs role changes observed before a deadline and later opportunity or taker labels. |
| Learning-to-rank, decision-focused losses, position models, dynamic weighting, quantiles and uncertainty | Keep the current champion and the earlier failed experiments. A fresh shadow comparison needs immutable model versions and valid outcomes, with top-five and captaincy points alongside forecast calibration. A risk-aware optimizer comparison needs calibrated source-specific distributions over the same player weeks and the same decision inputs. Current paired decision and forecast counts are zero. |
| Adaptive horizon, contingent transfers, injuries and rotation | The published champion plans four weeks. The tested challenger and existing sensitivity analysis provide fixed-policy comparisons. A conditional planner needs later snapshots of the original state, information releases and prices so the value of waiting and legal recourse can be judged at the time of each decision. Preserve the earlier replay whose transfer opportunity-cost estimate changed sign across horizons. |
| Postponements, blank and double gameweeks, price-aware affordability | The forecast archives already record the known schedule at each cutoff. Compare dated schedule revisions and eligible price endpoint pairs before fitting scenario rates. Any modeled postponement or rescheduling remains hypothetical until the official schedule changes. Price-aware affordability needs enough observed price movements and verified selling prices to judge decisions. |
| Effective ownership, mini-league simulation and rank-aware strategy | Preserve the failed last-week EO estimate. A different hypothesis should compare frozen inputs such as transfer and captaincy signals on genuinely new cohorts. Mini-league simulations and rank gain require repeated paired pre-deadline probabilities and post-deadline observations. |

### Follow-up, 9 December (evening)

- **V2, why GW15 has 0/10 odds.** Not a collection failure this week: football-data.co.uk's `fixtures.csv` (updated around Tuesday and Friday midday UK) had no Premier League rows for GW15 on Tuesday 8 December. The earlier weeks were different: GW12 and GW13 were missed because nothing downloaded between publication and the deadline, and GW14's Friday 11:00 deadline came before that source's Friday update, so it could never be observed. All 280 archived 2026-27 rows are therefore `inferred`, and strict selection rightly ignores them. Fix: `python -m fpl_nexus.ingest.odds --current --alert` now runs hourly in the evidence workflow and in the deadline pipeline. It reports `notice` (not yet published), `warning` (within 24 hours, or rows without full odds) and fails only when the source lists a fixture whose observation was not stored. A test pins the deadline stage to this source, since strict selection reads no other. The Odds API free tier (500 credits a month) is a permitted alternative but needs an account and key; its collector is not wired in. The statistical fallback is unchanged.
- **P3, alerts.** `python -m fpl_nexus.evaluate.evidence --alert` fails the hosted job when a time-critical observation is missing: a passed price window without a batch, no start-chance archive for the open week, or effective ownership not sampled eight hours after a deadline. It warns on a missing news window or when the deadline is under three hours away without a READY or CHECK FIRST decision run. Effective ownership is now sampled by the hosted news job.
- **V7, approved 9 December.** A fresh full backup was taken and restored into a scratch database with identical counts for every personal table, then dropped. The schema now closes the nine personal tables (squad, picks, history, suggestions, leagues, standings, rival EO, briefs, decision scores) to the anon key and opens them only to a signed-in Supabase Auth user listed in `private_owners`; football tables stay public. Tests apply it twice against Supabase-like roles and check that the owner reads the rows while anon and other signed-in users read none. The website sign-in (password, free Auth tier) is written and tested but not deployed, and the policies are not applied to production: both wait for the owner's account, so the owner cannot be locked out. A rollback script recreating the previous read policies is kept locally.

### Follow-up, 10 December

- **P0, evidence windows (34b51a7).** The price window used to read "missing" the moment it opened, and alerts looked only at the open gameweek, so a window missed before a deadline disappeared once the next gameweek opened. Every time-critical observation now has a window tied to its own deadline: price batch, price forecast, start chances, news collection, news extraction, the deadline decision run, effective ownership, and last week's price outcome. Each window is pending, collecting, complete or missed. Deadlines closed in the last 36 hours are evaluated alongside the open one. Observations must match the current deadline, so a rescheduled deadline re-opens its windows. A miss fails the hourly job for three hours (a few emails, not 24), then stays a notice for a day. A missing decision run is an error three hours before the deadline. There are 14 tests, one per timing case.
- **P0, hosted collectors in production.** Manual dispatch (run 48469942981) succeeded in all four jobs. The gate read the right deadline. Prices and overnight correctly declined outside their windows. Odds stored nothing new because nothing was published. The effective-ownership step was idempotent ("already recorded"). News stored one sweep, correctly timestamped. The alert check passed. The price job now installs nothing outside its window. **GitHub's scheduler is the weak point:** this repository's "every two hours" ingest fires about twice a day, the 05:30 training starts 11-14 hours late, and the evidence workflow had no scheduled run in its first 6.5 hours. Dispatched runs start within seconds. Free, reliable triggers: Supabase `pg_cron` + `pg_net` (available, not enabled) calling the dispatch API with a fine-grained token the owner stores in Supabase Vault, or an external free cron service. Until then the laptop task (every 20 minutes, verified running) is the dependable collector for the Saturday price window.
- **P1, joint starting XI.** v1 gives FPL-confirmed absences start chances: the start model is news-free by design (it is the news ablation's baseline, so it stays unchanged), and v1 conditions every listed player. In the GW15 archive six suspended players kept 0.47-0.96 and ten injured players with a 0% FPL chance kept up to 0.39. Separately, v1 clips zero to 1e-8, so on a side short of available players the quota pushes probability onto absent ones (9 fit plus 3 out gives each absent player 1/3). v1 is kept unchanged as the first challenger. **v2 (`joint-xi-available-v2`), rule frozen here before any result:** confirmed absences (chance 0, or status s/u/n) are fixed at zero; only the others are conditioned; a short side is left unconditioned. Judged on the first 10 qualifying weeks (v1's eligibility) against the start model with the same absences masked, so it is credited only for the conditioning. Promote only if the mean paired Brier gain is positive with a paired 95% interval above zero, log loss is not worse, and 10-bin calibration error is not worse by more than 0.005. Exact-XI hit rate and the masking effect are reported, not judged. Expected minutes are outside this model. Summing to eleven is not a criterion.
- **P1, The Odds API (not activated; needs the owner's free key).** Official terms (updated 31 August 2026) permit storing the data indefinitely, using it to train models and displaying derived values; they forbid redistributing it as a data feed. Cost is 1 credit per market per region on the odds endpoint; empty responses and the events list are free; the free tier is 500 credits a month. `h2h` with the UK region costs 1 credit per call; `totals` is documented as mainly US. Market-level `last_update` gives observation times. A plan of four `h2h` polls per gameweek (about 48, 24, 6 and 2 hours before the deadline, after a free events check) uses about 20-40 credits a month. The collector drafted by the earlier session is not wired in or committed: it needs tests, its own source in strict selection with the same timing rules, and fixture mapping checks.
- **Supabase usage.** The dashboard reports the organization over its free quota in the previous billing cycle (restriction from 6 January 2027 if it continues). The database is 81 MB of 500 MB, so the likely metric is egress: training, backtests and ledgers each read the 45 MB stats table. Heavy research reads now use a local restore of the verified backup instead of production.
- **V7, privacy cutover applied (10 December, 05:32 UTC).** Pre-flight: no view or function reads the personal tables; no other session was active. A fresh custom dump of the nine personal tables was taken outside the repository, checksummed and restored into a scratch database with row counts identical to production. One transaction then applied the schema, registered the owner's account and checked, inside the transaction against Supabase's real roles, that the anon key and an unregistered signed-in user read 0 rows from every personal table while the owner reads all of them and public football tables stay readable; it committed only after a rolled-back dry run showed the same. From outside, the REST API with the public key returns 0 rows for all nine tables and for `private_owners`. The website (merged 9d4a476, headers d98c10a) sends every signed-out request to `/login`, marks every gated response `private, no-store`, and its browser bundles contain no key of any kind (all Supabase calls are server-side). Still to verify by the owner: sign-in, session refresh and sign-out on a laptop and a phone. A rollback script that restores the previous anon read policies is kept locally and was tested on the isolated database.

### Follow-up, 11 December

- **Supabase egress (52229f9).** The usage page shows 8.56 GB of the free 5 GB egress used in the cycle from 28 November to 28 December, 97% of it through the shared pooler, with peaks of about 3.9 GB on 6 December and 1.6 GB on 9 December (backtests, retraining and replays run that day). `pg_stat_statements` points at the full player-history loads: the Nexus row loader returned 32.9 million rows over 231 calls, and the season feature loader 20.9 million over 1,207 calls (older versions of it 12.6 million more). Supabase's Free plan is never billed for egress; an organization still over quota after its grace period has API requests answered with 402 until the quota refills at the next cycle. The fix: `db.cache` asks the database for a fingerprint of a query's rows (row count and an MD5 of every row's text, one row over the network) and reuses a stored copy only when it matches; the fingerprint stored with a copy is computed from exactly the rows downloaded. The Nexus row loader now reads one season at a time, so finished seasons stay cached; the season feature loader and ban detection share the cache. On a local restore, all six seasons came back identical, cached and uncached. The training workflow keeps the copies in the Actions cache, and only public football tables go through it.
- **The Odds API, activated as its own source (ae4a0a6).** One call covering UK and EU books, with the 1X2 and goals markets, costs 4 credits. UK books alone quoted the 2.5-goals line for few fixtures (none for MCI v CHE); with EU books every GW15 fixture had both markets (2 to 18 books on the goals line, 41 to 43 on 1X2). Each market is the median across the books quoting it, using only quotes updated before the read. Rows are stored under source `the-odds-api` with the read time and feed hash; the stored URL carries no key. The champion's match model still reads only football-data: switching or falling back would change a model input and needs a fixed rule comparing the two sources on the same fixtures first. Calls happen only in the 30 hours before a deadline, at most every 6 hours in the hosted job and every 2 in the deadline pipeline, about 32 credits a gameweek. The feed may not be redistributed, so tests use synthetic data.
- **Reliable hosted triggers (d7655fe).** Supabase `pg_cron` runs `fpl_ops.tick()` every five minutes. When a job is due, it asks GitHub to dispatch that one job of the evidence workflow: prices only inside the deadline window, the hourly odds, EO and alerts job, news three times a day, and overnight prices twice. The GitHub token and repository path are read from Vault at call time. `fpl_ops` is not exposed by the data API, and API roles cannot execute it (checked in production). The first live request (11 December 07:19 UTC) got 204 from GitHub, and the hourly job started one second later and succeeded, with the other jobs skipped. The workflow's own cron lines stay as a fallback.
- **V7 reversed at the owner's request (11 December, about 20:00 UTC).** The owner asked for the website sign-in to be removed. The website has no server-only key, so the nine personal tables are again readable with the public key, as before 9 December; `private_owners` is kept, with no policy, so the cutover can be re-applied from git history. Applied in one transaction that checked, before committing, that each of the nine tables has exactly one read policy covering anon and that `private_owners` has none; from outside, the REST API with the public key now reads the personal tables and 0 rows from `private_owners`. The website's sign-in page, request gate and sign-out button are removed, along with the `@supabase/ssr` dependency. `tests/test_site_tables.py` replaces the owner-only tests.
