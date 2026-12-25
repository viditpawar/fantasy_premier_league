# FPL Nexus decision engine

How a gameweek recommendation is made, checked and stored. Status: **implemented and tested** (6 December 2026). The recommendation itself comes from the champion, `learned-hgb-v3` with the advisor's optimizer. Every Nexus model stays in shadow until it passes the backtest in `docs/model-evaluation.md`.

```bash
python -m fpl_nexus.agents brief --state current-state.json             # print the brief
python -m fpl_nexus.agents brief --state current-state.json --save      # store it as a draft: the website shows no recommendation
python -m fpl_nexus.pipeline run deadline --state current-state.json   # publish: sets the readiness the website requires
python -m fpl_nexus.agents brief --state current-state.json --critique  # add a model's critique (opinion only)
python -m fpl_nexus.agents brief --state current-state.json --sensitivity  # what-ifs for every starter (~3 min)
python -m fpl_nexus.agents brief --state current-state.json --debate       # a two-sided model debate (opinion only)
```

Nothing in the engine logs in to FPL or makes a transfer. The brief is advice to act on by hand.

## The steps

A supervisor (`agents/brief.py`) runs eight steps in order. Each step returns a status: `ok`, `warn`, `skipped`, `error` or `fail`. A step that raises an error is recorded, and the others still run.

| Step | What it does | Decides? |
| --- | --- | --- |
| freshness | Ages of the FPL ingest, champion predictions, odds, news and ledger forecasts; whether the last gameweek is finished | No: flags |
| champion | The advisor's decision (`advisor.context.build_context`): transfers, XI, bench, captain, vice-captain, chips | **Yes** |
| challengers | Nexus, the ensemble and FPL's own forecast for the same 15 players, from the ledger | No: flags gaps of 1.5+ points and captain disagreements |
| decisions | Nexus's and the ensemble's forecasts through the champion's own decision rules: the call each would make, and both calls valued under both forecasts (audit R9) | No: flags a different transfer or captain |
| captaincy | The captain, the vice-captain and the next best starter side by side: every forecast, the simulated range, start chance, bookmakers' club goals and the season record | No: `warn` when the forecasts do not all rank the captain first |
| market | Bookmaker odds (deadline-checked) against the match model for each starter's fixture | No: flags gaps of 10+ percentage points |
| news | Stored news signals (last 4 days) for the squad and incoming players | No: flags out or doubt on a starter or incoming player, and contradictions |
| minutes | The start model's chances for the 15 players | No: flags starters below 60% |
| verify | Legality and safety of the recommendation | **Can block** |

## How the champion chooses

The same rules as the advisor, applied without a chat model:

1. **Candidates:**
   - single transfers that gain at least 1.5 predicted points over the horizon (four gameweeks) and at least 0.25 next gameweek;
   - free-transfer plans that gain at least 1.5 per transfer and at least 0.25 next gameweek.
   The evidence check has already removed unsupported buys, and points hits are never proposed. A gain is the best XI plus the captain's second score, summed over the horizon, against keeping the squad: selling the captain loses his armband, and buying a better captain gains one. (Before 6 Dec, single transfers left the armband out while plans counted it, so selling the captain looked about 3.8 points better over four weeks than it was.)
2. Compare the candidates across transfer counts. Each extra transfer must add more than the existing 1.5-point margin to justify using it. This ranking rule leaves the reported forecast unchanged. The four-week comparison holds both squads fixed and gives no projected value to making later transfers, so the brief shows the gain for the coming gameweek separately.
3. With no candidate, roll the free transfers.
4. The XI, bench and captain are the advisor's for the chosen squad. A preferred captain set in the state file keeps the armband unless both challengers also rate the rival higher (then the usual 1.0-point margin applies) or the current model puts the rival more than 2.0 points ahead. This is a judgment rule, not a backtested one: in 2023-26 deadline forecasts the current model under-forecast the usual premium captain by about 1.3 points a match, but the samples of close calls are small. Chips are the advisor's chip advice.

## What verification checks

**Failures block the brief** (status `blocked`):
- a squad that breaks FPL's shape (2/5/5/3), or a move that puts a fourth player from one club in the squad;
- a lineup that breaks FPL's formation rules or misses a player;
- a negative bank;
- more transfers than free transfers;
- no captain, or the same captain and vice-captain;
- a starter FPL lists as unavailable;
- a buy that fails the evidence check;
- a deadline that has passed.

**Warnings** (status `check`):
- a starter below a 100% chance of playing;
- a starter one booking from a ban;
- three or more starters in one match;
- an unconfirmed squad or free-transfer count.

## Brief status

- `ready`: every step is `ok` or `skipped`.
- `check`: verification passed, and at least one step has something to look at.
- `blocked`: verification failed, or the champion could not run.

## The model's critique (optional)

`--critique` sends a compact copy of the brief to ChatGPT through the Codex CLI (`gpt-6.2-astra` by default, `FPL_CODEX_MODEL` to change it). If Codex is missing it falls back to the local Ollama model. The prompt says:
- use only the data given;
- invent nothing;
- name risks the checks missed.

The critique is stored beside the brief, labelled opinion. It never changes the recommendation. A brief without a critique is complete.

## The debate (optional)

`--debate` runs two rounds on the same compact brief the critique sees. Both use Codex (`gpt-6.2-astra`) by default, falling back to the local model:
1. the strongest honest case against the recommendation, at most five numbered points, each citing its figures;
2. an answer to each point from the data alone, conceding what the data supports and naming the points that should change the decision, if any.

Both are stored beside the brief, labelled opinion, and shown side by side at `/nexus/decision`. They cannot change the recommendation.

## Sensitivity (optional)

The blueprint asks how injuries or rotation affect decisions. `--sensitivity` (`agents/sensitivity.py`) puts each starter in the recommended XI through three what-ifs:
- misses the coming gameweek;
- out across the planning horizon;
- rotation risk, at 60% of normal output across the horizon.

Each what-if is applied the way checked team news would be. The item is marked with a reserved `.invalid` link and never enters the news store. The champion's full decision then runs again. The step stores, for each what-if:
- the changed recommendation (moves, captain, new starters);
- the predicted points for the coming gameweek lost after that best response.

It reports what the champion would do; it does not change the saved recommendation. On the website it is the "What if a starter drops out?" table at `/nexus/decision`.

## Decision by model (audit R9)

Player-level gaps do not say whether a challenger would act differently. The `decisions` step answers that. For Nexus and the ensemble, it reads the ledger's last forecasts for this deadline (every week of the horizon) and runs the champion's full decision again with them. The squad, bank, free transfers, evidence check and transfer bar stay the champion's, so only the forecasts differ. FPL's own forecast covers one gameweek, too short for a four-week decision, so it is left out. Forecasts that miss a current player or a week of the horizon are refused rather than read as zero.

Both calls are then valued under both sets of forecasts, the way the advisor values its plans: the best XI plus the captain's second score over the horizon, against keeping the squad. The step stores, for each challenger:
- its call (moves, captain and vice);
- its call valued by its own forecasts and by the champion's, with whether it clears the advisor's bar and which incoming players the champion's evidence check would not buy;
- the champion's call valued by its forecasts.

The challengers spread their forecasts more widely than the champion, so a model's gains are compared with its own, not across models. A call that every model values above zero is the robust one. The step is `warn` when a challenger would make different transfers or pick another captain, and it never changes the recommendation. On the website it is the "Same rules, different forecasts" table at `/nexus/decision`.

## Storage

Table `gameweek_briefs` keeps one row per saved run: season, gameweek, generation time, status, champion model, headline and the brief as JSON. Earlier briefs for a gameweek stay as the decision history. The table holds no account identifiers. It has public read access, like the advisor's saved suggestions, for the website.

After each gameweek, `python -m fpl_nexus.evaluate.monitor run` (daily in CI) scores the last brief saved before the deadline. It stores the recommended XI's points with automatic substitutions, the hindsight best XI from the same 15, the regret between them, and the manager's actual score, in `decision_scores`. This is the decision ledger shown at `/nexus/decision`.

For a read-only review, run `python -m fpl_nexus.evaluate.monitor review --gameweek 15`. The review compares the saved lineups and, where eligible, replays them with the manager's actual captain. Conditional final briefs can be replayed for review. Only actionable final briefs count toward the model's performance record.

## Inputs a person must supply

- **A current state file** (`--state`), captured within the last 24 hours: squad, selling prices, bank, free transfers, chips. `local/build_state.py` builds one from public FPL data. Free transfers cannot be read from the public API, so confirm them in the app. A state file with `"free_transfers_confirmed": false` produces a warning.
- Without a state file, the brief uses the last locked squad. It warns that funds and free transfers are unknown.

## Limits

- The champion ignores news. The news step can only flag, because the effect of news has not been measured yet (see the roadmap, phase 6).
- Challenger forecasts come from the ledger, which CI records daily. A brief run before that day's run compares with the previous day's forecasts.
- Market odds appear on Tuesday and Friday afternoons. Earlier briefs show the market step as `skipped`.
- Gains are predicted points with real error (about 1 point per player per gameweek). A gain under 2 points over four weeks is small.

## Transfer policy comparison

Each brief with a current squad and gated points forecasts records the original transfer selection. A reviewed hold supplied with `--hold-reason` keeps the original move, its immediate and horizon gains, and the reason alongside the final action.

The four-week planning comparison freezes the candidate pool, points forecasts, prices, bank and free transfers at the decision time. It fixes the first permanent squad to the transfer or the roll and lets the balanced optimizer choose later moves independently for each policy, with zero paid hits. When the Free Hit expires within the horizon it compares every playable date. On an immediate Free Hit the permanent squad is fixed to the original. With no eligible transfer, the best legal single alternative is an exploratory comparison. Inferred transfer balances are marked conditional.

The net totals include the XI, armband and chips using current prices and expected points. They exclude the optimizer's bench and saved-transfer preferences from the reported score. Full scenarios and frozen inputs are kept in private brief details when saved. The decision review scores the preselected dates using finalized results and automatic substitutions after one and four weeks. Short horizons cannot produce a four-week result. These comparisons are separate from model promotion.


The website shows the current deadline's transfer comparison on the overview, transfers and decision pages. The training workflow refreshes a separate conditional preview from locked public FPL picks after the champion stage. It reconstructs selling prices and banked transfers, restores the permanent squad after a Free Hit, and assumes no unpublished moves. Only scenario totals and their assumptions are written to `web_transfer_previews`. Automatic previews do not enter the decision ledger. Pages check the deadline and snapshot age, and refresh every five minutes while open.

## Targets blocked by a fitness flag

A player with any fitness flag is never bought. Players flagged at 50-99% who would otherwise clear the transfer bar are listed under the checks, with the gain if passed fit and the gain with the flag's discount. They are prompts to read late team news, not recommendations. The discount itself is unchanged: in GW15-16, five of the ten relevant players flagged at 75% played, too few cases to retune it and no sign that it is too harsh.

Champion predictions are refreshed once they are 12 hours old and expire at 24, because scheduled runs can start many hours late.

## Near-ties between transfers

The challengers are not promoted and cannot make a move eligible. They may only settle a near-tie. When Nexus and the ensemble both expect the first choice to lose points over the horizon, and both expect a gain from another eligible move with the same number of transfers inside the champion's 1.5-point tie margin, that move goes first and the brief says why. Any split, or a missing forecast, leaves the champion's order unchanged. This rule has not been backtested; the decision ledger keeps both options so it can be scored.
