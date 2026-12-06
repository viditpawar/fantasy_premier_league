# FPL Nexus roadmap

FPL Nexus rebuilds this project around one principle: **ML predicts, LLMs research and
interpret, optimization selects, and agents coordinate.** The architecture follows the
FPL Nexus blueprint, with one hard constraint: **no paid services.**

## Approach

- **Evolve this repository** rather than start again. The data ingestion, FPL rules
  checks, squad optimizer and web app are tested and already match the blueprint; the
  prediction engine is what gets rebuilt.
- **Run Nexus in shadow first.** The current model (`learned-hgb-v3`) keeps advising
  until Nexus beats it in a deadline-by-deadline backtest (Phase 5). Nothing ships on
  a narrative.
- **Move existing modules only when their layer is rebuilt**, so the weekly advice
  workflow never breaks mid-season.

## Why the current model is being replaced

| Weakness | Evidence |
| --- | --- |
| Small edge | Top-five picks beat a plain recent-form ranking by +0.50 points per pick on 2025-26 and +0.22 this season, with an interval that includes zero. |
| One number from past points | No playing-time model, no team-goals model, no clean-sheet probabilities. |
| Missing scoring data | Defensive contributions (scored since 2025-26) were never stored. |
| No correlation | Teammates are scored independently. In GW14, five starters depended on two shock results. |
| No accuracy record | Each training run overwrote the last, so past forecasts could not be scored. |

## Free stack

| Blueprint | Free choice |
| --- | --- |
| S3, Lambda/ECS, EventBridge, Airflow | Local Parquet and GitHub Actions (free on public repositories) |
| PostgreSQL + pgvector | Supabase free tier: 500 MB, pgvector included (55 MB used in December 2026) |
| OpenAI API | Codex CLI on an existing ChatGPT plan (live web search), with Ollama locally as a backup |
| XGBoost/LightGBM, OR-Tools/HiGHS, LangGraph, MLflow | Open-source libraries, run locally or in Actions |
| Streamlit | The existing Next.js app (Vercel hobby tier) |
| Terraform, Kubernetes, Redis, CloudWatch | Not needed for one user |

Known free-tier limits: Supabase pauses a project after a week without activity (the
scheduled ingest prevents this), and GitHub delays scheduled workflows by hours at
busy times, so advice always starts with a manual ingest.

## Package layout

```text
src/fpl_nexus/
  api/, ingest/, db/   Data engineering: FPL API, archive backfill, warehouse schema
  evaluate/            Prediction ledger, scoring, season backtest (phase 5)
  models/              (Phase 1-2) match model, player component models, scoring engine
  simulate/            (Phase 3) Monte Carlo
  optimize/            (Phase 4) multi-week transfer, chip and lineup plans
  agents/              (Phase 6) news, RAG and the agent workflow
  advisor/             The current decision pipeline; its modules move into the
                       layers above as each layer is rebuilt
web/                   Dashboard (Next.js)
```

## Phases

| Phase | Deliverable | Done when |
| --- | --- | --- |
| **0. Foundation** | Rename; ingest defensive contributions, starts and expected goals conceded; prediction ledger; per-match exposure beside every lineup | Done in December 2026 (see below) |
| **1. Match model** | Team attack and defence ratings from goals and xG, time-decayed; expected goals for and against, win/draw/loss and clean-sheet probabilities per fixture | Done in December 2026 (see below) |
| **2. Player models + scoring engine** | Start/sub/no-show probabilities, expected minutes, goal and assist shares, defensive contributions, saves, bonus, cards; a configurable 2026-27 scoring engine combines them into expected points | Done in December 2026 (see below) |
| **3. Simulation** | 10,000 correlated gameweeks: each player's points distribution, blank and haul chances, captaincy odds, fixture-stacking risk | Done in December 2026 (see below) |
| **4. Optimizer upgrade** | 1-6 week plans on simulated outcomes, banked transfers, chips, safe/balanced/aggressive modes. Reuses the current rules checks and tests | Done in December 2026 (see below) |
| **5. Backtest and switch** | Replay 2025-26 and this season deadline by deadline. Nexus vs `learned-hgb-v3`, recent form, and FPL's own expected points | Nexus takes over only if it wins |
| **6. News and agents** | Team news from FPL, RSS and Codex web search; local embeddings in pgvector; news, injury, rotation, captaincy, transfer and verification agents with a supervisor | Ablation shows news improves start-probability calibration |
| **7. Dashboard** | Points ranges, captaincy odds, fixture stacking, model performance (predicted vs real) | Reads only published, gated data |

## Phase 0 status (December 2026)

- Package renamed to `fpl_nexus`; the web app is branded FPL Nexus. The backup file
  format id and calendar event ids keep their old values for compatibility.
- `player_gameweek_stats` now stores starts, expected goals conceded, defensive
  contribution, clearances/blocks/interceptions, recoveries and tackles (live ingest
  and archive), plus the archive's FPL expected points. Phase 5 found that the archive
  recorded those after each gameweek, so they include its result and are not a fair
  baseline.
- The **prediction ledger** (`ledger_runs`, `ledger_predictions`) keeps the last
  pre-deadline forecast per source: `learned` (recorded even when its gate fails) and
  `fpl-ep` (FPL's `ep_next`, captured by each live ingest). Score a gameweek with
  `python -m fpl_nexus.evaluate.ledger --gameweek 15`; a `form-5` baseline is added
  automatically. The ledger starts with GW15: GW14's forecast was overwritten before
  the ledger existed.
- Every lineup the advisor shows includes `fixture_exposure` and warns when three or
  more starters depend on one match.

## Phase 1 status (December 2026)

- `fpl_nexus.models.match` (`match-poisson-v1`): Poisson attack/defence ratings by
  stable club code, ridge-penalised, with a home term and a promoted-club term.
  Settings chosen on 2022-23 to 2024-25 by goals log loss: 120-day half-life, target
  75% xG and 25% goals, alpha 0.03. Goals-only settings ranked last.
- Held out on 2025-26 (380 matches), against the league average: goals log loss
  1.449 vs 1.474, result log loss 1.040 vs 1.084, clean-sheet Brier 0.183 vs 0.190,
  all with 95% gameweek-bootstrap intervals below zero. Current season GW1-14: better
  on every measure; the clean-sheet interval still includes zero. Clean-sheet chances
  are well calibrated (predicted 0.25 observed 0.24; predicted 0.34 observed 0.355).
- Forecasts are recorded per deadline in `match_forecasts` by the training workflow
  (shadow only) and scored with `python -m fpl_nexus.models.match score --gameweek N`.
- Data fix found on the way: the 2022-23 archive held 0 instead of unknown for
  expected stats and starts in GW1-15, before FPL published them. The archive
  import now marks a stat unknown in any gameweek where it totals zero across
  every player, and 2022-23 was re-imported.
- Possible next benchmark: closing bookmaker odds (free historical CSVs from
  football-data.co.uk) as a stronger baseline than the league average, and as a
  possible input.

## Phase 2 status (December 2026)

- `fpl_nexus.models.scoring`: FPL rules by season (2025-26 on: goalkeeper goals 10,
  defensive contribution 2 points at 10 for defenders and 12 for others). It reproduces
  FPL's `total_points` for 100% of single-match rows from 2021-22 to this season.
- `fpl_nexus.models.players`: one row per player and gameweek with club, kickoff and
  team totals, plus history features at any time (decayed sums, recent minutes and
  starts), counting a match only from kickoff plus three hours.
- `fpl_nexus.models.components`: estimators for minutes (0 / 1-59 / 60+ classifier),
  goal and assist shares, clean sheets, goals conceded, saves, defensive contribution,
  bonus and cards. Rates are shrunk towards position averages known at the deadline.
  Goal and assist shares use a price-based prior, reset to the actual average, and are
  converted from xG/xA to FPL goals and assists by position (forwards finish above
  their xG, defenders below; FPL credits assists that xA misses). Each club's shares
  are then scaled per match so its players' expected goals add up to the share of
  club goals that players score (phase 3 needed this; checked on 2022-23 to 2024-25).
- `fpl_nexus.models.nexus` (`nexus-components-v1`): expected points per fixture with the
  match model's walk-forward rates, an evaluation against `learned-hgb-v3`, and live
  forecasts recorded in the ledger as `nexus` (daily in the training workflow).
- Settings: shrinkage strengths 10 (shares) and 20 (per-90 rates), tuned on 2022-23 to
  2024-25 by deviance given actual minutes. History half-life 180 days, 75% xG.
  Defensive dispersion is not tuned: that data exists only from 2025-26.
- Calibration, 2025-26 held out (predicted vs actual totals): goals 996 vs 975,
  assists 906 vs 916, clean sheets 2,147 vs 2,185, defensive hits 1,321 vs 1,382, save
  points 463 vs 439, bonus 2,444 vs 2,346, all points 33,430 vs 33,442. Minutes log
  loss 0.448 against 0.575 for recent-appearance shares. Points by predicted band
  track actual from 0 to 5 points.
- Head-to-head on identical examples: level with `learned-hgb-v3` (2025-26 MAE 0.967
  vs 0.976, top-five 4.32 vs 4.37 points per pick; this season 1.161 vs 1.162 and
  4.46 vs 4.44). Both intervals for the top-five difference span zero. Nexus does not
  advise yet.
- Known gaps: this season's clean sheets are 17% under-predicted (fewer goals than xG,
  a match-model effect). Bonus is about 4% high, and nothing yet varies it with the
  fixture. Minutes ignore news until phase 6; availability is applied when scoring,
  as for the learned model.

## Phase 3 status (December 2026)

- `fpl_nexus.simulate` (`nexus-sim-v1`): `engine` simulates every match jointly from the
  phase 2 inputs; `bps` fits the BPS amounts per event at each deadline (least squares,
  last year, by position) and each player's own BPS rate; `report` has the calibration
  backtest and the live `squad` and `top` views.
- Design choices, each found by checking simulated means against phase 2:
  - Lineups use ordered systematic sampling. Independent draws put 7 to 16 players
    on the pitch; now every player keeps his three minute chances and about eleven
    start.
  - Goals go by share × minutes played, timed inside the scorer's spell. Weights by
    instant on-pitch status overflowed because 60+ starters and late substitutes
    overlap.
  - Each club's shares are scaled per match (`components.club_weights`). Its goal
    shares had added up to anywhere from 0.76 to 1.16 of its goals.
  - Bonus follows FPL's tie rule: ties make 6.36 bonus points per match on average,
    not 6.
- Calibration (players likely to play), 2025-26 held out / this season: 80.5% / 80.0%
  of actual points inside the 10-90% range; blank Brier 0.202 / 0.204 against 0.225
  for the base rate, calibrated in every band; haul Brier 0.040 / 0.039 against
  0.042 / 0.040. A club's actual points total varies 0.99 / 1.16 times as much as
  simulated, and about 2.1 / 2.5 times as much as if players were independent.
- Per player, simulated means agree with phase 2 within a few tenths (GW15: Haaland
  5.50 vs 5.59, B.Fernandes 5.80 vs 5.79).
- Known gaps: hauls are about 6% under-predicted (465 vs 497 in 2025-26), mostly in the
  top band. Bonus leans towards goalkeepers and defenders (2024-25 validation: +20-34%)
  and away from forwards; probably because a club's BPS moves together in a match,
  which the independent noise ignores.
- Use of the held-out season: the per-position xG-to-FPL scale (phase 2) was suggested
  by 2025-26 results and adopted only after it also improved 2022-23 to 2024-25. The BPS
  shrinkage check used 2024-25. The tie rule and club scaling follow from FPL's rules and
  internal consistency, not from tuning.

## Phase 4 status (December 2026)

- `fpl_nexus.optimize` (`nexus-plan-v1`) has five modules:
  - `problem` collects the start state from the advisor's state file, the candidate pool, and each candidate's phase 2 expected points and phase 3 draws for every week;
  - `solver` runs one mixed-integer program over the horizon (SciPy's HiGHS);
  - `legal` replays a plan by FPL's rules;
  - `rescore` scores a plan on the simulated draws;
  - `plan` is the command line.
- The integer program has, per week:
  - kept squad, purchases and sales;
  - a separate playing squad, allowed to differ only on a Free Hit;
  - XI and captain;
  - Triple Captain and Bench Boost terms;
  - bank, banked free transfers and hits.

  Two rules come from the Premier League's 2024-25 guidance: up to five free transfers bank, and a Wildcard or Free Hit keeps them without adding one. The squad limits are the advisor's constants (`advisor.optimizer`, `advisor.rules`).
- Objective settings:
  - later weeks are weighted 0.9 per week;
  - each purchase must clear 0.5 points (the advisor's retain bonus);
  - each free transfer still banked after the horizon is worth 1 point;
  - the bench counts at 0.1.
- A chip is chosen automatically only when the horizon reaches the end of its window, so the plan sees every week the chip could be saved for. Otherwise it is played only where pinned.
- Modes:
  - *safe*: mean − 0.3 × spread, at most 3 starters per match, ranked by the 10th percentile;
  - *balanced*: the mean, ranked by the mean;
  - *aggressive*: mean + 0.3 × spread, ranked by the 90th percentile.

  All plans are simulated on the same draws, so a gain over `roll` is measured to about ±1.3 points over six weeks.
- The legality check shares only the rule constants with the solver. It replays:
  - moves, prices and the bank;
  - free transfers and hits;
  - chip windows and single use;
  - the club limit;
  - the Free Hit budget and its revert;
  - the XI, through the advisor's `validate_lineup`.

  Tests break plans on purpose in nine ways, and the check catches each one.
- Simulated scoring keeps the XI, bench order and armbands fixed before the deadline:
  - bench players come on in order when the formation stays legal;
  - the keeper is replaced only by the reserve keeper;
  - the vice takes the armband, and a Triple Captain, when the captain does not play.
- With the differential strategy, ownership tilts only which players are bought. The XI and captain are re-picked on the forecasts alone (the advisor's rule).
- First live run, GW15-20, about 100 candidates: about 20 seconds per solve, seven solves, every plan legal.
- **Main finding, for phase 2:** Nexus under-forecasts Haaland.
  - 2025-26: 5.0 a match forecast against 6.3 actual;
  - 2026-27: 4.9 against 6.9;
  - GW15-20 total: 30.7, against 34.7 from `learned-hgb-v3`.

  The £11m+ band as a whole is calibrated (actual/predicted 1.0 and 1.1), so this is one elite finisher shrunk too far, not a price bias. The plans sell him for that reason. Fix it in phase 2, for example with lighter shrinkage of shares for long, consistent records, or more weight on goals than xG for proven finishers. Check the fix on 2022-23 to 2024-25 before phase 5.
- Known limits:
  - prices stay fixed over the horizon;
  - a player sold from the starting squad is not bought back within it (it keeps the selling-price bookkeeping exact);
  - form is fixed at the deadline for later weeks;
  - availability uses FPL's flag for every week unless the news gives a return date (the advisor's rule);
  - modes judge absolute points, not rank against the field.


## Haaland follow-up and the website (December 2026)

- **Bonus prior (kept).** Bonus per 90 now shrinks towards a price-based rate for the position instead of the flat position average (`components.Settings.bonus_prior = "price"`). Chosen on 2023-24 and 2024-25: lower bonus deviance and error, and the top 1% of forecasts no longer run about 0.9 points low. Head-to-head after the change: 2025-26 error 0.966 (was 0.967), this season 1.159 (was 1.161); top-five picks unchanged within noise.
- **Haaland, partly fixed.** His GW15 forecast rose from 5.59 to 5.80 (`learned-hgb-v3`: 6.28). Given his minutes, the forecast still sits 15-20% below his expected goals in 2025-26 and this season. The causes are Manchester City's team rate (1.75 a match against 1.84 expected and 2.06 actual goals) and the per-match club scaling, which trims every City share by about 12%. Tested and dropped, because none improved accuracy:
  - precision-weighted club scaling (moves the least-evidenced shares most);
  - scaling only the prior part of each share;
  - a price-based BPS rate in the simulator (his simulated bonus, 0.8 a match, is driven by simulated goals).

  So the phase 4 plans may still sell him. Treat that as a known model gap, not a signal.
- **Website.** Rebuilt in the FPL Nexus identity: a Premier League-inspired palette (purple, magenta, cyan, volt green), Outfit display type, dark by default, and a new N-node mark. New pages: `/nexus` (projections, ranges, haul and blank chances against the current model and FPL's forecast), `/nexus/matches` (match model) and `/nexus/accuracy` (ledger scoreboard). New public table `nexus_outlook`, filled by `python -m fpl_nexus.simulate publish` in the training workflow. Chart colours were checked for colour-blind separation and contrast in both themes.

## Phase 5 plan (fixed on 6 December 2026, before the first run)

Replayed seasons: 2025-26 (all 38 gameweeks) and this season (every finished gameweek). Every source forecasts each gameweek from what was known at its deadline:

| Source | Forecast |
| --- | --- |
| `nexus` | `nexus-components-v1` as deployed; minutes classifier refitted before every gameweek, match model fitted at each deadline |
| `learned` | `learned-hgb-v3` refitted before every gameweek on earlier seasons plus the season's finished weeks; configuration chosen as in live training, from seasons before the replayed one |
| `blend` | the mean of `nexus` and `learned` (no tuned weight) |
| `form` | points per match over the last five gameweeks (last season's average before a player's first match) |
| `season` | points per match so far this season: the highest scorers |
| `fpl` | FPL's own expected points, in the 11 gameweeks of 2025-26 the archive recorded them. **Dropped after the first run:** the archive recorded them after each gameweek (see the phase 5 status) |

Tests (`python -m fpl_nexus.evaluate.backtest`):

- **Forecasts:** average error, error for regular starters, top five per position (the learned gate's pool and method), rank correlation per gameweek, captaincy (actual points of each source's top pick among regular starters), and the 60-minute chance where a source gives one (Brier score, calibration).
- **Decisions:** each source plays each season through one identical rule: the advisor's squad optimizer (`advisor.optimizer.solve_squad`, its retain bonus, pool and club limit), a £100m squad at GW1, then one free transfer a week, banking up to five, no hits and no chips. The XI, captain and vice follow the source's forecast; points are actual, with automatic substitutions and selling prices by FPL's rules. The same squad kept all season, with no transfers, is the transfer baseline.

**Promotion rule.** `nexus` or `blend` replaces `learned-hgb-v3` in the advisor only if, over the replayed seasons, all three hold:

1. its season replays score more points in total than the learned model's;
2. its top five per position return at least as many points, pooled over both seasons;
3. its average error is no more than 0.01 worse than the learned model's in either season.

If both qualify, the one with more replay points wins. Otherwise `learned-hgb-v3` keeps advising, and the ledger keeps scoring every source live. The other measures are reported but decide nothing. A replay is one path through a season, so its total is noisy: the report gives an approximate interval from resampling gameweeks.

## Phase 5 status (6 December 2026)

**Result: no switch.** `learned-hgb-v3` keeps advising. Nexus stays in shadow, and the ledger keeps scoring every source live. Run in 17 minutes; a rerun from the cached forecasts takes about 75 seconds.

| 2025-26 (38 gameweeks) | Average error | Top five | Rank correlation | Captain | Replay | No transfers |
| --- | --- | --- | --- | --- | --- | --- |
| `nexus` | **0.966** | 4.29 | **0.303** | 5.46 | 2,090 | 1,352 |
| `learned` | 0.977 | **4.54** | 0.274 | **6.30** | 2,038 | 1,770 |
| `blend` | 0.969 | 4.44 | 0.300 | 6.19 | **2,103** | 1,390 |
| form | 1.045 | 3.88 | 0.141 | 5.11 | 1,985 | 1,482 |
| season | 1.062 | 4.05 | 0.173 | 6.22 | 1,964 | 1,526 |

| 2026-27 (GW1-13) | Average error | Top five | Rank correlation | Captain | Replay | No transfers |
| --- | --- | --- | --- | --- | --- | --- |
| `nexus` | 1.159 | 4.47 | 0.270 | **5.17** | 625 | 645 |
| `learned` | 1.162 | 4.44 | 0.257 | 3.83 | **650** | 676 |
| `blend` | **1.157** | **4.71** | **0.284** | **5.17** | 602 | 641 |
| form | 1.255 | 4.35 | 0.152 | 3.42 | 643 | 579 |
| season | 1.262 | 4.29 | 0.144 | 3.25 | 618 | 580 |

Top five is the actual points per pick of each source's top five per position; captain is the actual points of its top pick among regular starters (before doubling).

- **Promotion checks:**
  - `nexus` passes on replay points (2,715 against 2,688 over both seasons) and error. It fails on the top five: 4.33 against 4.51 pooled, and the 2025-26 gap is beyond noise (95% interval −0.44 to −0.04).
  - `blend` passes on replay points (2,705) and error. It fails on the top five by 0.013 (4.501 against 4.514, interval −0.17 to +0.15).
- **Nexus forecasts better on average.** It has lower error and higher rank correlation in both seasons, and its 60-minute chance is better calibrated: calibration error 0.004 against 0.009 in 2025-26, and 0.009 against 0.013 this season.
- **Its weakness is the top of the ranking.** In 2025-26 its top-five picks and captains trailed the learned model (captain 5.46 against 6.30 a week). This is the elite under-forecast found in phase 4: Haaland and players like him are ranked too low. This season, Nexus leads on both measures.
- **Replays cannot separate the sources.** The 95% interval for any difference is about ±200 points over the two seasons.
- **This season, every replay scored below the average manager** (learned 650, Nexus 625, average 687 over GW1-13). The replay has no chips, no injury news and only a one-week horizon.
  - This season, transfers cost every model 20-45 points against keeping the GW1 squad.
  - Over 2025-26, transfers gained 270-740 points, because a squad kept for 38 weeks decays.
- **FPL's archived expected points were dropped as a source.** The archive recorded them after each gameweek, so they include its result: they correlate 0.60-0.66 with that week's points and only 0.23-0.25 with the next week's. FPL's real pre-deadline forecast (`fpl-ep`) is in the ledger from GW15.
- **Use of the seasons:** 2025-26 is not fully clean for either model. Nexus's xG-to-FPL scale and learned's v3 inputs were both chosen while 2025-26 results were known. This season is clean, but has only 13 gameweeks.
- **Next:** fix the elite under-forecast in phase 2, validated on 2022-23 to 2024-25 only. Then rerun this backtest with the rule unchanged. Phase 6 (news) addresses the other gap every source shares: no injury information.
