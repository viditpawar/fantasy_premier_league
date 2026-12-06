# FPL Nexus decision engine

How a gameweek recommendation is made, checked and stored. Status: **implemented and tested** (6 December 2026). The recommendation itself comes from the champion, `learned-hgb-v3` with the advisor's optimizer. Every Nexus model stays in shadow until it passes the backtest in `docs/model-evaluation.md`.

```bash
python -m fpl_nexus.agents brief --state current-state.json             # print the brief
python -m fpl_nexus.agents brief --state current-state.json --save      # store it (website: /nexus/decision)
python -m fpl_nexus.agents brief --state current-state.json --critique  # add a model's critique (opinion only)
python -m fpl_nexus.agents brief --state current-state.json --sensitivity  # what-ifs for every starter (~3 min)
python -m fpl_nexus.agents brief --state current-state.json --debate       # a two-sided model debate (opinion only)
```

Nothing in the engine logs in to FPL or makes a transfer. The brief is advice to act on by hand.

## The steps

A supervisor (`agents/brief.py`) runs seven steps in order. Each step returns a status: `ok`, `warn`, `skipped`, `error` or `fail`. A step that raises an error is recorded, and the others still run.

| Step | What it does | Decides? |
| --- | --- | --- |
| freshness | Ages of the FPL ingest, champion predictions, odds, news and ledger forecasts; whether the last gameweek is finished | No: flags |
| champion | The advisor's decision (`advisor.context.build_context`): transfers, XI, bench, captain, vice-captain, chips | **Yes** |
| challengers | Nexus, the ensemble and FPL's own forecast for the same 15 players, from the ledger | No: flags gaps of 1.5+ points and captain disagreements |
| market | Bookmaker odds (deadline-checked) against the match model for each starter's fixture | No: flags gaps of 10+ percentage points |
| news | Stored news signals (last 4 days) for the squad and incoming players | No: flags out or doubt on a starter or incoming player, and contradictions |
| minutes | The start model's chances for the 15 players | No: flags starters below 60% |
| verify | Legality and safety of the recommendation | **Can block** |

## How the champion chooses

The same rules as the advisor, applied without a chat model:

1. **Candidates:**
   - single transfers that gain at least 1.5 predicted points over the horizon (four gameweeks) and at least 0.25 next gameweek;
   - free-transfer plans that gain at least 1.5 per transfer and at least 0.25 next gameweek.
   The evidence check has already removed unsupported buys, and points hits are never proposed.
2. The largest gain wins. Options within 1.5 points of it (the transfer tie margin) go to the fewest transfers, then to the advisor's own order, which prefers usable bench cover.
3. With no candidate, roll the free transfers.
4. The XI, bench and captain are the advisor's for the chosen squad. Chips are the advisor's chip advice.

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

## Storage

Table `gameweek_briefs` keeps one row per saved run: season, gameweek, generation time, status, champion model, headline and the brief as JSON. Earlier briefs for a gameweek stay as the decision history. The table holds no account identifiers. It has public read access, like the advisor's saved suggestions, for the website.

After each gameweek, `python -m fpl_nexus.evaluate.monitor run` (daily in CI) scores the last brief saved before the deadline. It stores the recommended XI's points with automatic substitutions, the hindsight best XI from the same 15, the regret between them, and the manager's actual score, in `decision_scores`. This is the decision ledger shown at `/nexus/decision`.

## Inputs a person must supply

- **A current state file** (`--state`), captured within the last 24 hours: squad, selling prices, bank, free transfers, chips. `local/build_state.py` builds one from public FPL data. Free transfers cannot be read from the public API, so confirm them in the app. A state file with `"free_transfers_confirmed": false` produces a warning.
- Without a state file, the brief uses the last locked squad. It warns that funds and free transfers are unknown.

## Limits

- The champion ignores news. The news step can only flag, because the effect of news has not been measured yet (see the roadmap, phase 6).
- Challenger forecasts come from the ledger, which CI records daily. A brief run before that day's run compares with the previous day's forecasts.
- Market odds appear on Tuesday and Friday afternoons. Earlier briefs show the market step as `skipped`.
- Gains are predicted points with real error (about 1 point per player per gameweek). A gain under 2 points over four weeks is small.
