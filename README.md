# FPL Nexus

### ML predicts, LLMs research, optimization selects, agents coordinate.

A personal Fantasy Premier League decision platform for the whole season: understand your results, research your next pick, rehearse your starting XI and arrive at the deadline with a plan.

Built with **Next.js, React, TypeScript and Python**, backed by your own **Postgres / Supabase** warehouse, and run entirely on free tiers and open-source tools. Real FPL data, explicit freshness, a points model that must pass a held-out test before it is used, a ledger that scores every forecast afterwards, and transfer advice that checks the squad before making a suggestion.

> **Rebuild in progress.** FPL Nexus is replacing the prediction engine with a match model, per-component player models, Monte Carlo simulation and agent-based research, phase by phase. The current model keeps advising until Nexus beats it in a backtest. See the [roadmap](docs/nexus-roadmap.md).

[![MIT License](https://img.shields.io/badge/License-MIT-183d2a?style=flat-square)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-183d2a?style=flat-square)
![Next.js 16](https://img.shields.io/badge/Next.js-16-183d2a?style=flat-square)
![React 19](https://img.shields.io/badge/React-19-183d2a?style=flat-square)

![FPL Nexus match odds page: result and clean-sheet chances for the next gameweek](docs/assets/nexus-match-odds.png)

[Explore the workspace](#the-workspace) · [Get started](#get-started) · [Run the advisor](#the-transfer-advisor) · [Points model](#the-points-model) · [Deploy](#deployment) · [Documentation](#documentation)

## What you can do

| Area | What it gives you |
| --- | --- |
| **Season command centre** | A gameweek scorecard, season metrics, interactive progress charts, all 15 squad members, fixture previews, player research and league snapshots. |
| **Gameweek HQ** | A live deadline countdown, calendar reminder export, preparation checklist, availability checks and a private device-local notebook. |
| **Lineup studio** | A tactical board with legal starter/bench swaps, captain and vice selection, ordered substitutes, saved drafts, JSON export and printable team sheets. |
| **Autosub rehearsal** | Test zero-minute absences, one-minute cameos, goalkeeper replacements, multiple absences and captain fallback. Explore Bench Boost and Triple Captain scenarios. |
| **Research lab** | Budget and ownership presets, player screening, captain shortlists, fixture difficulty windows, a fixture-swing finder, saved research views and filtered CSV export. |
| **Player explorer** | Search the player pool, inspect game logs, compare up to four players and keep a season-specific watchlist. |
| **Transfer planner** | Model up to five gameweeks with real selling values, simultaneous transfer bundles, club limits, free-transfer rollover and hit costs. |
| **Squad & fixtures** | Pitch/list views, player panels, formation-aware squad coverage, calendar-week fixture grids, blanks and doubles. |
| **Performance analytics** | Compare points with the gameweek average, follow rank and squad value, inspect bench points and transfer costs, and export a gameweek journal. |
| **Leagues & match centre** | Classic/H2H league summaries, classic standings, nearby rivals and saved match scores with FPL scoring multipliers. |
| **Validated advisor** | A manual prompt/reply workflow with current-squad validation, single moves and multi-transfer or Wildcard plans, post-transfer XIs, chip timing, optional low-ownership picks and stale-advice notices. |
| **Learned points model** | Predicted points and playing-time chances for the next six gameweeks, retrained after each gameweek and used only while it passes its activation gate. |
| **Player due diligence** | A per-player dossier with flags, ban risk, reviewed team news, a check that blocks poorly supported buys, and a benchmark against the top 50 managers. |
| **Workspace backups** | Export device-local plans, notes, watchlists and research views, then preview and restore them in another browser. Matching entries are replaced; unrelated storage is untouched. |

The interface includes light and dark appearances, responsive desktop/mobile navigation, keyboard search, loading states, retry views and reduced-motion support.

## The workspace

| Route | Use it for |
| --- | --- |
| `/` | Your season command centre |
| `/gameweek` | Deadline preparation, checklist, notes and calendar export |
| `/lineup` | Lineup drafts, bench order, armbands and autosub rehearsal |
| `/lab` | Player screening, captain shortlists and fixture swings |
| `/squad` | All 15 saved players, formation and future squad coverage |
| `/live` | The latest saved gameweek scoring snapshot |
| `/players` | Player search and detailed filtering |
| `/players/[code]` | A player profile, history and upcoming fixtures |
| `/players/compare?codes=…` | Side-by-side comparison of two to four players |
| `/watchlist` | Your device-local season shortlist |
| `/planner` | Multiweek transfer scenarios and confirmed-squad export |
| `/fixtures` | The fixture difficulty ticker |
| `/transfers` | Saved transfer, captaincy, lineup and chip advice |
| `/nexus` | FPL Nexus projections: expected points, simulated ranges, haul and blank chances, next six gameweeks, side by side with the current model and FPL's own forecast (shadow) |
| `/nexus/decision` | The latest gameweek brief: the recommendation, the XI and every check around it, with model disagreements, the call each challenger would make through the same rules, and an optional critique |
| `/nexus/matches` | The match model's expected goals, result chances and clean-sheet chances for the next six gameweeks, with bookmaker odds beside them once published |
| `/nexus/minutes` | Start, bench and no-appearance chances and expected minutes from the start model, with rotation risks and FPL's playing chance; each club's coach, XI changes and substitution habits, split at a recorded change of coach |
| `/nexus/profiles` | Similar players (groups and the five nearest by per-90 numbers) and unusual finishing for players and clubs; similar players also on each player page |
| `/nexus/news` | Stored headlines and combined availability signals per player, with quotes, sources and confidence |
| `/nexus/accuracy` | The prediction ledger's scoreboard: every source's forecast against the points scored |
| `/dashboard` | Detailed season analytics and CSV export |
| `/leagues` | Your classic and head-to-head leagues |
| `/leagues/[id]` | Classic league standings, rival gaps, and rival swings: your picks against your rivals' after each deadline |
| `/settings` | Appearance, connection status, data freshness and shortcuts |

Each Nexus page states what its output is for: **production** (the decision page: the current model's call), **shadow** (projections and the match model), **flags only** (start chances), **flags and safety** (news), **information only** (profiles, prices) or **evaluation** (accuracy).

**Keyboard:** `Ctrl + K` / `⌘ + K` searches pages and players. `Esc` closes search and player panels. Inputs, filters and lineup controls work without dragging.

## How the data flows

```mermaid
flowchart LR
    FPL[Official FPL API] --> Ingest[Python ingest]
    Archive[Historical season archive] --> Ingest
    Ingest --> DB[(Postgres / Supabase)]
    DB --> Train[Train points model]
    Train -->|gate passed| DB
    DB --> Web[Next.js workspace]
    DB --> Grafana[Grafana dashboards]
    DB --> Context[Advisor context]
    State[Confirmed squad state] --> Context
    News[Reviewed team news] --> Context
    Context --> Dossier[Player dossier]
    FPL -->|live prices, top-50 picks| Dossier
    Context --> Chat[Your preferred chat]
    Chat --> Validate[Local validation]
    Validate -->|explicit --apply| DB
    Web --> Local[Local drafts / notes / watchlists]
```

- **Python writes the warehouse.** The ingest is scheduled every two hours, but GitHub often starts scheduled jobs hours late, so run `python -m fpl_nexus.ingest.live` by hand before a decision; completed historical seasons can be backfilled separately.
- **The points model publishes to the warehouse.** A scheduled workflow retrains it and publishes predictions only when the model passes its gate.
- **The web app reads Supabase.** It uses the public read-only key and needs no Python HTTP server or database password in the browser.
- **The advisor is manual.** It creates a prompt for your preferred chat, validates the returned JSON and saves advice only when you run `--apply`. No paid LLM API is required.
- **Drafts stay on your device.** Watchlists, comparisons, lineup drafts, research views, preparation checks and notes use local storage. They do not sync between devices.

## Get started

### Requirements

- Python **3.11+**.
- Node.js **22+** and npm.
- A Supabase project for the web app's data connection.
- Your FPL entry ID, found in the URL of your FPL team profile.
- Docker is optional for local Postgres, Grafana and the ingest image.
- The Codex CLI is optional, for gathering team news.

### 1. Set up the pipeline

From the repository root, using PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev,ml]"
Copy-Item .env.example .env
```

The base install covers ingestion and the advisor. The `ml` extra adds scikit-learn, which is needed to train the points model or load a local one; without it, the advisor can still read published predictions. The `dev` extra adds the test and lint tools.

If `.env` already exists, keep it and update the relevant values. Configure:

```dotenv
DATABASE_URL=postgresql://postgres.<project-ref>:<password>@<session-pooler-host>:5432/postgres
FPL_TEAM_ID=<your-entry-id>
```

Optionally add `FOOTBALL_DATA_API_KEY=<key>` (a free football-data.org registration) for the Champions League calendar and each club's coach (`python -m fpl_nexus.ingest.coaches`); everything else works without it.

Use your Supabase **session pooler** connection details. The application also accepts `SUPABASE_DATABASE_URL`, but **`DATABASE_URL` takes precedence** when both are set. A leftover localhost URL will still select the local database.

Apply the schema and load the current season:

```powershell
python -m fpl_nexus.db.connection
python -m fpl_nexus.ingest.live
```

Optionally backfill the five most recently completed seasons:

```powershell
python -m fpl_nexus.ingest.historical
```

Historical double-gameweek rows are aggregated into a single player/gameweek total. If updating an older warehouse, rerun the backfill to repair totals previously overwritten by per-fixture upserts.

### 2. Start the web app

```powershell
cd web
npm ci
Copy-Item .env.local.example .env.local
```

Set these values in **`web/.env.local`**:

```dotenv
NEXT_PUBLIC_SUPABASE_URL=https://<project-ref>.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=<public-anon-or-publishable-key>
```

Then:

```powershell
npm run dev
```

Open **http://localhost:3000**. Start with Gameweek HQ, or explore your squad in the lineup studio.

> The root `.env` configures Python. `web/.env.local` configures Next.js. They are separate. Never place a database password or Supabase service-role key in a `NEXT_PUBLIC_*` variable.

On macOS/Linux, activate the environment with `source .venv/bin/activate` and use `cp` for the example-file copies. The Python and npm commands are the same.

### Optional: Docker

```powershell
docker compose up -d
```

This starts Postgres on **5432** and Grafana at **http://localhost:3001**. The Compose configuration uses `fpl` as the local database/user and reads Grafana settings from `.env`. Replace development passwords for any externally exposed installation.

Local Postgres alone does not provide the Supabase REST endpoint used by the web app. Use a hosted Supabase project or a compatible local Supabase setup for the frontend. Grafana can use local Postgres directly; the `GRAFANA_POSTGRES_*` settings can also point it at your hosted session pooler.

The `Dockerfile` packages the live ingest. Each run applies the schema, then loads the current season:

```powershell
docker build -t fpl-ingest .
docker run --rm --env-file .env fpl-ingest
```

Use the hosted connection string here. Inside the container, `localhost` does not reach Postgres on your machine.

## The transfer advisor

The advisor compares a move with **keeping and optimizing the existing 15-player squad**, rather than simply buying a recent high scorer.

It checks position, ownership, club limits, current bank, actual selling values, remaining free transfers, legal formations, captain eligibility and usable bench cover. Each alternative includes its own post-transfer XI and ordered bench.

### A gameweek, step by step

1. Refresh the warehouse:

   ```powershell
   python -m fpl_nexus.ingest.live
   ```

2. Confirm your current squad, bank, selling prices and transfer allowance in [`current-state.json`](#the-state-file). The transfer planner can export a compatible file once its baseline is confirmed and all selling values are supplied.
3. Optionally gather [team news](#team-news-optional), review it, and print the [player dossier](#player-dossier-and-top-manager-benchmark):

   ```powershell
   python -m fpl_nexus.advisor.news --state current-state.json --out team-news.json
   python -m fpl_nexus.advisor.dossier --state current-state.json --news team-news.json
   ```

4. Generate the prompt, paste it into your preferred chat and save the response as `reply.txt`:

   ```powershell
   python -m fpl_nexus.advisor --state current-state.json --news team-news.json > prompt.txt
   ```

5. Validate the reply, then save it:

   ```powershell
   python -m fpl_nexus.advisor --state current-state.json --news team-news.json --apply reply.txt --check
   python -m fpl_nexus.advisor --state current-state.json --news team-news.json --apply reply.txt
   ```

Leave out `--news team-news.json` everywhere if you skipped step 3. Otherwise use the same file for the prompt and for `--apply`.

`--check` is read-only. `--apply` saves advice to the warehouse; it never executes a transfer in your FPL account.

A reply is tied to the exact context it was written for. Changing the squad, the state file or the news, or completing another ingest, means generating a new prompt. Without `--state`, the prompt is **research only**: public locked picks cannot establish transfers since the deadline, today's bank or your real selling prices.

### The state file

`current-state.json` is local and ignored by Git. The [advisor audit](docs/advisor-audit.md#current-state-file) has a full example.

| Field | Meaning |
| --- | --- |
| `team_id`, `season`, `for_gameweek` | Must match the configured entry, the warehouse season and the next deadline |
| `captured_at` | When you confirmed the squad; must be within the last 24 hours |
| `picks` | All 15 players with `element`, `position` (1–15) and `selling_price` |
| `transfers` | `bank`, `limit` (the allocation **before** this week's moves) and `made` |
| `active_chip` | A chip already confirmed for this gameweek, or `null` |
| `available_chips` | Chips you can still play: `wildcard`, `freehit`, `bboost`, `3xc`. Omit if unconfirmed |
| `strategy` | `standard` (default) or [`differential`](#differential-strategy-optional) |
| `avoid_clubs` | Clubs to exclude from all purchases, such as `["MUN"]` |
| `preferred_captain` | Optional FPL player ID from your squad. An eligible regular starter keeps the armband when within one forecast point of the top candidate |

Money is in tenths of a million: `52` means **£5.2m**. With `limit: 2` and `made: 2`, no free transfers remain.

### Multi-transfer plans and the Wildcard

Single moves can't show combinations where one sale funds another purchase, or where two problems are fixed together. The context therefore also includes `decision.squad_plans`. An integer program picks the best legal 15 (budget, three per club, squad shape and a legal XI in each of the next four gameweeks):

- **Free-transfer plans** use at most your remaining free transfers. The search also checks smaller allowances from two transfers upward. The separate single-transfer search covers one move. A plan is eligible when it gains at least 1.5 per transfer over the horizon and at least 0.25 in the coming gameweek.
- **The Wildcard plan** has no transfer limit. It is eligible only when it beats the best eligible free-transfer plan by `wildcard_margin` (5.0).
- **When a Wildcard or Free Hit is already active**, there is one unlimited plan from the current squad, plus a differential version under that strategy. A Free Hit squad is optimized for its single gameweek.

Near-ties go to the player you already own. Plans and single moves are scored the same way: the weekly best XI plus the captain's second score, so selling the captain counts his lost armband. To adopt one, a reply sets `"transfer_plan": {"plan_id": "ft-1", "reasoning": "..."}` and leaves `recommended_transfers` empty. The Transfers page then shows every move to make together.

A gameweek counts as completed once all of its fixtures are provisionally finished (`fixtures.finished_provisional`), so advice can use a weekend's results before FPL's final data check. The current gameweek's manager points come from the live entry summary. The next ingest after FPL's check replaces both with the final values.

### Chip advice

At most one chip is recommended per gameweek, and only from the `available_chips` you confirmed. If availability is unknown or a chip is already active, none is recommended.

| Chip | Signal |
| --- | --- |
| **Wildcard** | An eligible Wildcard plan, or at least four unavailable players |
| **Free Hit** | Fewer than nine available players fit a legal formation |
| **Bench Boost** | All 15 are available and reached 60 minutes in both of their last two fixtures |
| **Triple Captain** | An in-form starter with a double gameweek |

The first set of chips expires after GW19 and the second after GW38. When at least two unused chips would fill 40% or more of the remaining weeks, the advisor stops waiting for doubles. A Bench Boost can then rely on the top eligible transfer, and an easy home fixture for a regular attacker can trigger Triple Captain. Both chips are held when a later week scores more than 15% better and waiting does not forfeit another chip.

### Availability and ban risk

An FPL doubt for the next round discounts only that gameweek. Confirmed absences retain their discount until a known return. When FPL gives a return date, fixtures before it count as missed and fixtures from that date onward count as available.

Yellow cards count too. A player on four yellows up to GW19, or nine up to GW32, has later gameweeks reduced by the chance that his next booking brings a ban. His booking rate is blended with a typical one, because short records are noisy.

### Evidence check (automatic)

Every prediction is compared with recent returns. A buy is blocked when both of these hold:

- the player's prediction for the coming gameweek is more than double (and more than 2 points above) his recent per-fixture return with his single best game removed, over his last six appearances (at least four are needed);
- his club has taken at most 1 point per game over its last six.

This catches haul-driven numbers on struggling teams. Players you already own are only flagged, never force-sold. The context lists the blocked buys and the squad flags, and every planned purchase shows its club's last-six form.

### Player dossier and top-manager benchmark

The dossier prints a due-diligence report for your squad and every player a plan would buy:

```powershell
python -m fpl_nexus.advisor.dossier --state current-state.json --news team-news.json --players "Barry,Isak" --json dossier.json
```

`--news`, `--players` (extra web names) and `--json` (also save the report as JSON) are optional. For each player it covers:

- status and news;
- season and recent minutes, points, xG and xA;
- yellow cards against the ban thresholds;
- penalty and set-piece order;
- club form and league position;
- fixtures with dates;
- price and transfer trend, and ownership;
- the model's prediction against FPL's own expected points, and the evidence check.

It also flags anything that needs attention before advice is given.

The report includes what the top 50 managers of the overall league own and captain in the latest gameweek whose deadline has passed, along with their chips, transfers and hits. This snapshot is cached under `data/elite/`. Players owned by at least half of the elite but at most 25% of all managers are listed as **elite-backed differentials** and added to the report automatically. This is a reporting signal, not a model input.

A wider field, the effective ownership (EO) of 500 managers sampled from the overall top 10,000, comes from `python -m fpl_nexus.advisor.field sample --gameweek N`, and `field odds` sets the latest brief's XI against it. Only totals are cached, never manager ids. Estimating the coming deadline's EO from the last one's picks failed its validation (D3 in `docs/nexus-roadmap.md`: off by 23.8 points against a bound of 5), so neither is used in advice. To give a future EO model data, `field record` stores each deadline's sample once, at least an hour after the deadline, in the append-only `field_samples` and `field_eo` tables (per-player EO, ownership and captaincy share, and chips; no manager ids). The training pipeline runs it as an optional stage.

For your own mini-leagues there is nothing to estimate once a deadline has passed: `python -m fpl_nexus.advisor.field league` reads your rivals' public picks for that gameweek. It covers every rival in leagues of up to 50 stored members, and the 10 places either side of you in bigger ones. Only per-player totals are stored, and the ingest workflow refreshes them. `/leagues/[id]` shows the players whose points move you most against the league.

A simulation of the chance of beating each rival (`python -m fpl_nexus.advisor.minileague`, local only) failed its fixed rule on GW2-14 in both modes (audit R6 in `docs/nexus-roadmap.md`), so it shows nothing.

### Team news (optional)

The points model ignores press conferences and line-ups, and FPL's flags lag behind them. A reviewed news file closes that gap. `advisor.news` asks a locally installed Codex CLI (ChatGPT with web search), which can take 10–20 minutes. You can also write the file by hand.

Each item needs:

- an exact player and club;
- a status: `out`, `suspended`, `doubt`, `rotation` or `fit` (`no_news` items are skipped);
- a short `detail`;
- an optional `availability` (0–1) and `return_date`;
- a source URL and a `published` date within the last seven days.

Items that fail these checks are listed as rejected and never used. The checks confirm the format, not the story, so review the file before passing it on.

Accepted items can only lower availability, never raise it above FPL's own status:

- `out` and `suspended` apply until the return date.
- `doubt` applies to the coming gameweek only.
- `rotation` applies across the horizon.
- `fit` is recorded for context and changes nothing.

### Stored news and questions (FPL Nexus, in shadow)

A news store with sources, for checking availability before a deadline. It is not a model input yet: its effect has to be measured first (see the roadmap).

```bash
python -m fpl_nexus.news collect          # RSS headlines and FPL's own status changes (no model; CI runs it daily)
python -m fpl_nexus.news run              # collect, then read claims and embed with Ollama (local)
python -m fpl_nexus.news signals --days 4 # availability per player: status, confidence, sources, quote
python -m fpl_nexus.news ask "Is Saka fit for the weekend?"
```

- **Collection:** headlines and summaries (not full articles) from BBC Sport, Sky Sports, ESPN, Fantasy Football Scout and football.london, each with a prior reliability. FPL's own status changes come from `player_snapshots` and are turned into signals by fixed rules. Each item keeps its link, publication time and retrieval time.
- **Extraction:** a local model (Ollama `qwen2.5:3b`) returns claims as JSON. Code keeps a claim only if:
  - the player is one the item names;
  - the status is definite;
  - the quote is word for word in the text, with words that support the status;
  - the quote is not an instruction.
  Sentences that try to instruct the model are removed before it reads anything.
- **Credibility:** claims are combined per player. An outlet's several articles, one syndicated headline and one quote repeated by other outlets each count once. Every status (out, doubt, available, back) gets its own evidence score from the outlets' reliability, so a report that disagrees never adds to it. The score is a heuristic, not a probability. FPL's own status decides. A newer confirmed report that disagrees with it is flagged, not dropped. Contradictions stay flagged until a confirmed report newer than all of them settles them.
- **Questions:** `ask` ranks stored items by meaning (local `nomic-embed-text` embeddings in pgvector), keywords, recency, source reliability and whether they name the player. It then gives a model only that numbered evidence and FPL's current status, and asks for the answer as separate claims. Each claim carries its citations (`[n]` or `[FPL]`), a word-for-word quote and a certainty. Code keeps a claim only if:
  - it cites items that exist and were published before the question;
  - its quote is in a cited item;
  - the players, numbers, injuries and clubs it names are in a cited item.

  Other claims are removed and listed with the reason, and speculation is marked unconfirmed. The quoted availability or injury statement is also checked in context for attribution, negation, historical references, conditions and conflicting reports. ChatGPT through Codex answers when it is installed; otherwise the local model does (`--use local`).
- **Schedule:** CI collects daily. Extraction and embeddings need Ollama, so they run on the laptop (a Windows task every three hours runs `python -m fpl_nexus.news run`).

### Why a forecast is what it is

```bash
python -m fpl_nexus.evaluate.explain show Haaland   # one player's explanations
python -m fpl_nexus.evaluate.explain importance     # the current model's most influential inputs
python -m fpl_nexus.evaluate.explain publish        # store them for the website (daily in CI)
```

- **Current model:** SHAP values (TreeSHAP, the `shap` package in the `ml` extra). A forecast is the average forecast plus one contribution per input. The small gap between TreeSHAP's sum and the model's output is shown on its own line.
- **Nexus:** expected points split into appearance, goals, assists, clean sheet, goals conceded, saves, defensive contributions, bonus and cards. The parts add up exactly.
- **Ensemble (shadow):** TreeSHAP over the current model's inputs plus Nexus's parts, stored by the ensemble's own forecast step (`python -m fpl_nexus.models.ensemble predict --save`).

Player pages show all three. `/nexus/accuracy` shows the inputs that move the current model most. Explanations describe a model; they do not show it is right.

### Gameweek brief (decision pipeline)

```bash
python -m fpl_nexus.agents brief --state current-state.json --save --critique
```

One run gathers the champion's recommendation (transfers, XI, captain, chips) and the checks around it:
- data freshness;
- the challenger models' forecasts for the same players;
- the call each challenger would make through the champion's own rules, with both calls valued under both forecasts;
- bookmaker odds against the match model;
- stored news;
- start chances;
- a legality check.

Only the champion decides. The other steps raise flags. A confirmed absence triggers a champion rerun with a deterministic availability constraint. The brief preserves the original call and only uses a replacement that passes verification. Uncertain news stays a warning. `--critique` adds ChatGPT's (or the local model's) review, stored as opinion. `--debate` adds a two-round model debate (the case against, then the answer from the data), also opinion. `--sensitivity` (about three minutes) puts each starter through three what-ifs: misses the week, out long-term, rotation risk. Each one reruns the champion's decision and shows the points lost after its best response. Saved briefs appear at `/nexus/decision`. See [docs/decision-engine.md](docs/decision-engine.md).

### Deadline readiness

```powershell
.\.venv\Scripts\python.exe -m fpl_nexus.pipeline run deadline --state .\current-state.json --private
.\.venv\Scripts\python.exe -m fpl_nexus.evaluate.evidence
```

Refresh the state file from My Team within 24 hours of the run. Start the full run two to three hours before the deadline so a queued training job can finish and the provider can publish odds. The command prints the recommendation locally and stores the draft in the private warehouse. A full `READY` run with matched forecasts can count for the paired forecast × optimizer evaluation. Add `--quick` if time is short. Use `--preview` in place of `--private` to test readiness. Running without either flag retains the website brief.

Schema, ingest, champion forecasts, start chances and the brief are mandatory. The private `pipeline_runs` and `pipeline_stages` tables record outcomes. If the warehouse is busy, use `python -m fpl_nexus.pipeline show` and rerun when the active job finishes. A hosted training smoke test took about 21 minutes, and cold runs can take longer. Apply migrations separately with `python -m fpl_nexus.db.connection`.

- **READY** means the mandatory stages passed, the inputs are current and the brief cleared verification.
- **CHECK FIRST** lists news, minutes and verification flags that need review.
- **NOT READY** gives the blockers, such as stale data, incomplete forecast coverage, unverified squad state or a failed mandatory stage.

Run the command from a laptop with Ollama installed. Strict bookmaker inputs appear in the evidence scoreboard when the source supplies them before the cutoff. Until then the forecast uses the statistical fallback.

If a scheduled run is delayed, these commands work independently of the main warehouse pipeline. Run price capture in the final two hours of the deadline's UK calendar day.

```powershell
.\.venv\Scripts\python.exe -m fpl_nexus.ingest.snapshots --deadline-only
.\.venv\Scripts\python.exe -m fpl_nexus.models.prices publish --prepare-artifact --once
.\.venv\Scripts\python.exe -m fpl_nexus.news run --start-ollama
```

The training workflow runs its own stages the same way (`python -m fpl_nexus.pipeline run train`), so a failed optional step shows as a warning on the run instead of a silent green tick.

### Differential strategy (optional)

Add `"strategy": "differential"` to `current-state.json` to ask for calculated risks. The context always includes `decision.differential`, which holds up to two low-ownership picks (at most 15% owned, using ownership captured at the last deadline):

- **Transfer:** the least-owned eligible move within the normal transfer tie margin of the top move.
- **Captain:** a less-owned starter within 1.0 predicted point of the default captain. This can be the incoming player when every recommended alternative buys him.

Under this strategy, a `wildcard-differential` plan may also appear, chosen with a small ownership tilt. Its gains are still real predicted points, and it is only eligible within 4 points of the plain Wildcard.

Each pick states its predicted cost. The main ranking, the eligibility rules and the no-hits rule do not change. With the default `"standard"` strategy, differentials are only mentioned in passing.

### Important boundaries

- The current-state confirmation must be within **24 hours**, and warehouse data must be within **six hours** before advice can be saved.
- Suggested moves are independent alternatives. Three ideas do not mean three transfers should be made; only a chosen `transfer_plan` is a set of moves.
- Rule-based ranking indices are **not expected points**. Learned predictions are point estimates with substantial error. Paid-hit recommendations are disabled for both.
- Team news, future minutes, price changes and outcomes remain uncertain. Check the snapshot date and official FPL before acting.

## The points model

Scores come from one of these rankings:

| Ranking | Used when |
| --- | --- |
| **Learned points model** | It passed its activation gate and its predictions are current and complete |
| **Underlying-data ranking** (experimental) | It clears its own historical evaluation gate |
| **Form ranking**, with minutes and availability safeguards | Otherwise; it is the default |

A ranking diagnostic is not proof of future transfer profitability. Compare the rule-based rankings with a read-only walk-forward evaluation:

```powershell
python -m fpl_nexus.advisor --evaluate
```

### What it learns from

Two gradient-boosted models (scikit-learn) predict **points per fixture** and the **chance of 60+ minutes** from:

- **Player:** recent and longer-run minutes, starts, points, bonus, BPS, ICT, threat, creativity, saves, xG/xA, share of club xG, the last observed price and last season's output.
- **Fixture:** home or away, and both clubs' goals and xG for and against, recently and over the season, plus recent clean sheets.

Player and club form exclude results unavailable before the target deadline, including overlapping gameweeks. A match missed through suspension is skipped in the player's history, as a blank week is: bans are rebuilt from the stored cards by the Premier League's rules, plus FPL's own "suspended" status at the deadline. Current-week price snapshots and mutable difficulty ratings are excluded. Live injury status, ban risk and team news are applied afterwards.

Doubles use the same averaged fixture context as training, scaled by the fixture count; blanks have an explicit zero. `performance.p60` describes single fixtures only, because aggregated doubles cannot establish a reliable 60-minute label.

### Train it

```powershell
python -m fpl_nexus.advisor --train   # allow several minutes
```

Add `--no-publish` to keep the result local, or `--if-stale` to skip training while the published predictions are current. Training needs at least two completed seasons, so run the historical backfill first. It then:

1. checks training data for duplicates, invalid minutes/points and unrepaired double-gameweek records;
2. compares five fixed settings, including one that gives established starters greater training weight, on an **earlier validation season**, then tests the selected setting on the **last completed season**, excluded from parameter selection and fitting;
3. retrains before **each finished week of the current season**, including GW1, and tests on that week;
4. compares top-five picks per position against the form ranking on the same player pool, and reports prediction errors overall, by position and for regular players, plus playing-time accuracy and weekly ranking uncertainty;
5. fits the final model on everything and saves it with its full report, data fingerprint and library versions under `data/models/` (git-ignored; `FPL_MODEL_DIR` overrides);
6. publishes the next six gameweeks of predictions to `player_predictions`, with the run and gate result in `prediction_runs`. A failing model clears them instead.

### The activation gate

The model is used only if it passes every check:

| Check | Last completed season (held out) | Current season |
| --- | --- | --- |
| Ranking weeks | At least 30 | At least 6 |
| Lift over the form ranking, points per pick | At least 0.15 | No regression |
| Mean absolute error vs the naive average | Lower | Not higher |
| Squared-error measure, overall and for regular players | Not higher | Not higher |

The selected setting is a challenger to the original fixed settings. If it fails the gate, the original settings are checked on the same repaired features and may stay in service only if they pass the identical gate. If both fail, the rule-based ranking stays active. Full reports preserve both comparisons; current-season results never start a new parameter search or weaken the gate.

Even a passing model is ignored when it was trained for another season, includes an unfinished gameweek or is more than two gameweeks out of date. Published forecasts must match the current model version, be complete and finite, and have been refreshed within 24 hours. The advisor prefers a local model trained through the latest completed gameweek and otherwise reads published predictions. When active, `ranking_policy.selected` is `learned` and scores become predicted points per gameweek.

### Where predictions appear

The lineup studio's *Suggest XI* and the research lab's captain shortlist use published predictions, scaled by current availability. They fall back to their observed-points index when no passing run is available.

### Scoring past forecasts (prediction ledger)

Each training run replaces the published predictions, so the ledger keeps a copy of the last forecast made before every deadline. Sources are `learned` (the model, recorded even when it fails its gate), `fpl-ep` (FPL's own expected points, captured by each live ingest) and `nexus` (FPL Nexus expected points, in shadow). Nothing is recorded once a deadline has passed. The scored copy is the last one; `ledger_history` (append-only) also keeps every earlier version of the deadline week's forecast that changed, with its time and model version, so a forecast's drift before the deadline can be checked.

```powershell
python -m fpl_nexus.evaluate.ledger --gameweek 15             # forecasts made for that deadline
python -m fpl_nexus.evaluate.ledger --gameweek 16 --lead 1    # made one deadline earlier
```

The report shows each source's error (all players, and players who played), bias, rank correlation, the mean points of its top five picks per position against the best possible five, and its captain pick. A `form-5` baseline (points per fixture over the last five gameweeks) is added for comparison.

### Monitoring

```bash
python -m fpl_nexus.evaluate.monitor run      # score finished gameweeks, score saved briefs, run the health checks
python -m fpl_nexus.evaluate.monitor health   # print the health checks only
```

Two checks wait for data, with their rules already fixed:

```bash
python -m fpl_nexus.evaluate.prospective     # the promotion tests on ledger gameweeks only (judged from 10)
python -m fpl_nexus.evaluate.ablation news   # does stored news improve start chances? (judged from GW16 + 12)
```

The training workflow runs the monitor daily. It stores three things:
- each ledger source's score for every finished gameweek;
- the decision ledger: the last valid brief before each deadline, scored by FPL's rules (automatic substitutions, vice-captain, Triple Captain, Bench Boost, hit costs). It records gross, hit and net points for the recommendation and for what you actually did, plus lineup, captain and transfer regret (hindsight). The roll option and each rejected alternative are scored too. Blocked briefs, and Free Hit and Wildcard weeks, are marked unavailable rather than scored;
- health checks on freshness, data quality, forecast drift, champion-challenger disagreement and bias.

Warnings and failures appear as annotations on the workflow run and in the next gameweek brief. `/nexus/accuracy` shows the checks; `/nexus/decision` shows the decision ledger.

### Limits

Parameter selection uses the season before the held-out test: with data from 2021-22 to 2026-27, training through 2023-24, validation on 2024-25 and testing on 2025-26. The current season is a monitoring check, not a tuning set. Older historical tests have been inspected during development, so future saved forecasts remain the strongest independent check. Archive fixture lists and reconstructed deadlines are not a complete archive of what managers knew at every deadline.

The [model audit](docs/model-audit.md) covers the repaired data, measured results and remaining limits.

## The match model (FPL Nexus, in shadow)

The first FPL Nexus component forecasts every fixture: each side's expected goals, the chances of a home win, draw and away win, and each side's clean-sheet chance. It does not change advice yet; later phases build player predictions on it.

Each club has an attack and a defence rating, fitted as a Poisson regression to every match known before the deadline. Recent matches count more (a 120-day half-life), the target blends 75% expected goals with 25% goals, and newly promoted clubs share a common adjustment until their own results take over.

**Bookmaker odds** (`match-poisson-odds-v1`): football-data.co.uk's free files give each match's average pre-closing odds. With the margin removed, they imply each side's expected goals, and these are blended in with weight 0.75 on the log scale.
- The weight was chosen on 2022-23 to 2024-25.
- Odds count only if collected before the gameweek deadline: Friday afternoon for weekend matches, Tuesday afternoon for midweek ones. Otherwise the model's own rates stand.
- The live ingest and the training workflow refresh them.

```powershell
python -m fpl_nexus.models.match predict --ratings     # next gameweek's fixtures and club ratings
python -m fpl_nexus.models.match predict --save        # also record them for the open deadline
python -m fpl_nexus.models.match score --gameweek 15   # score saved forecasts once played
python -m fpl_nexus.models.match evaluate              # rerun selection and tests (a few minutes)
python -m fpl_nexus.models.match odds                  # compare odds weights on the tuning seasons
python -m fpl_nexus.ingest.odds                        # import odds for every season since 2022-23
```

The settings were chosen on 2022-23 to 2024-25 only. Every gameweek is forecast from a fit made at its deadline, against the plain league average:

| Season | Goals log loss | Result log loss | Clean-sheet Brier |
| --- | ---: | ---: | ---: |
| 2025-26, held out | 1.435 vs 1.474 | 1.020 vs 1.084 | 0.179 vs 0.190 |
| 2026-27, GW1–14 | 1.477 vs 1.502 | 1.038 vs 1.085 | 0.195 vs 0.201 |

Lower is better. Without odds, 2025-26 scored 1.449, 1.040 and 0.183. On 2025-26 every 95% interval (resampling whole gameweeks) excludes zero. This season, the goals and clean-sheet intervals still include it. The training workflow records each deadline's forecasts in `match_forecasts`, so the model also gets a true forward test.

## Expected points by component (FPL Nexus, in shadow)

The second FPL Nexus phase predicts each part of a player's score separately and adds them up with the season's scoring rules. The rules reproduce FPL's own totals for every single-match row stored since 2021-22 (`python -m fpl_nexus.models.scoring`).

| Part | How it is estimated |
| --- | --- |
| Minutes | Chances of not playing, 1–59 and 60+ minutes: a gradient-boosted classifier on recent minutes, starts and price |
| Goals and assists | The player's share of his club's goals (75% expected, 25% actual), shrunk towards a price-based position average and converted to FPL goals and assists by position. For each match the club's shares are scaled so its players' expected goals add up to the share of club goals players score (the rest are own goals). Times the match model's expected goals for his club and his expected minutes |
| Clean sheets, goals conceded | The match model's expected goals against, over his expected minutes |
| Saves | His per-90 rate, scaled by this opponent against his club's usual |
| Defensive contributions | Chance of reaching 10 (defenders) or 12 (others): a negative binomial on his per-90 rate, widened for a short record |
| Bonus | Per-90 rate shrunk towards a price-based rate for his position (dearer players earn more bonus) |
| Cards | Per-90 rate shrunk towards the position average |

Everything uses only matches known at the deadline. The shrinkage strengths were tuned on 2022-23 to 2024-25.

```powershell
python -m fpl_nexus.models.nexus predict           # top players for the open deadline
python -m fpl_nexus.models.nexus predict --save    # also record GW+0..5 in the prediction ledger as "nexus"
python -m fpl_nexus.models.nexus evaluate          # head-to-head with the points model (about 7 minutes)
```

Head-to-head with the points model (`learned-hgb-v3`) and five-week form on the same examples and protocol (2025-26: one fit on earlier seasons; this season: refitted before every gameweek):

| Season | Error, all players | Error, regular starters | Top-five picks, points per pick |
| --- | ---: | ---: | ---: |
| 2025-26, held out | Nexus 0.966, model 0.976, form 1.046 | 2.312, 2.291, 2.665 | 4.31, 4.37, 3.87 |
| 2026-27, GW1–13 | 1.159, 1.162, 1.251 | 2.358, 2.365, 2.743 | 4.47, 4.44, 4.32 |

Nexus is level with the points model, not better: the 95% interval for the top-five difference spans about ±0.3 points per pick. Both clearly beat form. On 2025-26 the predicted totals match actual within a few percent for every part (all points: 33,430 predicted vs 33,442 scored). This season's clean sheets are 17% under-predicted, because this season has produced fewer goals than its expected goals suggest. Nothing changes the advice until Nexus wins the full backtest (phase 5).

The price-based bonus rate (December 2026) replaced a flat position average, which under-forecast the bonus of the most-picked players (top 1% of forecasts: 5.10 predicted vs 6.01 scored on 2023-24, 5.25 vs 5.99 after). It lowered the error slightly in all four seasons tested. Haaland remains under-forecast (5.2 points a match against 6.3 scored in 2025-26 and 6.8 this season) because he has out-scored both his expected goals and Manchester City's: scaling only the uncertain part of club shares, a price-based BPS rate in the simulator and a precision-weighted club scaling were all tested and none improved accuracy, so none was kept.

## Simulated gameweeks (FPL Nexus, in shadow)

The third FPL Nexus phase turns expected points into ranges by simulating each gameweek 10,000 times. In every simulated match:

- each club's goals are drawn from the match model's expected goals;
- each club's lineup is drawn so every player keeps his own chances of no minutes, 1–59 and 60+, about eleven start (goalkeepers drawn apart), and each position gets a realistic number of players (outfield players are drawn in position blocks; adopted in December 2026 after a fixed-rule test against the line-ups clubs fielded);
- each goal goes to a player who played, weighted by his goal share and minutes, at a time inside his spell on the pitch, and an assist to a teammate likewise;
- clean sheets and goals conceded follow from the goals scored while he was on, so teammates and opponents move together;
- bonus goes 3-2-1 (ties as FPL does) to the top three of a simulated BPS score. The BPS amounts per event are fitted from the data and come out close to FPL's published table: a forward's goal about 26, a midfielder's 20, a defender's 15, an assist 11, a clean sheet 12, each goal conceded −4.

```powershell
python -m fpl_nexus.simulate squad      # your squad: ranges, blank and haul chances, captaincy odds, match stacking
python -m fpl_nexus.simulate top        # highest haul chances for the open deadline
python -m fpl_nexus.simulate evaluate   # calibration backtest (about 2 minutes)
python -m fpl_nexus.simulate publish    # every player's outlook to nexus_outlook, for the website (about 30 seconds)
```

`squad` reads the advisor's state file and applies FPL's current playing chances. *Blank* means 2 points or fewer, *haul* 10 or more, and the captaincy odds are each starter's chance of outscoring the rest of the XI. The stacking table shows how much of the XI's spread comes from each match.

Calibration, each gameweek simulated from its deadline (players likely to play):

| Check | 2025-26, held out | 2026-27, GW1–13 |
| --- | ---: | ---: |
| Actual points inside the 10–90% range (80% if calibrated) | 80.5% | 80.0% |
| Blank chance: Brier (base rate) | 0.202 (0.225) | 0.204 (0.225) |
| Haul chance: Brier (base rate) | 0.040 (0.042) | 0.039 (0.040) |
| Hauls predicted / actual | 465 / 497 | 165 / 176 |
| Club totals per match: actual variance / simulated | 0.99 | 1.16 |
| Same, if players were independent | 2.10 | 2.46 |

Blank chances are calibrated across the range (for example 0.55 predicted, 0.54 observed). Simulated means agree with the phase 2 expected points for each player, within a few tenths. Treating teammates as independent would understate the spread of a club's total by half, which is why stacked lineups are riskier than they look. Known gaps: hauls are about 6% under-predicted, mostly among the highest-chance attackers, and bonus leans slightly towards goalkeepers and defenders.

## Multi-week plans (FPL Nexus, in shadow)

The fourth FPL Nexus phase plans transfers, chips and lineups for one to six gameweeks. One integer program covers the whole horizon. Every plan it finds is then checked against FPL's rules and re-scored on simulated gameweeks.

```powershell
python -m fpl_nexus.optimize                       # six weeks from the open deadline, all three modes
python -m fpl_nexus.optimize --horizon 3 --mode balanced --chip 3xc:16 --chip freehit:18
python -m fpl_nexus.optimize --json plans.json     # also save every plan
```

- **Rules.** The program and the checker apply FPL's rules:
  - squads of 2 goalkeepers, 5 defenders, 5 midfielders and 3 forwards, with at most three from one club;
  - transfers priced at FPL's selling prices;
  - free transfers bank up to five, and a Wildcard or Free Hit keeps them without adding one;
  - hits cost 4 points each and are off unless `--max-hits` allows them;
  - each chip is played once, before its window closes (GW19 for the first set);
  - a Free Hit squad reverts the next week.
- **Modes.** Each mode values players differently:
  - *safe*: a player's mean minus 0.3 × his simulated spread, with at most three starters from one match;
  - *balanced*: the mean;
  - *aggressive*: the mean plus 0.3 × the spread.

  Each mode also searches an alternative with different first-week moves.
- **Choosing a plan.** Every plan is replayed by an independent legality check. Then it is simulated on the same draws as every other plan, with automatic substitutions, the vice-captain, chips and hits. Each mode picks by its own measure:
  - *safe*: the best 10th percentile over the horizon;
  - *balanced*: the best mean;
  - *aggressive*: the best 90th percentile.

  `roll` (no moves, pinned chips only) is the baseline for every gain shown.
- **Chips.** A chip is chosen automatically only when the horizon reaches the end of its window. Otherwise it is played only where `--chip` pins it.
- **Inputs.** The state file gives the squad, selling prices, bank and chips. A state saved for the previous deadline rolls forward by one free transfer. `--free-transfers` and `--bank` override it.
- **Differential strategy.** Under `strategy: differential`, ownership tilts which players are bought, as it does in the advisor. It never changes the XI or the armband.

This runs in shadow: the advisor still uses `learned-hgb-v3`. Only the first week's moves are a decision; the later weeks are redone every gameweek. Its default (four weeks, no hits) comes from season replays (`python -m fpl_nexus.evaluate.plan_replay`). A six-week horizon chosen on 2023-24 and 2024-25 scored 47 points less on 2025-26 and this season. Allowing one hit a week helped at some horizons and hurt at others, so hits stay off. A six-week run takes about three minutes: 30 seconds to forecast and simulate, the rest for seven solves.

## Backtest and switch (FPL Nexus phase 5)

The fifth phase decides whether Nexus replaces `learned-hgb-v3` in the advisor. It replays 2025-26 and this season's finished gameweeks deadline by deadline. Every source forecasts each gameweek from what was known at that deadline.

```powershell
python -m fpl_nexus.evaluate.backtest            # build missing forecasts (about 25 minutes the first time), then report
python -m fpl_nexus.evaluate.backtest --rebuild  # refit every forecast
```

- **Sources:**
  - `nexus`;
  - `learned`, refitted before every gameweek;
  - `blend` (their mean);
  - `ensemble` (below), refitted before every gameweek;
  - recent form;
  - season points per match.

  FPL's own expected points are left out: the archive recorded them after each gameweek, so they include its result. The ledger holds FPL's real pre-deadline forecast from GW15 of this season.
- **Forecast tests:** average error, top five per position, rank correlation, captaincy and the chance of playing 60 minutes.
- **Decision test:** each source manages each season under one identical rule:
  - the advisor's squad optimizer picks a £100m squad at GW1;
  - one free transfer a week, banking up to five;
  - no hits or chips;
  - actual points, with automatic substitutions and FPL's selling prices.

  Keeping the GW1 squad all season is the no-transfer baseline.
- **Promotion rule** (fixed in [docs/nexus-roadmap.md](docs/nexus-roadmap.md) before the first run): `nexus`, `blend` or `ensemble` replaces the learned model only if, over both seasons, it has all three of:
  - more replay points;
  - a top five per position at least as good;
  - average error no more than 0.01 worse in any season.

Forecasts are cached per season in the model directory, so a rerun takes about a minute and rebuilds only a season with newly finished gameweeks. The report is saved as `nexus-backtest.json`.

**Latest result (6 December 2026): no switch.** `learned-hgb-v3` keeps advising.

- Nexus, the blend and the ensemble (below) all have lower average error than the learned model in both seasons, and more replay points in total.
- All three fail the top-five test, which carries the most weight: over both seasons, Nexus scores 4.33 per pick, the blend 4.50 and the ensemble 4.40, against 4.51 for the learned model.
- The gap comes from 2025-26. This season the ensemble beats the learned model on every measure, but 13 gameweeks are too few to decide.
- **With bookmaker odds in the match model**, the ensemble's pooled top five rose from 4.40 to 4.512, against the learned model's 4.514. It still fails the rule, by 0.002. Replay points are 2,765 against 2,688, and Nexus rose from 4.33 to 4.46. The rule is not relaxed for a near miss, so the live ledger decides next.
- **Rerun against the A4 champion (audit V4).** Those comparisons had reused champion forecasts cached before the suspension fix. Rebuilt, the learned model's pooled top five is 4.486 and its replay 2,769. The ensemble scores 4.439 and 2,827, the blend 4.409 and 2,885, and Nexus 4.464 and 2,767. Every challenger still fails the top-five test, the ensemble now by 0.047, so there is no switch. Cached forecasts now carry a fingerprint of their code, settings and data, so a stale cache cannot be reused again.

Full tables are in [docs/nexus-roadmap.md](docs/nexus-roadmap.md).

### The Nexus ensemble (in shadow)

`nexus-ensemble-v1` is a boosted-tree model over the learned model's features plus 14 Nexus component forecasts (minutes chances, expected goals and assists, clean-sheet chance, bonus and more). Its training inputs are built walk-forward. Its settings were chosen on 2023-24 and 2024-25 only, by a rule fixed beforehand.

```powershell
python -m fpl_nexus.models.ensemble select           # choose settings on the tuning seasons (about 20 minutes)
python -m fpl_nexus.models.ensemble predict --top 8  # forecast the next deadline
python -m fpl_nexus.models.ensemble predict --save   # also record it in the ledger as "ensemble"
```

The daily training workflow records the ensemble's forecast in the ledger, next to `learned`, `nexus` and FPL's own forecast. These live gameweeks are the clean test for any later switch.

### Experiments, kept and rejected

Every candidate is tested under a rule written down before it runs, and every result is kept, failures included, in the append-only `experiment_log` table (shown at `/nexus/accuracy`):

```powershell
python -m fpl_nexus.evaluate.experiments list        # every experiment and its decision
python -m fpl_nexus.evaluate.sequence run            # the GRU sequence model (needs torch; not a dependency)
python -m fpl_nexus.evaluate.premium                 # premium-player error by component (diagnosis)
python -m fpl_nexus.models.calendar check            # the football calendar (needs FOOTBALL_DATA_API_KEY)
```

- **Sequence model (GRU), rejected.** A recurrent network over each player's last 8 gameweeks, joined with the learned model's features. On 2025-26 its average error was slightly lower (0.969 against 0.977), but its top five per position was worse (4.37 against 4.535), so it ranks the best players worse and is not used. Re-judged against the A4 champion (4.479), it is still rejected.
- **Premium-player diagnosis (no change).** `python -m fpl_nexus.evaluate.premium` splits the error on £10m+ players by component. The learned model is unbiased on them overall. It runs 0.3 to 0.6 points low only for nailed starters who then played 60 minutes. Nexus's bonus for these players is too high in all five seasons, a candidate for its own fixed-rule test. Team goals, goal share and finishing show no stable bias.
- **Weekly price changes, passed.** From five seasons of weekly prices, ownership and transfers, a boosted-tree model gives each player's chance of a rise or fall in the week after the deadline. On held-out 2024-25 and 2025-26 its log loss was 0.187 and 0.181, against 0.280 and 0.275 for a transfer-threshold rule, with well-calibrated chances. The archive lacks verified deadline-price timestamps. `prices check` records the historical artifact, `prices publish` captures private shadow runs near a deadline and `prices score` checks them against observed price snapshots. The advisor does not use price chances.
- **Football calendar (D4), rejected.** Champions League dates from football-data.org (free key) as congestion features in the minutes model. On the rows next to a European match it helped in 2025-26 but hurt in 2024-25, so the fixed rule rejected it. The calendar is still collected.
- The full record, with dates and what each was tuned on, is in [docs/model-evaluation.md](docs/model-evaluation.md).

No points model can be close to perfect: a large part of each week's score is chance (a deflection, a red card, a late injury). The aim is to be measurably better than the alternatives on held-out seasons and on the live ledger, not to promise accuracy that no model has.

## What “live” means here

The match centre reloads the latest **warehouse snapshot** every minute. Ingestion is scheduled every **two hours**, but GitHub often starts it hours late, so points, prices and team news can lag the official game. The interface displays the last successful ingest timestamp; loading a page does not make the source data newer.

Gameweek analytics use confirmed finished weeks by default. Unfinished weeks are marked provisional. Saved FPL multipliers include autosubs, captain fallback and chips when those values have been published and ingested.

Research uses observed statistics and fixture difficulty. Lineup rehearsals use the hypothetical minutes you set. Chip scenarios do not confirm that a chip is available in your account.

The website does not execute FPL transfers, publish your lineup, log in to your FPL account, or generate new AI advice when refreshed. Optional pipeline authentication is separate and may fail if FPL changes its login flow; a manually confirmed state file remains the supported advisor workflow.

## Deployment

### Supabase

Apply `src/fpl_nexus/db/schema.sql` using the schema command. The schema enables public read-only policies for the Supabase `anon` role. Browser clients can read the exposed warehouse data; writes remain with the pipeline/database owner. This is a personal single-manager workspace, not a private multi-tenant account system.

### GitHub Actions

Add repository secrets:

| Secret | Purpose |
| --- | --- |
| `DATABASE_URL` | Hosted Postgres session-pooler connection string |
| `FPL_TEAM_ID` | Entry to ingest |

| Workflow | Runs | Does |
| --- | --- | --- |
| [Live ingest](.github/workflows/ingest.yml) | Scheduled every two hours (GitHub often runs it later), or manually | Builds the Docker image, checks the schema and ingests the current season |
| [Train points model](.github/workflows/train.yml) | After a successful ingest, daily at 05:30 UTC, or manually | Retrains, evaluates and publishes predictions. Automatic runs skip training while the published predictions are current. Then records the FPL Nexus match forecasts and expected points for the open deadline and publishes the simulated outlook for the website (shadow; a failure there never blocks training). Models and full reports are kept as artifacts for 30 days |
| [Deadline evidence](.github/workflows/evidence.yml) | Started on time by Supabase `pg_cron` ([`db/dispatch.sql`](src/fpl_nexus/db/dispatch.sql); `python -m fpl_nexus.db.dispatch status`), with GitHub's own schedule as a fallback: every 30 minutes for deadline prices, hourly for odds, EO and alerts, twice daily for overnight prices, three times daily for feeds | Runs separate collectors. ML dependencies install only within the deadline price window. The Odds API is read only in the 30 hours before a deadline and only with the `ODDS_API_KEY` secret; it is recorded as its own source, not a model input. News extraction runs on the local Ollama machine |
| [Quality checks](.github/workflows/checks.yml) | On pushes to `main` or `master`, and on pull requests | Runs the Python and web tests, linting and the production web build, with the ML dependencies and an isolated test database |

Training needs only `DATABASE_URL`. Run the historical backfill separately before the first training run.

### Vercel

1. Import this repository into Vercel.
2. Set **Root Directory** to `web`.
3. Add `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
4. Deploy through your normal repository workflow.

The app reads current warehouse data per request. Code changes require a deployment; new ingested scores or saved advisor rows do not require a rebuild. Local changes are not published automatically by this workspace.

## Development & validation

From the repository root:

```powershell
python -m pytest -q
python -m ruff check src tests
```

From `web/`:

```powershell
npm test
npm run lint
npx tsc --noEmit
npm run build
npm run start
```

The Python suite covers advisor rules, squad plans, team news, the elite benchmark, ingestion and the training audit. Tests that train or load a model are skipped without the `ml` extra.

The JavaScript suite uses Node's built-in test runner and the installed TypeScript compiler. Coverage includes analytics denominators, planner affordability and rollover, squad/bench constraints, autosub priority, cameo handling, captain fallback, fixture windows, local-state parsing, calendar output and CSV escaping.

Schema integration tests require `FPL_TEST_DATABASE_URL` to point at a dedicated database whose name ends in `_test`. They are skipped locally when that database is absent and run against an isolated Postgres service in CI.

## Project map

```text
src/fpl_nexus/
  api/                  FPL client
  ingest/               Current-season ingestion, historical backfills, bookmaker odds,
                        player snapshots and transfer flow
  db/                   Connections, schema and read-only views
  evaluate/             Prediction ledger, backtest, season plan replay, prospective check,
                        news ablation, explanations, monitoring
  models/               FPL Nexus models: match model (phase 1); scoring rules, player
                        history, component estimators and expected points (phase 2);
                        the ensemble (phase 5); start chances; club rotation profiles;
                        similar players and unusual finishing
  simulate/             FPL Nexus Monte Carlo gameweeks, bonus model and squad view (phase 3)
  optimize/             FPL Nexus multi-week transfer and chip plans, legality check and
                        simulated re-scoring (phase 4)
  news/                 News collection, local LLM extraction, retrieval and cited answers
  agents/               The gameweek brief (decision pipeline)
  advisor/              Advisor CLI and validation
    context, rules      Advisor context, FPL constraints and reply checks
    model, optimizer    Weekly scoring, ban risk, lineups and squad plans
    learned, features   Points model: training, gate and publishing
    evaluation          Walk-forward ranking comparison
    diagnostics         Training data checks
    news, dossier       Team news and the per-player report
    elite, field        Top-50 manager benchmark; top-10k effective ownership and rank odds
web/
  app/                  App Router pages, shared shell and design tokens
  components/           Interactive workspace and visual components
  lib/                  Queries, analytics, planning and studio logic
  lib/*.test.mjs        Frontend regression tests
tests/                  Python unit and schema-integration tests
grafana/                Dashboard and datasource provisioning
.github/workflows/      Scheduled ingestion, model training and quality checks
docs/                   Workflow guides, model and advisor audits
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Python cannot connect | Confirm the effective DSN. `DATABASE_URL` overrides `SUPABASE_DATABASE_URL`. Check whether local Docker is running or select the hosted session pooler. |
| The web app shows a connection error | Check `web/.env.local`, the project URL, public key, schema and read policies. Restart the dev server after changing environment variables. |
| New scores are missing | Inspect the last successful ingest time and the Actions run. Page refreshes do not call FPL directly. |
| The advisor reports `No module named 'scipy'` | Your install predates the SciPy dependency. Rerun `pip install -e ".[dev,ml]"`. |
| An advisor reply is rejected | Refresh ingestion, reconfirm state, regenerate the prompt and use the reply's matching context fingerprint. Do not reuse an old response after changing the squad, the news file or the data. |
| Scores are not predicted points | Read `ranking_policy.learned_model` in the prompt for the reason the model is inactive, then check the latest training run. |
| Team news has no effect | Check the prompt's `team_news` for rejected items. Dates, sources, and exact player and club names are required, and `fit` never raises availability. |
| The top-manager benchmark is unavailable | FPL's picks endpoint can return errors for a while after a deadline. Rerun the dossier later. |
| A draft or watchlist is missing | Local storage is scoped to this browser, origin and season. Use exports for backups; device-local data does not sync. |
| A player missed one match | Check subsequent team news. A single absence does not establish injury or a permanent loss of place. |

## Documentation

- [FPL Nexus roadmap](docs/nexus-roadmap.md)
- [Frontend guide](web/README.md)
- [Planning, watchlists and snapshot exports](docs/planning.md)
- [Advisor constraints and state format](docs/advisor-audit.md)
- [Model audit: data repairs, results and limits](docs/model-audit.md)
- [Model evaluation: metrics, promotion policy and the experiment record](docs/model-evaluation.md)
- [Data sources and licensing](docs/data-sources.md)
- [Gameweek decision engine](docs/decision-engine.md)
- [Blueprint gap analysis](docs/nexus-gap-analysis.md)
- [Official Fantasy Premier League help](https://fantasy.premierleague.com/help/faqs)

Historical data comes from the community-maintained [vaastav/Fantasy-Premier-League archive](https://github.com/vaastav/Fantasy-Premier-League). Current-season data comes from the official FPL API. Source availability, schedules and scoring corrections can change.

## License

[MIT](LICENSE). FPL Nexus is an independent companion and is not affiliated with the Premier League or Fantasy Premier League. Club names and related marks belong to their respective owners.
