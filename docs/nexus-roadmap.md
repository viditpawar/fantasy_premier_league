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

## Upgrade brief (December 2026)

The user's full upgrade brief (6 December 2026) extends this roadmap. It does not replace it. Its stages map onto the backlog in [nexus-gap-analysis.md](nexus-gap-analysis.md):

| Brief stage | Backlog | Where it stands |
| --- | --- | --- |
| 1. Audit and evaluation foundation | Audit, [model-evaluation.md](model-evaluation.md), [data-sources.md](data-sources.md) | Done 6 Dec |
| 2. New predictive information | A1 snapshots, A2 odds, D4 calendar | A1 collecting, A2 validated, D4 rejected (calendar collected) |
| 3. Minutes and rotation | A3 start model, A4 suspension weeks | Done: start chances in shadow; suspension weeks skipped in the champion's features |
| 4. Statistical and ML improvements | Ensemble, odds, D5 haul and bonus calibration, C2 explanations | Done: odds kept; ensemble and D5 fixes tested and rejected; SHAP for the champion and ensemble |
| 5. LLM, RAG and agents | B1-B4 (phase 6 below) | Built and tested; news in shadow until its ablation |
| 6. Simulation and optimization | Phase 3-4 done; D3 ownership and rank, scenario planning | D3 built and failed its validation (EO estimate off by 23.8 against 5): kept as a report, not used; scenario-tree planning not built |
| 7. Validation and promotion | Phase 5 rule, D1 replay of the phase 4 optimizer, the ledger | Rule fixed; ledger live from GW15 |
| 8. Dashboard and automation | C1 pages, C3 monitoring | Built and tested |

The champion-challenger rule holds throughout: nothing reaches the live advice until it passes a rule fixed before its test.

## Phases

| Phase | Deliverable | Done when |
| --- | --- | --- |
| **0. Foundation** | Rename; ingest defensive contributions, starts and expected goals conceded; prediction ledger; per-match exposure beside every lineup | Done in December 2026 (see below) |
| **1. Match model** | Team attack and defence ratings from goals and xG, time-decayed; expected goals for and against, win/draw/loss and clean-sheet probabilities per fixture | Done in December 2026 (see below) |
| **2. Player models + scoring engine** | Start/sub/no-show probabilities, expected minutes, goal and assist shares, defensive contributions, saves, bonus, cards; a configurable 2026-27 scoring engine combines them into expected points | Done in December 2026 (see below) |
| **3. Simulation** | 10,000 correlated gameweeks: each player's points distribution, blank and haul chances, captaincy odds, fixture-stacking risk | Done in December 2026 (see below) |
| **4. Optimizer upgrade** | 1-6 week plans on simulated outcomes, banked transfers, chips, safe/balanced/aggressive modes. Reuses the current rules checks and tests | Done in December 2026 (see below) |
| **5. Backtest and switch** | Replay 2025-26 and this season deadline by deadline. Nexus vs `learned-hgb-v3`, recent form, and FPL's own expected points | Built in December 2026. No candidate has won yet: Nexus, the blend and the ensemble all trail at the top five (see below) |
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
  the ledger existed. Since audit R10, the append-only `ledger_history` also keeps
  every changed version of the deadline week's forecast, with its time and version.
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
- Bookmaker odds were added later as an input (`match-poisson-odds-v1`; see "Phase 5
  follow-up: bookmaker odds").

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
    start. Since 6 Dec 2026 (audit R7) the outfield players are laid out in position
    blocks, so each position's count is realistic too.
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

## Phase 5 follow-up: the Nexus ensemble (plan fixed 6 December 2026, before tuning or testing)

The backtest showed that Nexus forecasts better on average but ranks the top players worse than `learned-hgb-v3`. The learned model reads price and form directly; Nexus mostly shrinks price away for established players. The blueprint's machine-learning layer combines specialised models in an ensemble, so the next candidate is one.

- **`nexus-ensemble-v1`** (`fpl_nexus.models.ensemble`) is a gradient-boosted model. Its inputs are the learned model's 40 features plus 14 Nexus component forecasts (60-minute and short-appearance chances, expected goals and assists, clean-sheet chance, goals conceded, saves, defensive-contribution chance, bonus, cards, appearance points, team and opponent expected goals, and Nexus points). Training rows use Nexus forecasts made walk-forward, so no input has seen its gameweek's result. Training starts in 2022-23, the first season with Nexus forecasts.
- **Settings** come from three fixed candidates (the learned model's parameters, a smoother one with 100 trees, and one weighting regular starters ×3). They are chosen on 2023-24 and 2024-25 only. The choice is the highest pooled top-five return among candidates whose average error is no more than 0.01 worse than the learned model's in either tuning season. If none qualifies, the ensemble is not a candidate.
- **Test:** the chosen ensemble joins the phase 5 backtest as candidate `ensemble`, refitted before every gameweek of 2025-26 and this season. The promotion rule is unchanged. Each added candidate raises the chance that one passes by luck, which is one more reason the ledger keeps scoring every source live after any switch.
- **Two component-level fixes were tested first and rejected**, both on 2022-23 to 2024-25. Each was scored by goal deviance given actual minutes, the phase 2 criterion; the current setting scores 0.37280.
  - *Finishing skill:* a player's goals against his xG over about two seasons, shrunk by 2.5 to 40 goals. Deviance 0.37290 to 0.37585, worse at every strength. £10m+ forwards stayed at 0.78 of their actual goals.
  - *Price-dependent conversion:* goals per blended xG as a function of price, fitted per position at each deadline. Deviance 0.37297 to 0.37303. The fitted slopes were small and changed sign between seasons.

  Given their minutes, £10m+ forwards score more than Nexus expects in four of five seasons (forecast against actual goals 0.69, 0.79, 0.99, 0.86, 0.71). That band is mostly Haaland, a single extreme player. Generic structural fixes cannot capture him without hurting everyone else, so the ensemble is the remaining route.
- **Selection result** (`python -m fpl_nexus.models.ensemble select`, 18 minutes). All three settings qualify on error; the rule chose **ensemble-smoother**.

  | Tuning seasons | Average error 2023-24 / 2024-25 | Top five, pooled | Captain 2023-24 / 2024-25 |
  | --- | --- | --- | --- |
  | ensemble (learned parameters) | 0.930 / 0.974 | 4.464 | 6.51 / 8.57 |
  | **ensemble-smoother** | 0.933 / 0.977 | **4.469** | 6.57 / 8.78 |
  | ensemble-starters | 0.937 / 0.979 | 4.325 | 5.62 / 8.97 |
  | `learned-hgb-v3` | 0.943 / 0.998 | 4.343 | 6.32 / 8.35 |
  | `nexus` | 0.926 / 0.974 | 4.620 | – |

  On these seasons, Nexus on its own also beats the learned model at the top. It lost there only in 2025-26. Nexus's few settings were tuned on these seasons, so its figures are mildly flattered.
- **Disclosure:** the position-by-position diagnosis that motivated this design looked at the 2025-26 and 2026-27 results. No setting was chosen on them.
- **Test result (6 December 2026): no switch.** The ensemble fails the top-five test, so `learned-hgb-v3` keeps advising. Run in 8 minutes from cached forecasts.

  | Ensemble against `learned` | Average error | Top five | Rank correlation | Captain | Replay |
  | --- | --- | --- | --- | --- | --- |
  | 2025-26 | 0.972 against 0.977 | 4.38 against **4.54** | 0.292 against 0.274 | 6.11 against **6.30** | 2,001 against **2,038** |
  | 2026-27 (GW1-13) | **1.152** against 1.162 | **4.50** against 4.44 | **0.281** against 0.257 | **6.50** against 3.83 | **722** against 650 |
  | Both seasons | passes | **fails**: 4.404 against 4.514 | | | passes: 2,723 against 2,688 |

  - The 2025-26 top-five gap is close to significant (95% interval −0.32 to +0.004). The replay difference is noise (−165 to +235 points).
  - This season the ensemble's replay is the only one above the average manager (722 against 687).
  - **By position, top five:** in 2025-26 the learned model leads for goalkeepers, defenders and forwards, and the ensemble for midfielders (4.94 against 4.72). This season the ensemble leads for defenders and forwards (5.31 against 4.83), and trails for goalkeepers and midfielders.
  - **Players priced £10m or more:**

    | Season | Rows | Actual | `learned` | `nexus` | ensemble |
    | --- | --- | --- | --- | --- | --- |
    | 2025-26 | all | 3.77 | 3.75 | 4.18 | 3.98 |
    | 2025-26 | played 60+ minutes | 5.74 | 4.69 | 5.17 | 4.90 |
    | 2026-27 | all | 5.42 | 5.26 | 5.71 | 5.46 |

    So the elite under-forecast is not specific to Nexus. Every source is low when these players play and high when they miss games, and the learned model is lowest when they play. Over all rows, Nexus runs high.
  - **Haaland:** GW15 forecasts are 6.16 for the ensemble, 6.28 for learned and 5.80 for Nexus.
- **What would make a model clearly better:** the sources now share the same information, and they differ mainly in how they rank the top players. A clear gain needs information the learned model lacks. The candidates come from the blueprint:
  - bookmaker odds (free in football-data.co.uk's files);
  - stored team news;
  - penalty and set-piece duties.

  Each new candidate goes through this backtest with the rule unchanged. A rerun on these same two seasons is a weaker test each time, so the ledger is the clean check. From GW15 it records `learned`, `nexus`, `ensemble` and FPL's own forecast before every deadline: gameweeks that no design decision has seen.

## Phase 5 follow-up: bookmaker odds (plan fixed 6 December 2026, before any odds were tested)

The blueprint lists market-implied probabilities as a data source. Bookmaker prices carry information that no current source has: team news, rotation and the market's view of form. They are the first new information added for a candidate to beat `learned-hgb-v3`.

- **Source:** football-data.co.uk's free Premier League files: one per season, plus `fixtures.csv` for the coming matches. The odds used are the average pre-closing 1X2 odds (`AvgH`, `AvgD`, `AvgA`) and the over/under 2.5 goals odds (`Avg>2.5`, `Avg<2.5`). Closing odds are never used. The bookmaker margin is removed by normalising each market.
- **Deadline safety:** the site collects pre-closing odds on Friday afternoon for matches from Friday to Monday, and on Tuesday afternoon for matches from Tuesday to Thursday. A match's odds count as collected at 16:00 UTC on that day. They are used only if that time is no later than the gameweek's deadline, so a rearranged midweek match in a double gameweek falls back to the model.
- **Implied expected goals:** for each match, the two Poisson rates whose scorelines best reproduce the home-win, away-win and over-2.5 probabilities, by least squares. This uses the same independent-Poisson scorelines as the match model.
- **Blend:** on the log scale, `log rate = w * log odds rate + (1 - w) * log model rate` for matches with usable odds. Matches without usable odds keep the model rate.
- **Timing audit (6 Dec 2026, V2; not a re-tune).** `python -m fpl_nexus.models.match odds-timing` reruns the fixed model with estimated timing, with collection a day later (conservative) and with no odds. Results:
  - Held-out 2025-26 goals log loss: 1.4350, 1.4498 and 1.4491.
  - This season: 1.4766, 1.4730 and 1.4730.
  - Usable odds: 373, 10 and 0 matches in 2025-26.

  The odds results above are therefore **reconstructed**. They hold only if the publisher's Friday and Tuesday schedule is right to within hours. The weight 0.75 is not changed: the prospective ledger, with odds downloaded before each deadline, is the test.
  - Candidates for `w`: 0, 0.25, 0.5, 0.75 and 1.
  - It is chosen by the phase 1 criterion: lowest mean goals log loss over 2022-23 to 2024-25. The model's other settings stay as they are.
  - The phase 1 gate must then pass on 2025-26 and this season.
- **Downstream:** with the chosen `w` (if above 0), Nexus's team rates come from the blend everywhere: components, simulation, plans, the ensemble's inputs and live forecasts.
  - Nexus's walk-forward forecasts are rebuilt for every season.
  - The ensemble keeps its chosen setting, ensemble-smoother.
  - The phase 5 backtest is rerun with the promotion rule unchanged, with `nexus`, `blend` and `ensemble` as candidates.
- **Caveats, stated in advance:**
  - This is a third test on the same two seasons, which raises the chance of a lucky pass. The GW15+ ledger remains the clean check.
  - The learned model still sees no odds. If a candidate passes, the gain comes from new information, not from re-tuning.
- **Data** (`python -m fpl_nexus.ingest.odds`, table `fixture_odds`): every match since 2022-23 matched its fixture (1,650 at the first import).
  - Of the 1,657 finished matches, 1,567 had odds collected before their deadline.
  - The 90 excluded are midweek matches in gameweeks whose deadline came before Tuesday's collection (the Boxing Day and New Year rounds), as the rule intends.
  - Implied goals average 1.55-1.70 at home and 1.26-1.39 away per season, close to the actual averages.
- **Weight selection** (`python -m fpl_nexus.models.match odds`, 2022-23 to 2024-25; 1,057 of 1,140 matches usable):

  | `odds_weight` | 0 | 0.25 | 0.5 | **0.75** | 1 |
  | --- | --- | --- | --- | --- | --- |
  | Goals log loss | 1.5033 | 1.4994 | 1.4974 | **1.4972** | 1.4989 |

  The rule chose 0.75. The model is renamed `match-poisson-odds-v1`, so its recorded forecasts stay separate from the first version's.
- **Match gate, 2025-26 held out:** passed.

  | 2025-26 held out | Without odds | With odds | League average |
  | --- | --- | --- | --- |
  | Goals log loss | 1.449 | **1.435** | 1.474 |
  | Result log loss | 1.040 | **1.020** | 1.084 |
  | Clean-sheet Brier | 0.183 | **0.179** | 0.190 |

  This season (GW1-14, 137 matches), it beats the average on every measure. The goals and clean-sheet intervals still include zero.
- **Backtest with odds (6 December 2026): no switch.** The promotion rule is unchanged. The ensemble now misses the top-five bar by 0.002, a statistical tie, but the rule is not relaxed. All three candidates pass on replay points and error.

  | Both seasons | Top five | Replay points | Average error 2025-26 / 2026-27 |
  | --- | --- | --- | --- |
  | `learned` | **4.514** | 2,688 | 0.977 / 1.162 |
  | `nexus` with odds | 4.464 | 2,766 | **0.963** / 1.160 |
  | `blend` with odds | 4.483 | **2,797** | 0.968 / 1.158 |
  | `ensemble` with odds | 4.512 | 2,765 | 0.968 / **1.153** |

  **What the odds added (ablation, same seasons and code; only the match model's odds differ):**

  | | Top five without → with odds | Replay without → with odds | Captain 2025-26 / 2026-27 with odds |
  | --- | --- | --- | --- |
  | `nexus` | 4.330 → 4.464 | 2,715 → 2,766 | 5.76 / 6.00 (was 5.46 / 5.17) |
  | `ensemble` | 4.404 → 4.512 | 2,723 → 2,765 | 6.46 / 6.58 (was 6.11 / 6.50) |

  This season (GW1-13), the ensemble's top five is 4.93 against learned's 4.44; in 2025-26 it is 4.39 against 4.54. The odds are the first new information to move the top of the ranking. The 2025-26 gap remains, so the ledger's live weeks decide next.
- **Rerun against the A4 champion (6 December 2026, audit V4): still no switch.** The tables above used champion forecasts cached before A4 (served bans skipped in the history). With every frame rebuilt and fingerprinted:

  | Both seasons | Top five | Replay points | Average error 2025-26 / 2026-27 |
  | --- | --- | --- | --- |
  | `learned` (A4) | **4.486** | 2,769 | 0.976 / 1.157 |
  | `nexus` with odds | 4.464 | 2,767 | **0.963** / 1.160 |
  | `blend` with odds | 4.409 | **2,885** | 0.967 / 1.154 |
  | `ensemble` with odds | 4.439 | 2,827 | 0.968 / **1.152** |

  - A4 changed the champion and the history features every source shares: the replay's minutes bar for purchases and the form and season baselines. Nexus's own forecasts are unchanged.
  - Scoring the same tables with the old lineup code and with the shared FPL rules (audit V5) gives identical points in every week of both seasons and every source, so the shared rules play no part in these differences.
  - Every challenger fails the top five: the ensemble by 0.047, not 0.002. Nexus now also fails on replay points (2,767 against 2,769).
  - The ensemble's settings were chosen on 2023-25 with the pre-A4 history features. They were not chosen again: that would be a second tuning pass, and the live ledger is the clean test.

## Start model (plan fixed 6 December 2026, before any run)

The phase 2 minutes classifier predicts 0, 1-59 and 60+ minutes, and treats 60+ as "a starter". The start model predicts what actually happens:
- the chance of starting, of coming off the bench, and of not appearing;
- the chance of 60+ minutes given a start, and given a substitute appearance;
- expected minutes given each.

The minutes classes follow from these.

- **Labels:** FPL's `starts` (2022-23 GW16 onwards). Before that, 60+ minutes stands in, as in the existing features.
- **Inputs and settings:** the classifier's own inputs and gradient-boosting settings, copied. Nothing is tuned.
- **Test:** refit every four gameweeks at the block's first deadline, for both models, on 2024-25 (tuning season), 2025-26 (held out) and this season.
- **Rule:**
  - The start model's start chances are published as a shadow output if their calibration error is below 0.02 in every season.
  - It replaces the classifier inside Nexus's points only if its 0/1-59/60+ log loss is lower by at least 0.002 in both 2024-25 and 2025-26. Otherwise Nexus's points stay unchanged, so the phase 5 results stand.
- **Result (6 December 2026,** `python -m fpl_nexus.models.starts evaluate`**, 2 minutes):** the start chances are published; the classifier stays inside Nexus's points.

  | Season | 0/1-59/60+ log loss (classifier / start model) | Start Brier (model / reading 60+ as a start) | Start calibration error | Minutes given a start, MAE |
  | --- | --- | --- | --- | --- |
  | 2024-25 | 0.4983 / 0.4983 | 0.0850 / 0.0859 | 0.006 | 7.9 |
  | 2025-26 | 0.4481 / 0.4480 | 0.0768 / 0.0777 | 0.005 | 7.7 |
  | 2026-27 | 0.5482 / 0.5484 | 0.0912 / 0.0919 | 0.010 | 7.8 |

  - The minutes classes are no better (gain 0.0000-0.0001), because the classifier already reads recent starts.
  - What is new: separate start and bench chances, 60+ given a start (calibration error 0.015-0.018), and minutes given each.
  - `python -m fpl_nexus.models.starts publish` appends the open gameweek's chances to `minutes_forecasts` (append-only, with deadline, model, artifact fingerprint and data snapshot) and makes them the latest in `nexus_minutes` for the website (daily in the training workflow). Until 6 Dec 2026 each publish deleted the season's earlier chances (audit V1); only GW15 had been published, so nothing older was lost.
  - Team news is not an input yet; FPL's chance of playing is shown beside the chances.

## Phase 6 status: news store, extraction and questions (6 December 2026)

Status: **implemented and tested; shadow only, not a model input.** Package `src/fpl_nexus/news/`; tables `news_items`, `news_signals`, `news_embeddings` (pgvector).

- **Collect** (`news collect`; daily in CI):
  - RSS headlines and summaries from five outlets, each with a prior reliability: BBC 0.85, Sky 0.80, ESPN 0.75, Fantasy Football Scout 0.70, football.london 0.60. The Guardian's feed refuses automated clients, so it is left out.
  - FPL's own status changes from `player_snapshots`, turned into signals by fixed rules (reliability 1.0).
  - Every item keeps its URL, publication and retrieval times, and the players and clubs it names. Names are matched longest first, and a name shared by two players needs the club in the text.
- **Extract** (`news run`; local, every three hours, because Ollama runs on the laptop): `qwen2.5:3b` returns JSON claims. Code keeps a claim only if all of these hold:
  - the player is listed;
  - the status is definite;
  - the quote is verbatim, with supporting words;
  - the quote is no instruction;
  - any return date is plausible.
  Failed claims are dropped, never repaired.
- **Credibility** (`news signals`): independent sources only, each weighted by reliability; FPL's own status decides; contradictions flagged.
- **Ask:** hybrid retrieval, then an answer with checked citations (see the README). Codex (ChatGPT, `gpt-6.2-astra`) answers when installed; the local model is the fallback, so ChatGPT is never required.
- **First run (6 December 2026):**
  - 124 RSS items and 198 FPL status items stored, and 322 embedded.
  - The evidence-word gate cut the model's claims from 55 to 22 (match reports read as "available" were the main noise).
  - 198 FPL rule signals.
  - A prompt-injection test article produced no claim.
  - Codex's answer on João Pedro cited FPL (0%, thigh) and Fantasy Football Scout (GW15 or 16, unconfirmed) correctly.
- **Not yet shown:** that news improves any forecast. The ablation (backlog D2) is fixed now, before any data exists:
  - **What:** start-chance Brier score with and without the combined news signal, on gameweeks from GW16 onwards.
  - **When:** after at least 10 gameweeks of stored news.
  - **Pass:** Brier lower by at least 0.002, with calibration error still below 0.02.
  - **Until then:** news is shown beside the forecasts and never changes them.
  - **Mechanism (fixed 6 December 2026, before any ablation week existed):**
    - the start chance stored before each deadline (`nexus_minutes`) is adjusted on the log-odds scale by `b_out × out + b_doubt × doubt + b_back × back`, where each term is the combined news confidence for that status in the 4 days before the deadline (0 when there is none). *Storage corrected on 6 Dec 2026 (audit V1), rule unchanged: the stored chance is now the last one generated and recorded before the deadline in the append-only `minutes_forecasts` ledger;*
    - the three amounts are fitted by likelihood on earlier ablation gameweeks only (walk-forward), and need 2 earlier gameweeks;
    - labels are FPL's `starts` in single-fixture weeks;
    - `python -m fpl_nexus.evaluate.ablation news` reports "waiting" until 10 gameweeks can be judged (12 qualifying gameweeks, since the first two only fit).


## Decision pipeline (6 December 2026)

Status: **implemented and tested.** `python -m fpl_nexus.agents brief` gathers the champion's recommendation and every check around it into one brief, stored in `gameweek_briefs` and shown at `/nexus/decision`. See `docs/decision-engine.md`. Only the champion decides; the challengers, market, news and start chances add flags.

First run (GW15, 6 December 2026):
- every step completed in about 8 seconds;
- the market step was skipped because no odds were collected yet;
- the challengers flagged two players with 2-point gaps and a captain disagreement;
- verification passed with warnings (booking risk, three starters in one match, unconfirmed free transfers).

## Monitoring and the decision ledger (6 December 2026)

Status: **implemented and tested; runs daily in the training workflow.** `python -m fpl_nexus.evaluate.monitor run` (`evaluate/monitor.py`); tables `ledger_scores`, `decision_scores`, `monitor_runs`.

- **Ledger scores:** every source's forecast for each finished gameweek is scored and stored, so the forward test builds up without anyone running a command.
- **Decision ledger:** the last *valid* brief saved before each deadline is scored. Blocked briefs are skipped; with no valid brief the gameweek is stored as unavailable. The FPL rules are in `evaluate/team_points.py` (audit V5, 6 Dec 2026). Each scored gameweek records:
  - the recommended XI's gross points, with automatic substitutions, the armband (vice fallback), Triple Captain and Bench Boost;
  - the hit cost and the net. A Wildcard or Free Hit brief is unavailable, because the brief does not hold the chip's squad;
  - the hindsight best XI and captain from the same 15, with the lineup regret and the captaincy regret within the fielded XI;
  - rolling and each rejected alternative, as the brief had them before the deadline, scored on actual points, and the transfer regret against the best of them. Briefs saved before 6 Dec 2026 lack these lineups;
  - the manager's actual score, gross and net of hits, when a team is configured.
- **Health checks,** each `ok`, `warn` or `fail` against fixed thresholds:
  - freshness: ingest (12 h / 36 h), champion predictions (30 h / 72 h), news (12 h / 48 h);
  - data quality: ledger sources present, finished fixtures without a score, finished gameweeks without player stats;
  - drift: population stability index of the champion's forecasts between consecutive deadlines (0.10 / 0.25);
  - disagreement: mean gap between the champion and Nexus over the champion's top 100 (1.0 / 2.0);
  - bias: the champion's mean forecast minus actual over the last three scored gameweeks (0.3 / 0.6).
- **Alerts:** warnings and failures appear as annotations on the workflow run. The gameweek brief's freshness step reads the latest run. `/nexus/accuracy` shows the checks, and `/nexus/decision` shows the decision ledger.
- **First run (6 December 2026):** every check that could run passed. Drift and bias wait for a second deadline and a scored gameweek. The run found that the ensemble's GW15 forecast was missing from the ledger (CI ran before the ensemble step existed), and it was recorded.

## Suspension weeks (A4; plan fixed 6 December 2026, before any run)

The champion's minutes features read a served ban as a lost match: a player back from a one-match ban has `minutes_last` = 0, the most influential input (SHAP), so his next forecast drops. Until now this was corrected by hand (dropping the rows before advising).

- **Change:** a zero-minute match explained by a ban is skipped in the history features and last season's summaries, as a blank week is. Training targets are unchanged.
- **Which zeros are bans,** from data known at the deadline:
  - Premier League disciplinary rules, rebuilt from the stored cards: the 5th yellow in the club's first 19 league matches bans for 1 match, the 10th in the first 32 for 2, the 15th for 3; a red card for up to 3, stopping at the first appearance (a second-yellow red and a straight red cannot be told apart in FPL data);
  - FPL's own status `s` (suspended) in the last snapshot before the deadline (from 6 December 2026).
  - Measured on 2022-26 before the rule was fixed: 88% of 5th-yellow triggers are followed by exactly one zero, 92% of 10th-yellow triggers by exactly two; after a red, 45% one zero, 16% two, 16% three, 10% four or more.
- **Adopt only if all three hold,** with the same tuning procedure as the current model:
  1. the retrain gate passes, thresholds unchanged;
  2. on 2025-26 held out, MAE is no worse than with the current features by more than 0.002, and the ranking lift no worse by more than 0.05;
  3. on the forecasts for a player's first match after a skipped ban week (held-out and current seasons together), MAE is lower than with the current features.
  Otherwise the features stay as they are, and bans are still corrected by hand.
- **Result (6 December 2026): adopted.** All three conditions hold. The tuning step picked `recent` (season decay 0.7) with the new features, against `smoother` before.

  | | Current features | Ban weeks skipped |
  | --- | --- | --- |
  | Gate | passed | passed |
  | 2025-26 held out: MAE / ranking lift | 0.976 / 0.508 | 0.965 / 0.499 |
  | This season, walk-forward: MAE / ranking lift | 1.162 / 0.125 | 1.157 / 0.195 |
  | First match after a ban (83 forecasts): MAE / bias | 2.43 / −2.21 | 2.05 / −0.90 |

  - The rule found 49-143 ban weeks a season (2021-22 to this season).
  - The live model picks this up at its next retrain. The manual row drops are no longer needed for bans; an illness cameo (a few minutes) is still a judgement call.
  - The Nexus components keep their own history and are unchanged, so the phase 5 results stand.

## Effective ownership and rank odds (D3; plan fixed 6 December 2026, before any run)

What matters for rank is not a player's points but the points of the managers around you: effective ownership (EO) is each player's average multiplier in a group of managers (0 benched, 1 started, 2 captained, 3 Triple Captain), in percent.

- **The field:** 500 managers drawn at random from the overall top 10,000 (10 random standings pages of 50). Only totals are stored, never manager ids or names.
- **The estimate:** a gameweek's picks are hidden until its deadline, so the estimate for the next deadline is the field's EO from their picks for the last deadline.
- **Validation:** sample once; estimate GW14 from the same managers' GW13 picks, and compare with their actual GW14 picks. The estimate passes if the mean absolute error is at most 5 points over players with actual EO of 10% or more.
- **Rank odds** (`python -m fpl_nexus.advisor.field odds`), from the Monte Carlo draws for the open deadline:
  - a squad's points against the field's EO-weighted points;
  - the chance of beating the field that week;
  - each player's net exposure (own multiplier minus EO), and the field's biggest players you do not own.
  This is a report, not a model input.
- **Result (6 December 2026): the estimate failed.** Mean absolute error 23.8 points over the 23 players with an actual EO of 10% or more (largest miss 96.6), against the bound of 5. Diagnostics, not part of the rule:
  - plain ownership alone was off by 10.6 points and the captaincy part by 13.4;
  - 75 of the 500 managers played a Free Hit in GW14, against 20 in GW13, so a sixth of the field fielded a one-week team;
  - captaincy moved: the most-captained player's EO fell from 168 to 119, and a forward's rose from 25 to 122.

  So last week's picks do not estimate the coming EO well enough, and neither the EO estimate nor the rank odds built on it are used in advice. The commands stay as reports. A better estimator (transfer flow, captaincy odds, chip timing) would need its own rule, fixed before it is checked.
- **Mini-league rivals (no estimate):** after a deadline, rivals' picks are public, so `field league` stores their exact EO for that gameweek (`league_rival_eo`, totals only). `/leagues/[id]` shows each player's swing: your multiplier minus theirs.

## Haul and bonus calibration (D5; plan fixed 6 December 2026, before any run)

The simulator under-counts hauls (10+ points), mostly among the likeliest scorers, and its bonus leans towards goalkeepers and defenders.

- **Candidates,** each adopted or rejected on its own:
  1. **Rate uncertainty:** in each simulation, a player's goal and assist weights are multiplied by one gamma draw with mean 1 and shape k, for k = 4, 8 or 16 (now: none). A forecast rate is an estimate, so goals spread more than Poisson.
  2. **BPS offsets by position:** a fixed BPS amount per position, fitted on the tuning seasons so that simulated bonus per position matches actual bonus.
- **Tuning:** 2023-24 and 2024-25, each simulated from one fit on earlier seasons. k is chosen by the pooled haul count closest to actual.
- **Test:** 2025-26 held out, plus this season walk-forward as a check. A candidate is adopted only if, on 2025-26:
  - the haul count is within 3% of actual (rate uncertainty), or bonus by position is within 10% of actual for every position (BPS offsets);
  - haul and blank Brier scores are no worse by more than 0.0005;
  - the share of points inside the 10-90% range stays within 1 point of now.
  Otherwise the simulator stays as it is.
- **Result (6 December 2026): both rejected; the simulator is unchanged.** 1,000 simulations a season, with today's match model (odds included).

  | | Hauls, simulated / actual | Bonus by position (GKP, DEF, MID, FWD), simulated against actual |
  | --- | --- | --- |
  | 2023-24 (tuning), now | 440 / 484 (−9.1%) | +18%, +12%, −11%, 0% |
  | 2024-25 (tuning), now | 426 / 429 (−0.6%) | +33%, +20%, −5%, −15% |
  | 2025-26, now | 474 / 497 (−4.7%) | +12%, +6%, −8%, +6% |
  | 2025-26, BPS offsets | 472 / 497 (−5.0%) | −4%, −3%, −2%, **+11%** |
  | This season, now | 169 / 177 (−4.7%) | −4%, +10%, −4%, −3% |

  - **Rate uncertainty:** each smaller k lowered the haul count slightly (2023-24: 440, 439, 437, 436 for none, 16, 8, 4), so "none" was chosen on the tuning seasons. A wider spread of goal shares does not make more 10-point games: most hauls need a goal plus bonus plus a clean sheet or an assist together.
  - **BPS offsets** (fitted: GKP −1.22, DEF −0.85, MID +0.99, FWD +1.09) brought three positions within 4%, but forwards to +11% against the 10% bound. Brier scores and range coverage did not move.
  - Since the odds were added, the haul gap is about 5% in both test seasons (it was 6.5% in 2025-26). The bonus lean towards keepers and defenders is real in three of four seasons but varies a lot by season.

## Season replay of the phase 4 optimizer (D1; plan fixed 6 December 2026, before any run)

Phase 5 replayed every source through the advisor's one-week optimizer, with no chips and no hits. D1 replays the phase 4 multi-week optimizer the same way, to see whether planning ahead and timing chips earn points.

- **Forecasts:** Nexus, rebuilt as of each deadline for that week and the three after. The match model, minutes classifier, position averages and form use only matches known at the deadline. Odds are used for the deadline's own gameweek only, because later rounds' odds were not out yet. There is no injury news, as in phase 5.
- **Replay:** 2025-26 and this season. Both runs start from the GW1 squad of the phase 5 Nexus replay, rerun in the same harness as the control. Then, each week:
  - balanced mode, 4-week horizon, 1,000 simulations;
  - the plan's first week is applied: moves, chip, XI, captain and vice;
  - points are actual, with automatic substitutions, Bench Boost, Triple Captain and the Free Hit revert;
  - free transfers, selling prices and chip windows follow FPL's rules (two sets of chips, split at GW19).
- **Runs:** chips automatic, no hits; and chips off, no hits.
- **Reading, fixed now:**
  - the planning gain is the chips-off run minus the control (one-week optimizer, same forecasts);
  - the chip gain is the chips-on run minus the chips-off run.
  - The phase 4 optimizer is preferred only if the planning gain is positive in total over both seasons.
  - Neither result changes the live advice: the optimizer is tested on Nexus forecasts, and Nexus is not promoted.
- **Result (6 December 2026,** `python -m fpl_nexus.evaluate.plan_replay`**, about 9 minutes a season):** the phase 4 optimizer is preferred by the fixed reading, but the gain is within noise.

  | Season | Control: one-week optimizer | Phase 4, chips off | Phase 4, chips on |
  | --- | --- | --- | --- |
  | 2025-26 | 2,105 | 2,091 | 2,160 |
  | This season (GW1-13) | 662 | 709 | 709 |
  | Total | 2,767 | 2,800 | 2,869 |

  - **Planning gain:** +33 points, with a 95% interval from resampling gameweeks of −136 to +203.
  - **Chip gain:** +69 points (2025-26 only: this season has not reached a chip window yet), with an interval of −72 to +234.
  - The as-of forecasts reproduce the walk-forward Nexus forecasts (correlation 0.9994 on a sample deadline).
  - **Chip timing is a weakness.** Chips are chosen only once the 4-week horizon reaches the end of their window, so all four land in the last four weeks of each half (GW16-19 and GW35-38), including a Wildcard in GW38. A longer horizon or a season-level chip plan is the next thing to test.

## Mini-league simulation (audit R6; plan fixed 7 December 2026, before any run)

The brief asks for mini-league predictions that simulate whole rival squads on correlated player outcomes, use known selections after a deadline, and treat rival transfers and captaincy as uncertain before it.

- **Scoring:** each manager's gameweek points in every simulated draw, by the shared FPL rules (`evaluate/team_points.py`): automatic substitutions, the armband (vice-captain if the captain does not play), Bench Boost and Triple Captain, minus hits. All managers are scored on the same draws, so shared players and matches move together.
- **Draws:** the Nexus simulator (position-ordered line-ups), walk-forward as of each deadline, 2,000 draws. Historically there is no injury news, so availability comes from the minutes model only.
- **Pairs:** the manager against every rival `advisor/field.py` selects from his stored classic leagues, each rival once per gameweek, this season.
- **Two modes:**
  - *After the deadline:* both teams as picked, chips and hits included.
  - *Before the deadline:* the manager's own team as picked (he knows it), each rival's team from his previous gameweek (the one before a Free Hit), no chip and no hit. His captain is uncertain: with chance k he repeats last week's captain if that player is in his XI, otherwise he captains his XI's highest simulated mean. k is the share of earlier rival-weeks that repeated a captain, using only gameweeks before the one predicted (0.5 when there are none). Transfers are not modelled.
- **Baseline:** an independent normal approximation from the same simulated means and spreads, P = Φ((μ₁ − μ₂) / √(σ₁² + σ₂²)), which ignores the correlation the simulation adds.
- **Outcome:** the manager beats the rival if his points net of hits are higher; a tie counts as half.
- **Measures, GW2-14 of this season:** the Brier score of P(beat), and calibration in five bins of width 0.2 (bins with at least 30 pairs).
- **A mode passes only if** its Brier score is lower than the baseline's on the same pairs, and every qualifying bin's observed rate is within 0.10 of its mean predicted chance.
- **Use if passed:** `python -m fpl_nexus.advisor.minileague` shows the chance of beating each rival for a planned team, on this computer only. It is personal strategy, so it is written to no database table and no web page (audit V7). A failed mode is not shown.
- **Result (7 December 2026): both modes failed.** GW2-14, 34 rivals, 2,000 draws; rivals repeated last week's captain 82.4% of the time. A tie counts half; "observed" is the share of pairs the manager won.

  | Mode | Pairs | Brier | Baseline Brier | 0.2-0.4 | 0.4-0.6 | 0.6-0.8 | 0.8-1.0 |
  | --- | ---: | ---: | ---: | --- | --- | --- | --- |
  | After the deadline | 440 | 0.2044 | 0.2050 | 70: 0.323 → 0.293 | **180: 0.497 → 0.603** | 127: 0.693 → 0.693 | 55: 0.869 → 0.845 |
  | Before the deadline | 427 | 0.2171 | 0.2157 | 45: 0.336 → 0.378 | **197: 0.497 → 0.609** | 129: 0.684 → 0.678 | 48: 0.863 → 0.792 |

  Each bin shows pairs, then mean predicted chance → observed rate. The 0.0-0.2 bin had 8 pairs in each mode, too few to count.
  - **After the deadline:** the simulation beat the baseline by 0.0006, but pairs it called even went the manager's way 60% of the time (more than 0.10 off). Failed on calibration.
  - **Before the deadline:** worse than the independent normal baseline, and off in the same bin. Failed on both counts.
  - **Reading:** simulating shared players and matches adds almost nothing over two independent normals here. The miss in the middle bin is one-sided (the manager won more near-even pairs than predicted), but pairs are not independent: every pair in a gameweek shares the manager's score, so the 180 pairs come from 13 gameweeks. It may be a few good weeks rather than a bias, and 13 weeks cannot separate the two. Nothing was tuned or rerun after the result.
  - **What changes:** nothing is shown. `minileague outlook` refuses while the stored validation has failed. Its results stay in `data/private` (not in git). Rerunning the same rule once at least 13 more gameweeks have been played would be a new, separate test.
- **Effective-ownership data (from 7 December 2026).** The field's EO estimate (D3) failed, and an EO model needs observations. `python -m fpl_nexus.advisor.field record` now stores each deadline's top-10k sample once, at least an hour after the deadline: `field_samples` and `field_eo` (500 managers; per player EO, ownership and captaincy share; chips; no manager ids; append-only, migration tested on an isolated Postgres before production). It is an optional stage of the training pipeline. GW14 was the first gameweek recorded. Nothing reads these tables for advice yet; a model built on them would need its own fixed rule.

## Position-aware line-up sampling (audit R7; plan fixed 6 December 2026, before the candidate's run)

- **Problem, measured first (diagnosis, nothing changed).** The simulator draws each club's 60-minute appearances by ordered systematic sampling over all outfield players together (keepers apart), so every player keeps his own chance but the mix of positions is left to chance. On 2025-26 (740 club-matches, 400 draws each), the means match what clubs fielded (defenders 3.97 simulated against 3.98 observed, forwards 1.00 against 1.00), but the counts are too spread out:
  - six or more defenders past 60 minutes: 5.0% of simulated club-matches, 0.7% observed;
  - no forward past 60 minutes: 20.7% against 13.8%;
  - eleven or more outfield players past 60 minutes, which cannot happen: 1.9% against 0%;
  - no keeper past 60 minutes: 2.3% against 0.4%. The keepers are already sampled apart, so this comes from their chances not summing to one; it is reported, not part of this test.
- **Candidate:** the same sampling within each club and position (defenders, midfielders, forwards separately). Each player still keeps his own chances, so every expected-points forecast is unchanged; only how the positions combine within a draw changes. The 1-59 minute appearances are unchanged.
- **Measure:** for each position, the total variation distance between the simulated and observed distributions of 60-minute players per club-match, summed over defenders, midfielders and forwards. Seasons: 2024-25, 2025-26 and this season (walk-forward), 400 draws, the same seed.
- **Adopted only if all hold:**
  - the summed distance is lower in each of the three seasons;
  - impossible draws (eleven or more outfield players past 60 minutes) do not increase;
  - the simulator's points calibration (`python -m fpl_nexus.simulate evaluate`, 2025-26 and this season) does not get worse: 80% interval coverage moves by no more than 1 point, and the blank and haul rate errors do not grow by more than 0.5 points.
- **Otherwise** the current sampling stays, and the result is recorded either way.
- **Second candidate (rule fixed 6 December 2026, after the first candidate's run and before this one's).** The first candidate's result is recorded below. *Position-ordered sampling*: each club's outfield players are laid end to end in position blocks (shuffled within a block only), and one systematic grid is taken across them all. A block of total chance L always catches ⌊L⌋ or ⌈L⌉ grid points, so each position's count stays as tight as in the first candidate, while the club's total, and so its impossible draws, are exactly those of the current sampler. Every player keeps his chances.
  - This was designed after seeing 2024-25, 2025-26 and this season, so its structural test runs on seasons R7 has not used: **2022-23 and 2023-24**, with the same measure and seed.
  - Adopted only if the summed distance is lower in both seasons, impossible draws do not increase in either, and the points calibration on 2025-26 and this season passes the same check as above.
- **Results (6 December 2026).** Distance is the total variation distance between simulated and observed counts of 60-minute players per club-match, summed over defenders, midfielders and forwards; impossible means eleven or more outfield players past 60 minutes (observed: never).

  | Season | Club-matches | Current: distance, impossible | Sampling by position | Position-ordered blocks |
  | --- | ---: | --- | --- | --- |
  | 2022-23 | 676 | 0.530, 5.55% | not run | **0.323, 5.55%** |
  | 2023-24 | 714 | 0.440, 0.42% | not run | **0.243, 0.42%** |
  | 2024-25 | 740 | 0.380, 0.85% | 0.270, 3.76% | not run |
  | 2025-26 | 740 | 0.365, 1.91% | 0.236, 5.50% | not run |
  | 2026-27 | 280 | 0.416, 1.68% | 0.187, 4.50% | not run |

  Points calibration (`simulate evaluate`; 80% interval coverage, then blank-rate and haul-rate errors in percentage points of the scored rows):

  | Season | Current | Sampling by position | Position-ordered blocks |
  | --- | --- | --- | --- |
  | 2025-26 | 80.52%, +1.18, −0.22 | 80.63%, +1.11, −0.22 | 80.49%, +1.12, −0.21 |
  | 2026-27 | 79.92%, +2.10, −0.19 | 79.60%, +2.07, −0.18 | 79.76%, +2.08, −0.17 |

  - **Sampling by position: rejected.** The distance fell in all three seasons, but impossible draws rose in all three: each position is rounded up or down on its own, so the club's total overshoots more often.
  - **Position-ordered blocks: adopted** as the simulator's line-up sampling (`simulate/engine.py`, `LINEUP_GROUPS = "ordered"`). The distance fell in both unseen seasons, impossible draws were unchanged, and calibration held: coverage moved by 0.03 and 0.16 points, and both rate errors shrank slightly.
  - **Limitations:** midfielder counts fit worse in both unseen seasons (distance 0.117 → 0.183 and 0.092 → 0.136), and in 2022-23 too few draws have no forward past 60 minutes (7.8% against 17.5%); the improvement is in defenders and forwards. The keepers' chances still do not sum to one per club (no keeper past 60 minutes in 2.2% of draws against under 1%), which is untouched.
  - **What changes:** each player's chances, and so every expected-points forecast and the live advice, are unchanged. Simulated ranges, haul and blank chances, the website's simulated outlook and the phase 4 optimizer's re-scoring (shadow) use the new sampler from the next run. Replays recorded earlier (D1, R3) used the previous one.
- **Keepers (rule fixed 7 December 2026, before the candidate's run).**
  - **Diagnosis, nothing changed.** Per club-match (single fixtures, 2022-23 to 2024-25), the keepers' 60-minute chances sum to 0.99-1.00 on average, as observed (0.99), but they scatter: 5% to 95% from 0.93 to 1.12. Keepers are sampled apart, so a sum below one leaves no keeper past 60 in that share of draws (2.1-2.8% of club-matches against 0.9-1.1% observed). A sum above one fields two keepers past 60 (1.7-2.4% of draws), which never happens.
  - **Candidate:** in the simulator's parameters, each club-match's keepers' 60-minute chances are scaled in proportion so that they sum to 0.99, the share of 2022-23 club-matches with a keeper past 60 (0.9911), when they sum to more than 0.5; a lower sum means missing data and is left alone. Each keeper's 1-59 chance is capped so his three chances still sum to one. Outfield players are untouched.
  - **Seasons:** 2023-24, 2024-25, 2025-26 and this season (walk-forward); 2022-23 set the target and is not a test season.
  - **Adopted only if all hold:**
    - the keepers' Brier score for playing 60 minutes (every keeper row in a single gameweek) is lower in each of the four seasons;
    - the simulator's points calibration on 2025-26 and this season passes the same check as the line-ups: 80% interval coverage moves by no more than 1 point, and the blank and haul rate errors do not grow by more than 0.5 points.
  - Reported beside the rule: draws with no keeper and with two keepers past 60, which follow from the sums (with this sampling, the chance of no keeper is 1 minus the sum, and of two keepers the sum minus 1).
  - **Scope:** the simulator only. Nexus's expected points keep the minutes model's chances, so a keeper's simulated mean can differ from his Nexus forecast by the scaling; the size is reported. Applying it to Nexus would need its own test.
  - **Results (7 December 2026): adopted.**

    | Season | Club-matches | Keeper Brier, current → scaled | No keeper past 60: current, scaled, observed | Two keepers: current → scaled |
    | --- | ---: | --- | --- | --- |
    | 2023-24 | 714 | 0.04242 → **0.04183** | 2.07%, 1.09%, 1.12% | 2.16% → 0 |
    | 2024-25 | 740 | 0.04937 → **0.04883** | 2.17%, 1.12%, 0.95% | 2.38% → 0 |
    | 2025-26 | 740 | 0.03264 → **0.03217** | 2.34%, 1.19%, 0.41% | 2.34% → 0 |
    | 2026-27 | 280 | 0.02205 → **0.02073** | 2.26%, 1.20%, 0% | 2.46% → 0 |

    Points calibration (`lineup_check --calibration --keepers raw|scaled`; 80% interval coverage, then blank-rate and haul-rate errors in percentage points): 2025-26 80.49%, +1.12, −0.21 → 80.43%, +1.12, −0.20; this season 79.76%, +2.08, −0.17 → 79.85%, +2.09, −0.18. The current sampler's figures reproduce those recorded for the line-ups above.
    - Every condition held: the Brier score fell in all four seasons, coverage moved by 0.06 and 0.09 points, and the rate errors changed by at most 0.01.
    - **Adopted** as the simulator's keeper chances (`simulate/engine.py`, `KEEPERS = "scaled"`). A keeper's chance moves by 0.009-0.012 on average. The mean gap between simulated means and Nexus's expected points per row grows from 0.040 to 0.043 (2025-26) and from 0.043 to 0.046 (this season): that is the scaling, as stated in the scope.
    - **What changes:** simulated keeper outcomes, so simulated ranges, blank and haul chances, the website's simulated outlook and the phase 4 optimizer's re-scoring (shadow). The champion's forecasts and the live advice are unchanged.
- **Team goals: no club-level shock (diagnosis, 7 December 2026; nothing changed).** The brief lists team-level latent variables and over-spread scoring. A shared shock to a club's scoring rate would make its goals more spread out than Poisson. Against the match model's walk-forward rates they are not: the Pearson dispersion of team goals is 1.07, 0.95, 0.87, 0.86 and 0.92 (2022-23 to this season; Poisson is 1, and below 1 means less spread). Four or more goals happened in 7.9%, 9.3%, 7.1%, 4.1% and 5.7% of team-matches against 6.9%, 8.6%, 8.3%, 6.5% and 6.9% predicted. Home and away residuals are uncorrelated (−0.09 to 0.05). A shock would widen what is already wide enough, so none is tested; the hauls the simulator misses are unlikely to come from team goals.
- **Correlated BPS residuals (diagnosis, 7 December 2026; nothing changed).** The simulator draws each player's BPS noise independently. Residuals after the BPS model (event amounts fitted on the year before each season, each player's own level removed) correlate between teammates in a match at 0.019, 0.015, 0.142, 0.015 and 0.023 (2022-23 to this season), and between opponents at −0.015 to 0.005. 2024-25 is the exception, with wider residuals too (SD 5.3 against 3.8-4.5). Its data checks out: in every match the 3-bonus player has the top BPS, club goals match the opponent's goals conceded (98%), and clean sheets match goals conceded, so the cause is unexplained. With near-zero correlation in four of five seasons, no correlated-noise candidate is tested.

## Realistic optimizer replay (audit R3; plan fixed 6 December 2026, before any run)

D1 replayed the phase 4 optimizer with a 4-week horizon and no hits. R3 tests the horizon and transfer hits, under the same harness. Every week it plays automatic chips (Wildcard, Free Hit, Bench Boost, Triple Captain, two sets split at GW19). Free transfers roll and bank up to five. Selling prices follow FPL's rule, sold players can be bought back, the budget is the replay's own bank, and blank and double gameweeks come from the fixtures.

- **Forecasts:** as D1. Nexus is rebuilt as of each deadline, and odds count for the deadline's own round only. There is no injury news, since none was stored historically; availability comes from the minutes model only.
- **Variants (8):** a horizon of 1, 3, 4 or 6 gameweeks, and at most 0 or 1 hit (−4) a week. All use balanced mode, 1,000 simulations and automatic chips. Points are actual and net of hits.
- **Opening squads:**
  - Each season starts every variant from the same squad.
  - Tuning seasons: the phase 5 one-week optimizer's GW1 squad on Nexus walk-forward forecasts (`plan_replay control --tuning`). Nexus stands in for both models in the purchase pool, because the learned model's walk-forward frames are not kept for those seasons.
  - Test seasons: D1's control squads.
- **Choice, on 2023-24 and 2024-25 only:** the variant with the most points over both seasons. Within 1% of the best, the shorter horizon wins, then fewer hits.
- **Test, run once:** the chosen variant on 2025-26 and this season. It replaces D1's setting (horizon 4, no hits) as the phase 4 default only if its total over both test seasons is at least D1's: 2,869 (2,160 + 709). The 95% interval of the difference, resampling gameweeks, is reported. If D1's setting is chosen, the test is D1's own result and nothing changes.
- **Reported, not tuned:**
  - the value of allowing a hit (one hit allowed minus none) at each horizon;
  - transfers, hits and chips used per variant;
  - points per transfer made, as the free-transfer opportunity cost.
- **Not validated here, and listed as such:** the solver's fixed settings. These are the later-week discount (0.9), the transfer margin (0.5), the value of a banked free transfer (1.0), the bench weight and the chip timing. Each needs its own fixed-rule test, chosen on the tuning seasons.
- **Live advice is unchanged:** the phase 4 optimizer stays in shadow. The champion's advisor makes the live decision.
- **Result (6 December 2026): D1's setting stays** (horizon 4, no hits).
  - Tuning seasons (2023-24 and 2024-25; points are actual and net of hits; transfers are players bought outside Wildcard and Free Hit weeks, over 76 gameweeks):

    | Variant | 2023-24 | 2024-25 | Total | Transfers | Hits | Chips played |
    | --- | --- | --- | --- | --- | --- | --- |
    | h1, no hits | 2,319 | 2,205 | 4,524 | 73 | 0 | 4 |
    | h1, one hit | 2,370 | 2,239 | 4,609 | 83 | 9 | 4 |
    | h3, no hits | 2,407 | 2,458 | 4,865 | 70 | 0 | 12 |
    | h3, one hit | 2,403 | 2,461 | 4,864 | 73 | 4 | 12 |
    | h4, no hits | 2,375 | 2,478 | 4,853 | 66 | 0 | 16 |
    | h4, one hit | 2,321 | 2,428 | 4,749 | 78 | 12 | 16 |
    | h6, no hits | 2,404 | 2,527 | 4,931 | 66 | 0 | 16 |
    | h6, one hit | 2,483 | 2,488 | 4,971 | 79 | 13 | 16 |

  - **Choice:** h6 with one hit scored most (4,971). h6 without hits (4,931) is within 1% of it, so the tie-break chose **h6, no hits**.
  - **Test, run once:** 2,822 (2,155 in 2025-26, 667 this season) against D1's 2,869 (2,160 and 709). The difference is −47, with a 95% interval of −213 to +102 when gameweeks are resampled. Both settings bought 44 players outside chip weeks and took no hits. Neither played a chip this season by GW13; automatic chips wait for the end of their window.
  - **Value of allowing one hit, by horizon (tuning seasons):** +85 at h1, −1 at h3, −104 at h4 and +40 at h6.
  - **Points per transfer made (the free-transfer opportunity cost).** Defined as the change in points when one hit a week is allowed, divided by the extra transfers it led to, at the same horizon. Net of hit costs: +8.5 at h1, −0.3 at h3, −8.7 at h4 and +3.1 at h6. Before hit costs: +12.1, +5.0, −4.7 and +7.1. The sign flips between neighbouring horizons, so these runs cannot price a transfer: the season-replay noise (about ±150 points) is larger than any of these effects.
  - **Context, not part of the rule:** the phase 5 one-week optimizer, which uses no chips, scored 2,321 and 2,518 on the same opening squads (4,839). The phase 4 optimizer at horizon 1 scored 315 less, so planning a single week with this solver is the weakest setting; horizons 3-6 all beat the one-week control.
  - **What changes:** nothing. The phase 4 default stays at 4 weeks with no hits, in shadow, and the live advice keeps its no-hits rule. Reports: `plan-replay-{season}-h{horizon}-hits{hits}-chips.json` in the model directory; `python -m fpl_nexus.evaluate.plan_replay r3` reprints the reading.

## Similar players and unusual finishing (blueprint 06; plan fixed 6 December 2026, before any run)

The blueprint's analysis list includes cluster analysis ("group statistically similar players") and anomaly detection ("identify unusually good or bad performances"). Both are reports, not model inputs. `python -m fpl_nexus.models.profiles`.

- **Similar players:**
  - players with at least 450 minutes, described per 90 minutes by numbers that fit their position:
    - goalkeepers: saves, expected goals conceded, BPS;
    - defenders: expected goals and assists, defensive contributions, expected goals conceded, BPS;
    - midfielders and forwards: expected goals and assists, threat, creativity, defensive contributions, BPS.
  - The numbers are standardised within position, and points are left out. Groups come from k-means, with k from 3 to 6 chosen by the silhouette score. Each player's five nearest neighbours are listed.
  - **Check:** describe players from GW1-19 of 2023-24, 2024-25 and 2025-26, and compare second-half (GW20-38) points per 90.
    - Stat neighbours: the gap between a player and his 5 nearest neighbours.
    - Price neighbours: the gap between a player and the 5 same-position players closest in price at GW19.
    - Only players with 450+ minutes in both halves count.
    - Similar players are called similar in output only if the stat-neighbour gap is smaller in each of the three seasons. Otherwise the page says the grouping describes style, not future points.
- **Unusual finishing:**
  - each player's goals against expected goals, and assists against expected assists, this season;
  - flagged when the gap is at least 2 and the Poisson tail probability of a gap that size is below 1%;
  - clubs: goals scored and conceded against expected (the sum of the players' expected goals per match, as in the match model).
  - **Check:** at GW19 of the same three seasons, flag players the same way and compare (goals − xG) per 90 in GW20-38 with GW1-19, pooled per season.
    - "Above expected" flags may say *expect cooling* only if the second-half value is less than half the first-half value in each season.
    - The same test applies to "below expected" and *expect recovery*.
    - Otherwise the flags are shown without a forward-looking label.
- **Amendment before publishing (after the first look at this season's flags):** FPL credits assists that expected assists do not count (rebounds, deflections, won penalties). Over 2023-24 to 2025-26 it gave 1.39 assists per expected assist, while goals matched xG (0.94-1.00). So expected FPL assists are xA × that ratio, computed from those seasons. Unscaled, almost everyone with several assists was flagged. Goals and the historical check are unchanged.
- **Result (6 December 2026):**
  - **Similar players: passed.** In every season, players were closer in second-half points per 90 to their stat neighbours than to their price neighbours, over 250-256 players a season:

    | Season | Stat neighbours | Price neighbours |
    | --- | --- | --- |
    | 2023-24 | 1.345 | 1.391 |
    | 2024-25 | 1.066 | 1.126 |
    | 2025-26 | 1.144 | 1.187 |

    The page calls them similar, with the edge described as small.
  - **Unusual finishing: no forward-looking label.** At the half-season the bar caught 0, 1 and 0 goal finishers, too few to show anything. Flags are shown as facts only.
  - This season: 466 players profiled; 5 flagged, all for assists; no goal or club flags. Silhouette 0.23-0.33 (loose groups).
  - Published daily to `player_profiles`, `club_finishing` and `analysis_checks`; shown on `/nexus/profiles` and player pages.

## Sequence model (blueprint 03, optional; plan fixed 6 December 2026, before any run)

The blueprint lists an LSTM or Temporal Fusion Transformer as an optional experiment after tree models. One fixed design, no tuning:

- **Model:** a GRU (one layer, 32 units) reads each player's last 8 gameweeks of the season, deadline-safe (served bans skipped, as in A4). Per gameweek it sees minutes, points, goals, assists, xG, xA, BPS, saves, fixtures and a played flag. Its final state is joined with the champion's own feature vector, then passed through a dense layer (32 units) to predicted points per fixture.
- **Training:** squared error, Adam, 12 epochs, batch 256, seeds 0, 1 and 2 averaged; trained on 2022-23 to 2024-25.
- **Test:** 2025-26 walk-forward, fine-tuned for 3 epochs on everything known before GW1 and then every 4 gameweeks. The champion refits before every gameweek, so the GRU is at a slight disadvantage.
- **Metrics:** the phase 5 ones on the backtest's core rows: MAE and the pooled top five per position, against learned-hgb-v3.
- **Rule:** it goes forward (as a candidate ensemble input, through the full backtest) only if its MAE is no worse than learned's plus 0.01 and its top five is at least learned's. Otherwise it is rejected and recorded.

**Implementation note (before any result):** the first run produced missing forecasts, because some of the champion's features are missing for some rows and the trees take that natively while a network cannot. The fix, made before any metric was computed: each missing value becomes the training mean, plus a missing flag per feature that is ever missing in training. Forecasts are now saved, and a run with any missing forecast stops instead of being judged.

**Result (6 December 2026): rejected.** On 29,338 core rows of 2025-26:

| | learned-hgb-v3 | GRU |
| --- | --- | --- |
| MAE, all rows | 0.977 | 0.969 |
| MAE, regular starters | 2.295 | 2.298 |
| Pooled top five per position | 4.535 | 4.370 |

The error test passes (slightly better overall, level on regulars) but the top-five test fails: the GRU's top five is 0.165 points lower (95% interval −0.382 to +0.037). It ranks the best players worse, which is what decisions use. The learned forecasts were the cached phase 5 ones, from before A4. Re-judged on 6 December against the A4 champion, with the GRU's saved forecasts and the same rule, it is still rejected: MAE 0.9691 against 0.9755, top five 4.37 against 4.479 (95% interval −0.364 to +0.132). Not used anywhere; `python -m fpl_nexus.evaluate.sequence run` reproduces it (report `data/models/sequence-experiment.json`). Torch is needed only for this experiment and is not a project dependency.

## Football calendar and congestion (D4; plan fixed 6 December 2026, before any data was fetched for a test)

The free football-data.org key arrived on 6 December. Its free tier serves Premier League and Champions League matches from 2023-24 on; the Europa League, the Conference League and the domestic cups are not included, so congestion is only partly visible (clubs in the other European competitions look like clubs without Europe).

- **Data:** `python -m fpl_nexus.ingest.calendar` stores every Champions League match involving a Premier League club (`club_matches`), 2023-24 onward. Clubs are matched to FPL's club codes through each season's Premier League matches (same kickoff, same pairing), never by hand. Requests follow the API's throttling headers (10 a minute).
- **Features** (per player and single fixture, from the club's Premier League and Champions League kickoffs; all dates are published well before the deadline):
  - days since the club's previous match (any covered competition), capped at 14;
  - a Champions League match in the 4 days before the fixture;
  - a Champions League match in the 4 days after it;
  - the club's matches in the 14 days before it.
  Seasons before 2023-24 have no calendar, so the four features are missing there (the boosting handles missing values).
- **Model:** the Nexus minutes classifier (0, 1-59 and 60+ minutes), with its inputs and settings unchanged plus the four features. Nothing is tuned.
- **Test:** the start model's walk-forward (refit every 4 gameweeks, single-fixture rows) on 2024-25 and 2025-26; this season is reported, not judged. "Affected" rows are those with a Champions League match within 4 days before or after the fixture.
- **Rule:** adopt (in Nexus's minutes, which is in shadow) only if
  1. the log-loss gain on affected rows is positive in both seasons, and its 95% interval (both seasons pooled, 1,000 bootstrap draws over gameweeks, seed 0) is above zero; and
  2. the overall log loss is no worse in either season.
  Otherwise it is rejected and recorded.
- **The champion is not touched this week.** Even if D4 passes, adding the features to learned-hgb-v3 is a separate step through its own retrain gate, after the GW15 deadline.

**Result (6 December 2026): rejected.** Calendar stored for 2023-24 to 2026-27 (all 20 clubs matched every season; 32, 46, 69 and 40 Champions League matches). Walk-forward log loss of the 0/1-59/60+ classes:

| Season | Rows | Overall gain | Affected rows | Gain on affected rows |
| --- | --- | --- | --- | --- |
| 2024-25 | 26,555 | +0.0015 | 2,028 | −0.0048 |
| 2025-26 | 28,929 | +0.0018 | 3,298 | +0.0020 |
| 2026-27 (reported) | 9,267 | +0.0013 | 1,305 | +0.0041 |

On the rows the features were meant for, the gain is negative in 2024-25 and the pooled 95% interval is −0.0027 to +0.0013, so condition 1 fails; condition 2 holds. The small overall gain in every season comes from rows without a European match (days since the previous match and matches in 14 days, which also see midweek league rounds). That is a different hypothesis from the one tested; it is not adopted on a second reading. If pursued, it gets its own rule and is judged on gameweeks not yet played. The calendar keeps being collected (`python -m fpl_nexus.ingest.calendar --current`); nothing uses it. Report: `data/models/calendar-check.json`.

## Weekly price changes (plan fixed 6 December 2026, before any run)

The question: at a gameweek's deadline, will a player's price rise, fall or stay over the following week? The nightly version (whether to buy tonight) needs the hourly transfer snapshots collected since 6 December; this weekly version can be tested on past seasons now.

- **Data:** the archive's per-gameweek price, ownership and transfers (FPL's player history, via the vaastav archive), 2021-22 to 2025-26. Checked before writing this plan:
  - transfers for gameweek t are those made before its deadline (GW1 averages 0.5 transfers in, GW2 about 20,800), so they are known at the deadline;
  - the price for gameweek t is recorded after the deadline (around kickoff), so it is never an input;
  - in 92.4% of weeks the price does not move; 5.5% fall, 2.1% rise.
- **Label:** the sign of the change from gameweek t's recorded price to gameweek t+1's: a week that starts a day or two after the deadline. Only consecutive gameweeks are used (blank weeks are dropped).
- **Inputs, all known at deadline t:**
  - this window's transfers in, out and net, each as a share of all managers, and net as a share of the player's owners;
  - the previous window's net share of owners;
  - ownership as a share of all managers;
  - last week's price, its change over the week before, and its change since the season's first gameweek;
  - last gameweek's points and minutes, and points over the last four;
  - the gameweek number.

  "All managers" is the sum of ownership over all players divided by 15.
- **Models:**
  1. the training seasons' class rates (the "no change" baseline);
  2. a multinomial logistic regression on the window's net transfers as a share of owners (the "transfer threshold" baseline);
  3. the candidate: gradient boosting with the minutes classifier's settings, copied, not tuned.
- **Test:** train on earlier seasons only; test on 2024-25 and on 2025-26.
- **Rule:** the candidate's chances are published (shadow, information only) only if, in both seasons, its log loss beats both baselines and the calibration error of its rise and fall chances (ten bins) is below 0.02. Otherwise it is rejected. It cannot affect transfer advice without a further rule.
- **This season** is not part of the test: its stored transfers come from a live snapshot (from GW10), not the archive's per-gameweek history.

**Result (6 December 2026): passed.** Log loss of the three outcomes (lower is better):

| Season | Rows | No change | Transfer threshold | Candidate | Calibration error (rise, fall) |
| --- | --- | --- | --- | --- | --- |
| 2024-25 | 25,443 | 0.311 | 0.280 | **0.187** | 0.003, 0.004 |
| 2025-26 | 27,398 | 0.310 | 0.275 | **0.181** | 0.002, 0.003 |

When it gives a rise 50% or more, 59-65% of those players rose; it flags about a fifth of all risers. The chances are published as information (`price_outlook`, `/nexus/prices`, daily in the training workflow) and do not change the advice.

**Live inputs.** This season's rows come from each player's FPL history (the archive's own source), so they match the training data. The open window uses its transfers so far. **Fix before the first publish was kept:** ownership for the open window first came from FPL's live percentage, which is rounded to 0.1% (thousands of managers); lightly owned players then looked as if they had lost most of their owners, and got fall chances up to 87% that the archive does not support (1.7% for such players). The open window now uses the player's exact owner count from his history plus the window's net transfers. This changed only the live inputs, not the tested model.

## Premium-player diagnosis (audit R2, 6 December 2026)

`python -m fpl_nexus.evaluate.premium` (report `data/models/premium-diagnosis.json`) splits the forecast error for players priced at £10.0m or more at the deadline. It uses single-fixture gameweeks, the backtest's walk-forward forecasts (fingerprinted caches only) and the tuning seasons for Nexus alone. **Diagnosis only: no forecast was changed.**

| Test seasons, £10m+ | Rows (players) | Actual | `learned` bias | `nexus` bias | `ensemble` bias |
| --- | --- | --- | --- | --- | --- |
| 2025-26, all rows | 176 (6) | 3.76 | −0.03 | +0.59 | +0.35 |
| 2025-26, nailed and played 60+ | 44 | 6.32 | −0.62 | +0.15 | −0.28 |
| This season, all rows | 26 (2) | 5.42 | +0.04 | +0.50 | +0.23 |
| This season, nailed and played 60+ | 22 | 6.14 | −0.28 | −0.08 | −0.31 |

"Nailed" means both models gave a 60-minute chance of at least 0.85. Bias is forecast minus actual.

Nexus's points by component, actual minus forecast per match:

| £10m+, Nexus | 2022-23 | 2023-24 | 2024-25 | 2025-26 | This season |
| --- | --- | --- | --- | --- | --- |
| Bonus | −0.05 | −0.11 | −0.16 | −0.34 | −0.36 |
| Goals | +0.03 | −0.17 | −0.20 | −0.27 | +0.46 |
| Assists | +0.10 | +0.09 | +0.06 | +0.09 | −0.56 |
| Team goals, match model / actual | 396 / 412 | 309 / 330 | 309 / 285 | 328 / 305 | 48 / 41 |
| Goals / actual xG | (xG incomplete) | 46 / 47.9 | 69 / 68.5 | 49 / 49.9 | 15 / 13.6 |

Findings:
- **The champion has no unconditional bias on premium players.** The reported under-forecast "when they appear" is mostly a comparison artefact: a forecast that includes the chance of not playing, set against outcomes from games played. For nailed starters who did play 60 minutes, it is low by 0.62 (44 rows) and 0.28 (22 rows). Those are captaincy candidates, but the samples are too small to justify a correction.
- **Nexus's bonus is too high for £10m+ players in every season**, and increasingly so. The likely cause is the price-based bonus prior kept on 6 December, which acts on exactly the top of the price range. Nexus runs high overall on these players (+0.5 a match in both test seasons).
- **No stable bias** in team goals, the goal share or finishing: each swings both ways across seasons, and goals track xG from 2023-24 on.
- Availability is calibrated within 0.05, except this season's 60-minute rate for the two premium players: 0.91 forecast, 0.96 actual, 26 rows.
- **Next (hypothesis, not applied):** a fixed-rule test of a cap or extra shrinkage on the price-based bonus prior for the top price band. Settings would be chosen on 2022-23 to 2024-25 bonus deviance only, then judged by the unchanged backtest rule. Nothing player-specific.
- **Follow-up (6 December 2026): not pursued.** Before writing the rule, the actual bonus per 90 minutes of £10m+ players was checked by season: 0.83, 0.90, 1.10, 0.83 and 0.93 (2022-23 to this season). That swing between seasons is as large as the gap, and 2024-25 was the high season, so a prior that includes it overshoots the next two. A cap sized on 2022-23 to 2024-25 would face over-forecasts of only 0.05 to 0.16 there and could not be told apart from noise. Sizing it on 2025-26 or this season would tune on the test seasons, which the rule forbids. Nothing changes. The live gap is measured from GW15 by the ledger (Nexus is a source), and the ensemble, which takes Nexus's bonus as one input, already runs lower on these players (+0.35 and +0.23 against Nexus's +0.59 and +0.50).

## Blueprint coverage (December 2026)

Every section of the blueprint, mapped to what exists. ✅ built and validated, ◐ partly built, ✗ not built yet. Paid services are replaced by free equivalents (see "Free stack").

| Blueprint section | Status | Where, or what is missing |
| --- | --- | --- |
| 01 Architecture: ingest, storage, ML, optimization, dashboard | ✅ | `ingest/`, Supabase, `models/`, `simulate/`, `optimize/`, `web/` |
| 01 Architecture: LLM and agent layer, FastAPI orchestrator | ◐ | Deterministic supervisor and steps (`agents/brief.py`); Codex and Ollama for news and critique; no separate API service (the website reads Supabase directly) |
| 02 Data: FPL API, historical archive, xG/xA | ✅ | Live ingest and the archive; FPL's own xG replaces Understat (same events, free, already joined) |
| 02 Data: injuries, club news, press conferences, journalists | ◐ | Stored RSS headlines (5 outlets) and FPL status changes with sources (`news/`); press conferences and journalists' posts are not collected |
| 02 Data: market-implied probabilities | ✅ | football-data.co.uk pre-closing odds, deadline-checked, blended into the match model (`ingest/odds.py`, `fixture_odds`) |
| 02 Data: StatsBomb event data, community sentiment | ✗ | StatsBomb's open data does not cover the current Premier League; sentiment is low-trust and left out |
| 03 ML: gradient boosting, start probability, Poisson, ensemble | ✅/◐ | `learned-hgb-v3`; Nexus minutes classifier; Poisson match model; `nexus-ensemble-v1` in shadow (failed the top-five test) |
| 03 ML: Bayesian models | ◐ | Empirical-Bayes shrinkage of every rate towards price and position priors |
| 03 ML: LSTM or Temporal Fusion Transformer | ✅ (rejected) | A GRU over each player's last 8 gameweeks, tested under a fixed rule: MAE 0.969 against 0.977 but top five 4.37 against 4.54, so rejected (`evaluate/sequence.py`, see "Sequence model") |
| 03 Features: xG/xA per 90, rolling 3/5/10, home/away, opponent strength, fixture difficulty, substitution patterns, defensive contributions | ✅ | `advisor/features.py`, `models/players.py` |
| 03 Features: days since last match, recent minutes load | ◐ | Days since last appearance and recent minutes; Champions League congestion tested (D4) and rejected; the Europa and Conference Leagues and the cups are not in any free source |
| 03 Features: finishing quality | ✗ | Tested for the elite under-forecast and rejected (see the ensemble section) |
| 03 Features: penalty and set-piece duties, injury history, competition for places, manager tenure | ◐ | Set-piece order and news snapshotted from 6 Dec 2026 (`player_snapshots`); features need weeks of history before they can be tested |
| 03 Expected points by component, configurable scoring by season | ✅ | `models/components.py`, `models/scoring.py` (reproduces FPL's totals) |
| 03 Keep point estimate, distribution, minutes, availability and model version | ✅ | Prediction ledger, `nexus_outlook` |
| 04 LLMs for news extraction, RAG with pgvector, source logging | ✅ (shadow) | Ollama extraction with code checks, pgvector embeddings, hybrid retrieval, `ask` with checked citations (`news/`) |
| 05 Multi-agent system with a supervisor and verification | ✅ | `python -m fpl_nexus.agents brief`: freshness, champion, challengers, decision by model, market, news, minutes and verification steps; an optional model critique stored as opinion (`docs/decision-engine.md`) |
| 06 Monte Carlo, risk, scenario and sensitivity analysis | ✅ | `simulate/` (10,000 correlated gameweeks), safe/balanced/aggressive plans; the brief's `--sensitivity` what-ifs (each starter missing a week, out long-term or rotated, through the champion's full decision; `agents/sensitivity.py`) |
| 06 SHAP explanations, clustering, anomaly detection | ✅ | TreeSHAP for the champion and the shadow ensemble, and Nexus scoring parts, per player on player pages and `/nexus/accuracy` (`evaluate/explain.py`); similar players (k-means and nearest neighbours, checked against price neighbours) and unusual finishing (Poisson tails) on `/nexus/profiles` (`models/profiles.py`) |
| 07 MILP squad optimization: budget, positions, club limit, captain, free transfers, hits, chips, 1-6 weeks | ✅ | `optimize/` with an independent legality replay |
| 08 Dashboards: my team, player explorer, transfer planner, captaincy, fixtures, differentials, chips, model performance, live gameweek | ✅ | Next.js site (`/squad`, `/players`, `/planner`, `/lab`, `/fixtures`, `/transfers`, `/nexus/accuracy`, `/live`) |
| 08 Dashboards: injury and rotation page, mini-league analytics, AI assistant | ◐ | `/nexus/minutes` (start chances and club rotation), `/nexus/news` (injuries and news), `/nexus/decision` (the brief and what-ifs); `/leagues/[id]` shows standings, rival gaps and rival swings (rivals' picks after each deadline); the assistant is the `news ask` command, not a web page: answering on the site would need a hosted model, and free hosting cannot run one |
| 09 Rotation intelligence (start / sub / no appearance) | ✅ | Nexus minutes model; calibrated on held-out seasons |
| 09 Rank gain, differentials | ◐ | Differential strategy and ownership tilt; top-10k effective ownership and rank odds (`advisor/field.py`, D3), whose pre-deadline estimate failed validation and is not used |
| 09 News credibility | ✅ (shadow) | Independent sources weighted by reliability; FPL decides; contradictions flagged (`news/extract.py`) |
| 09 Manager DNA | ◐ | Club rotation profiles on `/nexus/minutes`: XI changes from the previous league match, players used, starters off before 70 minutes, substitutes per match (`models/rotation.py`, `club_rotation`, refreshed daily in CI). Each club's coach is recorded from 6 Dec 2026 (football-data.org, `club_coaches`), and a recorded change splits the profile at the new coach's arrival (audit R12). Descriptive only, not a model input. Formations and tactical positions are in neither free source |
| 09 Price change predictor | ✅/◐ | Weekly model passed its fixed rule (log loss 0.187 and 0.181 against 0.280 and 0.275 for a transfer threshold; `models/prices.py`, `/nexus/prices`). The nightly version needs the hourly transfer flow collected since 6 Dec 2026 (`player_transfer_flow`) |
| 09 Counterfactuals, AI debate | ✅ | Counterfactuals: the decision ledger scores rolling, the rejected options (briefs saved from 6 Dec 2026; before that only their moves were stored, audit V5) and the hindsight best XI (regret), and the brief's `--sensitivity` what-ifs rerun the decision without each starter. Debate: `--debate` has a model argue against the recommendation, then answer point by point from the same data; both are stored as opinion and cannot change the decision (`/nexus/decision`) |
| 09 Self-improving predictor | ✅ | Daily retraining in GitHub Actions and the ledger scoring every finished gameweek |
| 10 MLOps (free stack): CI/CD, containers, scheduled retraining, database, hosting | ✅ | GitHub Actions, Docker, Supabase, Vercel |
| 10 Experiment tracking, data-quality suite, monitoring | ✅ | `evaluate/monitor.py` daily in CI: ledger and decision scoring, freshness, data quality, drift (PSI), disagreement and bias, with CI annotations; JSON reports and the experiment table in `docs/model-evaluation.md`; no MLflow; the append-only `experiment_log` (every fixed-rule run records itself; `/nexus/accuracy`) |
| 11 Evaluation metrics (MAE, RMSE, Brier, log loss, Spearman, calibration, captaincy, transfer ROI, cumulative points) | ✅ | `evaluate/backtest.py`, `evaluate/ledger.py` |
| 11 Baselines: highest scorers, recent form, FPL's pre-deadline expected points, no transfers | ✅/◐ | All in the backtest except FPL's forecast, which is in the ledger from GW15 (the archive's copy leaks results) |
| 11 Ablation of LLM news | ◐ | Harness built with the mechanism and rule fixed (`python -m fpl_nexus.evaluate.ablation news`); waiting for 12 qualifying gameweeks from GW16 |
