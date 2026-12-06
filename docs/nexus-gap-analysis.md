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
| Champion model | `learned-hgb-v3`: gradient boosting over 40 features, held-out gate, daily retraining | Historically validated, **promoted** | `advisor/learned.py`, `train.yml` |
| Match model | `match-poisson-odds-v1`: Poisson attack and defence, time decay, promoted clubs, odds blend 0.75 | Historically validated (2025-26 held out) | `models/match.py` |
| Player model | `nexus-components-v1`: minutes classes, goal and assist shares, clean sheets, saves, defensive contribution, bonus, cards; FPL scoring by season | Historically validated as forecasts; in shadow | `models/components.py`, `models/nexus.py`, `models/scoring.py` |
| Ensemble | `nexus-ensemble-v1`: boosted trees over learned features plus Nexus components | Backtested; fails the top-five test by 0.002 with odds; in shadow | `models/ensemble.py` |
| Simulation | 10,000 correlated gameweeks, BPS bonus with FPL's tie rule, blank and haul chances, captaincy odds | Historically validated (80% interval coverage); in shadow | `simulate/` |
| Optimization (champion) | MILP squad plans over 4 weeks: transfers, Wildcard, captain, bench, club and budget rules | Tested, **promoted** | `advisor/optimizer.py` |
| Optimization (challenger) | 1-6 week plans, banked transfers, all four chips, hits, safe/balanced/aggressive modes, legality replay | Tested; not replayed over a season; in shadow | `optimize/` |
| Evaluation | Deadline-by-deadline backtest with season replays and a pre-registered promotion rule | Tested | `evaluate/backtest.py` |
| LLM | Codex (ChatGPT) team-news scout: schema-checked, sourced, can only lower availability | Tested, used manually | `advisor/news.py` |
| Advice | Rules checks, evidence check, ban risk, dossier, elite benchmark, differential strategy | Tested, promoted | `advisor/` |
| Web | 17 pages including Nexus outlook, matches and accuracy | Tested (66 web tests) | `web/` |
| Ops | GitHub Actions ingest, train and checks; Docker; Supabase; Vercel; Grafana | In production | `.github/workflows/`, `Dockerfile` |

## 2. Partly implemented

| Capability | What exists | What is missing |
| --- | --- | --- |
| Starting XI prediction | Minutes classes 0, 1-59 and 60+ | A real start label model: start, substitute appearance and no appearance; minutes given a start (backlog A3) |
| Team news in models | FPL availability flags; the Codex scout lowers availability by rule | Stored history of news; calibrated adjustments; ablation (A1 started the history) |
| Penalty and set-piece duties | FPL publishes the current order; snapshots began on 6 Dec 2026 | Deadline-safe history before 6 Dec; any model use (needs history to validate) |
| Explainability | Champion SHAP and Nexus parts per player; global importance; disagreement in the brief | SHAP for the shadow ensemble |
| Decision ledger | `advisor_suggestions` stores each saved suggestion; the ledger stores forecasts | One record per deadline holding forecasts, the plan, rejected options, the user's actual moves and the result |
| Experiment tracking | JSON reports per run, results recorded in the roadmap | A single append-only experiment log |
| Monitoring | Freshness check in the advisor; ledger scoring by command | Automatic scoring, drift and disagreement alerts |
| Mini-league and rank | League standings, top-50 benchmark | Effective ownership, rival simulation, rank-gain odds |

## 3. Missing

- **Full football calendar:** Champions League, Europa League, Conference League, FA Cup and EFL Cup fixtures and minutes. See section 8 for the data blocker.
- **News knowledge base and retrieval:** RSS collection, embeddings, structured extraction and `ask` with citations (backlog B1-B3).
- **Agent workflow:** a supervisor running freshness, odds, forecasts, news, the plan and verification into one gameweek brief (backlog B4).
- **Consolidated decision page** on the website (backlog C1).
- **Manager DNA and football roles:** these need lineup and position data that the free FPL API does not give (formation, tactical position).
- **Decision-level replay of the phase 4 optimizer with chips and hits** (backlog D1).
- **Effective ownership and rank simulation** (backlog D3).
- **Price-change prediction** and adaptive (scenario-tree) planning.

## 4. Bugs and weaknesses found

| Weakness | Evidence | Severity | Status |
| --- | --- | --- | --- |
| Elite players under-forecast when they play | £10m+ who played 60+ in 2025-26: actual 5.74; learned 4.69, Nexus 5.17, ensemble 4.90 | High: captaincy and premium transfers | Two component fixes rejected; odds lifted the top-five return; still open |
| The top-five ranking is weaker than the champion's in 2025-26 | Ensemble 4.39 against 4.54 (with odds) | High: blocks promotion | Open; the live ledger decides |
| 60+ minutes is treated as "starter" | Classifier classes are 0, 1-59 and 60+ | Medium | Backlog A3 |
| Hauls under-predicted about 6% | 465 against 497 in 2025-26 (simulation) | Medium | Open |
| Bonus leans to goalkeepers and defenders | +20-34% in 2024-25 validation | Medium | Open |
| Clean sheets 17% low this season | Goals fell short of xG league-wide | Low-medium | Odds partly correct it; recheck |
| Suspension weeks read as lost minutes | Fixed by hand with `local/run_cf.py` | Medium | Backlog A4 (`features.py` should skip ban weeks) |
| Archive FPL xP leaks results | Correlation 0.60-0.66 with the same week | Was high; fixed | Dropped as a baseline (Phase 5) |
| Codex default model changed silently | Default became gpt-6.2-sol | Low | Fixed: `FPL_CODEX_MODEL`, default gpt-6.2-astra |
| Scheduled ingest runs every 6-24 hours, not every 2 | GitHub throttles scheduled runs | Medium before deadlines | Ingest by hand before advice; the training workflow refreshes odds |
| 2025-26 shaped some design choices | Both models' features chosen with it known | Methodological | Treated as development evidence; ledger is the clean test |
| Replays have no chips, hits or news | By design (phase 5) | Medium | Backlog D1 |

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
| A3 | Start / substitute / no-appearance model | – | Lower multiclass log loss and Brier than the current classifier on 2022-25, then on 2025-26 held out | Planned (tonight) |
| A4 | Skip known suspension weeks in `features.py` | A1 for future weeks | Retrain gate passes; a served ban no longer lowers the next forecast without manual row drops | Planned |
| B1 | News collector (RSS, FPL news) | A1 | Items stored with URL, publication and retrieval time; duplicates merged | Tested (`news/collect.py`) |
| B2 | Local LLM extraction (Ollama) | B1 | Schema-valid output; names matched to FPL ids; instructions inside articles ignored (test) | Tested (`news/extract.py`) |
| B3 | Retrieval and `ask` with citations | B1, B2 | Every answer cites stored items; says "no evidence" when there is none | Tested (`news/retrieve.py`) |
| B4 | Decision pipeline and gameweek brief | A2, B3 | Runs end to end; fails safe per step; legality verified | Tested (`agents/brief.py`, `docs/decision-engine.md`) |
| C1 | Website: decision, odds, news and minutes pages | B4 | Pages show only stored data, with shadow labels | Planned (tonight) |
| C2 | Explainability (permutation importance, component breakdown) | – | Published per model version | Tested (`evaluate/explain.py`: TreeSHAP for the champion, Nexus parts; on the website) |
| D1 | Season replay of the phase 4 optimizer with chips and hits | – | Same promotion rule; about 3 minutes per deadline, so run overnight | Planned |
| D2 | News ablation | B1-B2 and 10+ gameweeks of history | Start-probability Brier improves with news | Blocked on data history |
| D3 | Effective ownership and rank odds | Elite samples | EO estimate within 5 points of the top-10k sample | Planned |
| D4 | Calendar and congestion features | football-data.org key | Minutes log loss improves | Blocked on a free key |
| D5 | Haul and bonus calibration fixes | – | Haul count within 3%; bonus by position within 10% | Planned |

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
