# FPL Nexus model evaluation

How models are judged, what counts as evidence, and every experiment so far, kept and rejected. The roadmap holds the full tables. This page holds the rules and the record.

## Principles

1. **The champion advises until a challenger passes a rule fixed before its test.** The champion is `learned-hgb-v3` with `advisor/optimizer.py`. Rules are never relaxed because a preferred model fails.
2. **Deadline safety.** Every forecast in an evaluation uses only what was known before that gameweek's deadline. Fits are refitted walk-forward, and odds and snapshots are checked against the deadline.
3. **Tune on old seasons, test on new ones.** Settings are chosen on 2022-23 to 2024-25. 2025-26 and this season are test seasons, but both have now been looked at several times. They are development evidence, not pristine tests.
4. **The ledger is the clean test.** From GW15 of 2026-27, every source's forecast is stored before the deadline and scored after it. No design decision has seen those gameweeks.
5. **Decisions over averages.** A lower average error does not justify a switch if the top picks, captains or transfers get worse.

## Status ladder

Planned → Implemented → Tested → Historically validated → Prospectively validated → Promoted. Definitions are in [nexus-gap-analysis.md](nexus-gap-analysis.md).

## Metrics

| Question | Metric | Where |
| --- | --- | --- |
| How far off are point forecasts? | MAE, RMSE, bias (all players; regular starters) | `evaluate/backtest.py`, `evaluate/ledger.py` |
| Does it rank players well? | Spearman rank correlation per gameweek | backtest |
| Are the top picks good? | Actual points per pick of the top five per position each week | backtest (`advisor.evaluation`) |
| Are captains good? | Actual points of the top pick among regular starters | backtest |
| Are the probabilities right? | Brier score, log loss, calibration error (10 bins) | match model, minutes, simulation |
| Are ranges honest? | Share of actual points inside the 10-90% range (target 80%) | `simulate evaluate` |
| Does it make better decisions? | Season replay points under one fixed rule (no hits, no chips) | backtest |
| Is a gap real? | 95% interval from resampling whole gameweeks | everywhere |

## Promotion rule (fixed 6 December 2026, unchanged since)

A candidate replaces `learned-hgb-v3` only if, over 2025-26 and this season, it has **all three** of:
1. more replay points in total;
2. a pooled top five per position at least as high;
3. average error no more than 0.01 worse in either season.

A different rule may be adopted only if it is written here first, with its reason, and then tested on gameweeks not yet played.

## Prospective check (fixed 6 December 2026, before any ledger gameweek was scored)

The ledger's gameweeks (GW15 onwards) are the only ones no design decision has seen. `python -m fpl_nexus.evaluate.prospective` applies the same three tests to them alone:
1. a replay from a fresh £100m squad at the first ledger deadline (the phase 5 replay rules otherwise) scores more points than `learned`'s;
2. the pooled top five per position return at least as much as `learned`'s;
3. the average error is no more than 0.01 worse.

- It reports nothing until **10 ledger gameweeks** are scored. Until then the status is "waiting".
- A challenger that passes all three is **prospectively validated**. That is a status, not a promotion: promotion still follows the rule above. Changing the promotion rule, for example to let a prospective pass outweigh a narrow historical miss, is the user's decision and must be written here first.
- Forecasts are used as recorded before each deadline, availability included, for every source alike.
- **Qualifying gameweeks (added 6 December 2026, before any ledger gameweek was played; audit V3).** "Scored" means *qualifying for the pair compared*. A gameweek qualifies for a source when:
  - its results are complete;
  - the source's forecast was recorded before the deadline, with a model version;
  - the forecast covers at least **95%** of the players who played.

  A challenger is judged against `learned` on the gameweeks that qualify for both, and only on the player-gameweeks both forecast. Rows where either is missing are counted and reported, never scored as zero. Both replays buy from the same pool and skip non-qualifying weeks. The minimum stays 10 qualifying gameweeks per pair; finished calendar weeks do not count on their own.

## Experiment record

| Date | Experiment | Tuned on | Result | Decision |
| --- | --- | --- | --- | --- |
| 5 Dec | Match model (Poisson, time decay, 75% xG) | 2022-25 | 2025-26 held out beats the league average on goals, results and clean sheets | Kept (shadow) |
| 5 Dec | Nexus components | 2022-25 | Level with learned (MAE 0.967 against 0.976 in 2025-26) | Kept (shadow) |
| 5 Dec | Monte Carlo simulation | 2022-25 | 80% interval coverage on both test seasons; hauls 6% low | Kept (shadow) |
| 6 Dec | Bonus prior from price | 2022-25 | Slightly lower error in all four seasons | Kept |
| 6 Dec | Precision club scaling, prior-only scaling, price-based BPS rate | 2022-25 | No gain | Rejected |
| 6 Dec | Phase 5 backtest: nexus, blend | – | Top five 4.33 and 4.501 against 4.514 | No switch |
| 6 Dec | Finishing skill (goals minus xG, shrunk) | 2022-25 | Goal deviance worse at every strength | Rejected |
| 6 Dec | Price-sloped goal conversion | 2022-25 | Goal deviance worse; slopes unstable | Rejected |
| 6 Dec | Nexus ensemble (3 settings) | 2023-25 | Chose ensemble-smoother; test top five 4.40 against 4.51 | No switch |
| 6 Dec | Bookmaker odds in the match model (weights 0-1) | 2022-25 | Weight 0.75; 2025-26 goals log loss 1.449 → 1.435 | Kept (shadow) |
| 6 Dec | Backtest with odds | – | Ensemble top five 4.512 against 4.514; replay 2,765 against 2,688 | No switch (fails by 0.002) |
| 6 Dec | Start model (start, bench, none; 60+ given a start) | Copied settings | Minutes log loss equal to the classifier; start calibration error 0.005-0.010 | Start chances published (shadow); classifier kept in Nexus |
| 6 Dec | Simulator: goal-share rate uncertainty (k = 4, 8, 16) | 2023-25 | Hauls fell slightly at every k | Rejected |
| 6 Dec | Simulator: BPS offsets by position | 2023-25 | 2025-26 bonus GKP −4%, DEF −3%, MID −2%, FWD +11% (bound 10%) | Rejected |
| 6 Dec | Phase 4 optimizer season replay (D1) | – | Planning +33 (−136 to +203), chips +69 | Preferred by the fixed reading; not significant; shadow |
| 6 Dec | Champion: skip suspension weeks in the history (A4) | Same tuning procedure | 2025-26 MAE 0.976 → 0.965, lift 0.508 → 0.499; this season MAE 1.162 → 1.157; first match after a ban MAE 2.43 → 2.05 | Adopted (gate passed) |
| 6 Dec | Top-10k EO for GW14 estimated from the same 500 managers' GW13 picks (D3) | – | Mean absolute error 23.8 against a bound of 5 (75 Free Hits; captaincy moved) | Failed: report only, not used in advice |
| 6 Dec | Similar players: stat neighbours against price neighbours, second-half points per 90 | – | Closer in all three seasons (1.07-1.35 against 1.13-1.39) | Passed: shown as similar (report) |
| 6 Dec | Unusual finishing: do flagged gaps close in the second half? | – | 0, 1 and 0 flagged players at GW19 | Untested: flags shown without a forward label |
| 6 Dec | Sequence model (GRU) on 2025-26 | none (fixed design) | MAE 0.9691 vs 0.977; top five 4.37 vs 4.535 | Rejected |
| 6 Dec | Football calendar in the minutes classifier (D4) | none (fixed design) | Affected-row log-loss gain 2024-25 -0.0048, 2025-26 0.00204 (95% -0.00267 to 0.0013); overall 2024-25 0.00148, 2025-26 0.00179 | Rejected |
| 6 Dec | Weekly price changes (gradient boosting) | none (copied settings) | 2024-25: log loss 0.18731 vs no-change 0.31146, threshold 0.2797; 2025-26: log loss 0.18127 vs no-change 0.30992, threshold 0.27468 | Passed: publish chances (shadow, information only) |
| 6 Dec | Odds timing sensitivity (audit V2): fixed match model with estimated, conservative (+24 h) and no odds | none (fixed settings) | 2025-26 goals log loss 1.4350 estimated, 1.4498 conservative, 1.4491 none; 2026-27 1.4766, 1.4730, 1.4730; usable odds 373/10/0 and 137/0/0 | Historical odds gain depends on the schedule estimate: labelled reconstructed; live odds kept (downloaded before the deadline) |
| 6 Dec | Backtest rerun against the A4 champion (audit V4, R1) | none (fixed rule) | Pooled top five: learned 4.486 (was 4.514), nexus 4.464, ensemble 4.439, blend 4.409; replay: learned 2,769 (was 2,688), nexus 2,767, ensemble 2,827, blend 2,885; old and shared lineup scoring identical in every week | No switch: every challenger fails the top five (the ensemble by 0.047, not 0.002) |
| 6 Dec | Sequence model (GRU) on 2025-26, re-judged against the A4 champion | none (fixed rule) | MAE 0.9691 vs 0.9755; top five 4.37 vs 4.479 (saved forecasts, same rule) | Rejected (unchanged) |
| 6 Dec | Simulator line-ups: each position sampled apart (audit R7) | none (fixed design) | Position-count distance 0.380 → 0.270, 0.365 → 0.236, 0.416 → 0.187; impossible draws 0.85% → 3.76%, 1.91% → 5.50%, 1.68% → 4.50% (2024-25 to this season) | Rejected |
| 6 Dec | Simulator line-ups: position-ordered blocks (audit R7) | none (fixed design; tested on unseen 2022-23 and 2023-24) | Distance 0.530 → 0.323 and 0.440 → 0.243; impossible draws unchanged; coverage 80.52% → 80.49% and 79.92% → 79.76%, blank and haul errors slightly smaller | Adopted in the simulator (forecasts unchanged) |
| 6 Dec | Optimizer horizon and hits (audit R3) | 2023-25 | Chose horizon 6, no hits (4,931, within 1% of the best: 4,971 with one hit); test 2,822 against D1's 2,869 (−47, 95% −213 to +102) | D1's setting stays (horizon 4, no hits); shadow |
| 6 Dec | Premium-player diagnosis (audit R2) | none (diagnosis) | £10m+ rows, 2025-26 / this season: learned bias −0.03 / +0.04, nexus +0.59 / +0.50; nailed starters who played 60: learned −0.62 / −0.28; Nexus bonus too high in all five seasons (0.05 to 0.36 a match) | Diagnosis only, nothing changed; the premium bonus prior goes to a fixed-rule test on 2022-25 |
| 7 Dec | Mini-league simulation after the deadline (audit R6) | none (fixed design) | GW2-14, 440 pairs: Brier 0.2044 vs independent normal 0.2050; bin 0.4-0.6 predicted 0.497, observed 0.603 (180 pairs); other qualifying bins within 0.03 | Failed (calibration): not shown |
| 7 Dec | Mini-league simulation before the deadline (audit R6) | none (fixed design) | GW2-14, 427 pairs: Brier 0.2171 vs independent normal 0.2157; bin 0.4-0.6 predicted 0.497, observed 0.609 (197 pairs) | Failed: not shown |
| 7 Dec | Simulator keepers: 60-minute chances scaled to sum to 0.99 per club-match (audit R7) | none (fixed design; target from 2022-23) | Keeper Brier 0.04242 → 0.04183, 0.04937 → 0.04883, 0.03264 → 0.03217, 0.02205 → 0.02073 (2023-24 to this season); two-keeper draws about 2% → 0; coverage 80.49% → 80.43% and 79.76% → 79.85%, rate errors within 0.01 | Adopted in the simulator (forecasts unchanged) |

## Experiment tracking

- MLflow is not adopted; at this scale a table does the job. Every evaluation writes a JSON report to the model directory (`nexus-backtest.json`, `match-model-report.json`, `nexus-ensemble-selection.json` and others).
- `experiment_log` is the single append-only log (`python -m fpl_nexus.evaluate.experiments list`). The rows of the table above were copied in with `backfill`. Fixed-rule runs (D3 validation, the profile checks and the sequence model) record themselves, with the commit that ran them. Entries are never edited: a changed decision is a new entry. It is shown at `/nexus/accuracy`.
- Every decision is recorded in this table and in the roadmap, rejected ones included.
- Forward results are stored automatically: `ledger_scores` (forecast accuracy per source and gameweek), `decision_scores` (each brief's points and regret) and `monitor_runs` (health checks), by `python -m fpl_nexus.evaluate.monitor run`, daily in CI.
- A local MLflow server would add a service to keep running without changing any decision. Revisit it if the number of experiments grows past what this table can hold.

## Ablations

| Added information | Measured on | Effect |
| --- | --- | --- |
| Bookmaker odds (match model) | Match gate, 2025-26 | Goals log loss −0.014, result log loss −0.020, clean-sheet Brier −0.004 |
| Bookmaker odds (Nexus) | Backtest, both seasons | Top five 4.330 → 4.464; replay 2,715 → 2,766 |
| Bookmaker odds (ensemble) | Backtest, both seasons | Top five 4.404 → 4.512; replay 2,723 → 2,765 |
| Team news | – | Not measurable yet. Snapshots began on 6 December 2026, and an ablation needs 10 or more gameweeks of stored news |

### Final audit reruns

The fixed match model was rerun against a read-only export of warehouse football data. The results below are goals log loss, with the number of matches using odds in parentheses. The match report is `data/models/match-odds-timing-v2.json`.

| Timing mode | 2025?26 | 2026?27 to date |
| --- | ---: | ---: |
| Strict observed, recorded fixture schedule | 1.4491 (0) | 1.4684 (0) |
| Reconstructed, publisher schedule estimate | 1.4350 (373) | 1.4726 (140) |
| Conservative reconstruction, estimate plus 24 hours | 1.4498 (10) | 1.4684 (0) |
| No odds | 1.4491 (0) | 1.4684 (0) |

The strict sample had no eligible observed odds, so its results equal the no-odds baseline. The 2025?26 improvement under estimated timing is sensitive to the timing assumption. The earlier Nexus and ensemble odds figures above also used reconstructed odds. No independently verified odds benefit is established.

The historical price rerun used the frozen gradient boosting settings and historical acceptance rule. On 2024?25 and 2025?26, candidate log loss was 0.18731 and 0.18127 against transfer-threshold loss of 0.27970 and 0.27468. These are match-history targets. The archive exposes match kickoff time and a price value. Its source does not establish a precise timestamp for each price reading at the gameweek deadline. The observed prospective target is the price difference between the last complete same-day observations within two hours before successive deadlines, with the first reading at or after the forecast cutoff. Scoring reports missing observations and sample coverage. The isolated run had no prospective price outcomes. [Archive data dictionary](https://github.com/vaastav/Fantasy-Premier-League/blob/master/DATA_DICTIONARY.md) ? [Premier League price timing](https://www.premierleague.com/en/news/4661030)

#### Deterministic forecast ? optimizer rule

Use the first ten completed gameweeks with same-run immutable learned, Nexus and ensemble forecasts, matched fixture schedules and player prices, equal availability inputs, and a verified pre-deadline squad with known bank, selling prices and free transfers. Each cell receives the same squad and common candidate pool at each deadline. The test scores its first decision with the FPL scoring rules. It uses no chips, no hits and no simulations. It compares the existing single-deadline champion squad solver with the existing advanced balanced solver over up to four gameweeks.

| Cell | Forecast | Optimizer |
| --- | --- | --- |
| A | Learned | Champion |
| B | Learned | Advanced |
| C | Nexus | Champion |
| D | Nexus | Advanced |
| E | Ensemble | Champion |
| F | Ensemble | Advanced |
| G | Equal-weight learned and Nexus blend | Advanced |

Report paired net points and gameweek-resampled 95% intervals. B?A, D?C and F?E measure optimizer differences with forecasts fixed. C?A and E?A measure forecast differences with the champion optimizer fixed. D?B, F?B and G?B measure forecast differences with the advanced optimizer fixed. The result cannot promote a model independently of its existing gates. Running `python -m fpl_nexus.evaluate.decision_ablation` on the isolated export returned zero eligible weeks. Risk-aware variants remain pending comparable source-specific distributions.

For squad-changing chips, the next-gameweek bank and free transfers are part of the counterfactual. Free Hit restores the pre-window squad and bank. Saved free transfers reset under pre-2024?25 rules and carry through the chip from 2024?25 onward. The subsequent comparison scores precommitted lineups with no further moves. [Pre-2024?25 Free Hit rules](https://www.premierleague.com/en/news/1095382) ? [2024?25 rule change](https://www.premierleague.com/en/news/4058895)

The fit may consume provisionally completed fixtures. Its current-season deployment evaluation and prospective comparisons use finalized gameweeks. Each new fit records whether its latest week was final and a signature of that week's player identities, points and minutes. A revised signature or a change to final status triggers the next scheduled refresh even if the gameweek number is unchanged.

#### Bagged boosting and extra trees (25 December 2026)

Six candidates were compared on 2023-24 and 2024-25 only: the champion's settings, a committee of its five candidate settings, five column-sampled boosting fits averaged, a two-stage 60-minute model, extra trees, and the average of the bagged fits and extra trees. The last had the lowest error on regular players and was tested once on 2025-26 and on this season's first 16 gameweeks, refitted each week. 2025-26 has served as a test season before.

| Test | Regular-player RMSE, champion → blend | Top five per position, champion → blend |
| --- | --- | --- |
| 2025-26 | 3.1017 → 3.0951 | 4.354 → 4.358 |
| 2026-27, GW1-16 | 3.1581 → 3.1511 | 4.497 → 4.372 |
| Pooled difference (95%) | squared error −0.042 (−0.067 to −0.018) | −0.034 (−0.153 to +0.081) |

The rule, fixed before any result, needed lower error and a top five that did not fall. Error passed; the top five did not. **Rejected: the champion is unchanged.**
