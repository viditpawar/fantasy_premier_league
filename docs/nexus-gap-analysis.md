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
| Data | Transfer flow: FPL's running transfer totals for the ~150 biggest movers at every ingest (for a future price-change model) | Implemented; collecting since 6 Dec 2026 | `ingest/snapshots.py`, `player_transfer_flow` |
| Minutes | Club rotation profiles: XI changes, players used, early substitutions, substitutes per match | Tested; descriptive, on `/nexus/minutes` | `models/rotation.py`, `club_rotation` |
| Analysis | Similar players (k-means groups, five nearest neighbours) and unusual finishing (players and clubs, Poisson tails) | Similarity historically checked (beats price neighbours in 2023-26); reports only, on `/nexus/profiles` | `models/profiles.py`, `player_profiles`, `club_finishing` |
| Champion model | `learned-hgb-v3`: gradient boosting over 40 features, held-out gate, daily retraining | Historically validated, **promoted** | `advisor/learned.py`, `train.yml` |
| Match model | `match-poisson-odds-v1`: Poisson attack and defence, time decay, promoted clubs, odds blend 0.75 | Historically validated (2025-26 held out) | `models/match.py` |
| Player model | `nexus-components-v1`: minutes classes, goal and assist shares, clean sheets, saves, defensive contribution, bonus, cards; FPL scoring by season | Historically validated as forecasts; in shadow | `models/components.py`, `models/nexus.py`, `models/scoring.py` |
| Ensemble | `nexus-ensemble-v1`: boosted trees over learned features plus Nexus components | Backtested; fails the top-five test by 0.002 with odds; in shadow | `models/ensemble.py` |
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
