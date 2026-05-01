# Project plan for a coding agent: Causal price impact in Treasury futures

This is structured as a brief you'd hand to Claude Code, Cursor, or a similar agent, with enough specificity that it can execute with minimal back-and-forth but enough room for it to make sensible local decisions. I'm assuming you'll review milestones, not every commit.

## Project framing

Build an instrumental-variable, double-machine-learning estimator of price impact in 10-year Treasury futures (TY), compare it against the standard OLS impact estimate, and characterize where and when the two diverge. Deliverable is a reproducible repository plus a one-page memo with one headline plot and one headline number.

## Stack and conventions

Python 3.11+. Use `uv` for environment management. Core libs: `polars` for data (not pandas, the data volumes will hurt), `duckdb` for ad-hoc SQL over parquet, `numpy`, `scipy`, `statsmodels`, `linearmodels` (has IV2SLS and clustered SE built in), `econml` (Microsoft's DML library, has `OrthoIV` which is exactly what we need), `scikit-learn`, `lightgbm`, `matplotlib` for plots. No deep learning, no torch.

Repo layout:

```
fi-impact/
  data/
    raw/           # immutable downloads, gitignored
    interim/       # cleaned, parquet
    processed/     # analysis-ready, parquet
  src/
    fi_impact/
      ingest/      # one module per data source
      features/    # flow signing, vol, controls
      instruments/ # one module per IV
      models/      # ols baseline, iv-dml estimator
      eval/        # diagnostics, plots
  notebooks/       # exploratory only, never imported
  tests/
  memo/            # final writeup as quarto or md
  pyproject.toml
  README.md
```

Every dataset gets a `manifest.json` with source URL, download date, file hashes, and a one-line description. Every transformation is a pure function with tests. No notebooks in the critical path.

## Phase 0: scaffolding (agent should do this first, half a day)

Initialize the repo, set up `uv`, write a `Makefile` with targets `make data`, `make features`, `make estimate`, `make memo`. Add `pre-commit` with `ruff` and `mypy`. Set up a `pytest` skeleton. Confirm everything runs end-to-end on a stub before writing real code.

The agent should commit this and stop for review. If the scaffolding is wrong, every later phase compounds the problem.

## Phase 1: data ingestion (3-5 days of agent time)

Each data source is a separate ingest module. Each module has: a `download()` function that fetches from source and writes raw files, a `clean()` function that produces a parquet in `data/interim/`, and a `validate()` function that checks the cleaned data against expected schema and basic sanity bounds.

**Datasets to ingest:**

1. **TY futures tick data, 2010-present, from CME DataMine.** This is the spine. Agent needs to handle the contract roll explicitly: build a continuous front-month series with roll dates documented, plus keep individual contract series available. Tick data will be tens of GB; store as partitioned parquet by month. Schema: timestamp (microsecond), price, size, aggressor side if available, bid, ask, bid size, ask size.

2. **Auction calendar and results from TreasuryDirect.** Endpoint: `https://www.treasurydirect.gov/TA_WS/securities/announced` and `/auctioned`. Pull all 10y note auctions and reopenings 2010-present. Schema: announcement date, auction date, settlement date, announced size, awarded size, bid-to-cover, indirect bid percentage, high yield.

3. **Fed funds futures from CME.** Daily settle prices for the front 12 contracts. Used to construct policy-rate-expectation surprises around FOMC.

4. **FOMC meeting calendar and statement release timestamps from the Federal Reserve.** Free, structured. The release timestamp matters because the surprise is computed in a 30-minute window around it.

5. **Macro release calendar: NFP, CPI, GDP advance.** Release timestamps from BLS and BEA, scheduled in advance. Free.

6. **Quarter-end and GSIB reporting dates.** Just a calendar of last-business-day-of-quarter and end-of-year. Trivial.

7. **VIX and MOVE indices.** Daily, FRED. Used as control regressors and regime indicators.

8. **Primary dealer positions, FR 2004 weekly.** NY Fed publishes this. Used as a control.

For each ingest module, write a test that loads a tiny fixture and validates the schema. Don't test against the real data in CI, just the structure.

**Critical agent instruction:** if any data source returns suspicious results (huge gaps, schema changes, prices that look implausible), STOP and surface the issue, don't paper over it. Treasury data has subtle gotchas (the 2020 auction calendar got jumbled by COVID, some months have multiple reopenings, etc.) and silent fallbacks will poison everything downstream.

## Phase 2: feature engineering (2-3 days)

**Returns.** Compute log returns at 1-minute, 5-minute, and 30-minute horizons from the TY tick series. Annualize where appropriate. Handle the roll: returns across roll dates use the back-adjusted continuous series, but flag those observations and exclude them from the headline analysis.

**Signed flow.** Compute signed volume per minute using the Lee-Ready algorithm: a trade above the prevailing midpoint is a buy, below is a sell, at the midpoint use the tick rule (compare to previous trade price). Aggregate signed volume to the same horizons as returns.

**Controls.** For each timestamped observation, compute: realized vol over the prior hour, time-of-day dummies (Asian, European, US session, last hour before close), day-of-week, days-to-next-FOMC, days-to-next-auction, current spread, current depth at top of book, MOVE index level.

**Surprise components for instruments.**

- *Auction surprise*: announced size minus a 4-week trailing average of announced sizes (Treasury changes auction sizes in chunks, so this is a defensible expected-value proxy). Better version: scrape primary dealer survey forecasts if available.
- *FOMC surprise*: change in front fed funds futures price in a 30-min window straddling the statement release, scaled to basis points of expected fed funds rate change.
- *Macro surprise*: standardized surprise from a Bloomberg consensus if accessible, otherwise change in TY futures itself in the 5-min window post-release (note: this is a degenerate instrument for our purposes since it's defined from the dependent variable; do NOT use this one without thinking carefully).

The macro-surprise issue is exactly the kind of subtle problem the agent should flag rather than just code through. If you can't get Bloomberg consensus surveys, drop the macro-release instrument entirely and rely on the auction and FOMC ones, which are clean.

## Phase 3: baseline OLS impact model (1 day)

Estimate the standard correlational impact model:

$$r_t = \alpha + \lambda \cdot \text{sign}(q_t) \cdot |q_t|^{0.5} + \beta' X_t + \epsilon_t$$

where $r_t$ is the 5-minute log return, $q_t$ is signed volume in that 5-minute window, and $X_t$ is the control vector. The square-root specification is standard (Almgren et al.). Cluster standard errors by day.

Estimate this in three regimes: full sample, high-vol days (top quartile MOVE), and low-vol days. Save the estimated $\hat{\lambda}_{OLS}$ for each regime as the comparison baseline.

Sanity checks the agent should run automatically: $\hat{\lambda}_{OLS}$ should be positive and on the order of 0.5-2 basis points per $100MM notional. If it's not, something is wrong with the sign convention or the units. Don't proceed to phase 4 until the baseline is sane.

## Phase 4: IV-DML impact estimator (3-4 days, this is the core)

Use `econml.iv.dml.OrthoIV` or implement the estimator directly. The setup:

- Outcome: $r_t$ (5-min return)
- Treatment: $q_t$ (5-min signed volume)
- Instruments: indicators for (auction-day window, FOMC window, quarter-end window) interacted with their respective surprise magnitudes
- Controls: $X_t$ from phase 2

Cross-fit with 5 folds, splitting on *days* not on observations (this is critical, observations within a day are correlated). First-stage learner: gradient boosting (lightgbm). Second-stage: linear in treatment with ML-residualized outcome and treatment.

**First-stage diagnostics the agent must report:**

- F-statistic for instruments in the first stage, per regime
- Partial R² of instruments after controls
- A Sargan/Hansen J-test if multiple instruments

If first-stage F is below 10 for any regime, flag prominently in the output. Weak instruments make the IV estimate worse than OLS, not better, and we don't want to hide that.

**Output:** $\hat{\lambda}_{IV}$ per regime, with bootstrap confidence intervals (pairs bootstrap, clustered by day, 1000 reps).

## Phase 5: comparison and analysis (2 days)

The headline plot: x-axis is OLS impact estimate per regime, y-axis is IV impact estimate per regime, with confidence intervals as crosses. A 45-degree line shows where they agree. Points off the line are the interesting cases.

Secondary plots:

- Impact decay function: regress $r_{t+k}$ on $q_t$ for $k = 1, 5, 15, 30, 60$ minutes, both OLS and IV, plot the decay curves. Permanent vs transient impact.
- Regime decomposition: $\hat{\lambda}_{IV} - \hat{\lambda}_{OLS}$ over time, rolling 6-month estimates. Does the bias change?

Headline number: the basis-point difference between the two estimators for the average trade size in the high-vol regime, expressed as "the OLS model over/underestimates impact by X bp on a $Y MM notional trade in stress regimes."

## Phase 6: memo and repo polish (2 days)

One page. Top: the question, the answer, the number. Middle: the headline plot. Bottom: methodology in three sentences, caveats in three sentences, link to repo. Appendix has the regression tables and diagnostics. Use Quarto or just markdown to PDF.

The README has a 30-second pitch, a reproduction recipe (`make all`), and a "what this isn't" section that pre-empts the obvious objections. The "what this isn't" section is the part juniors always skip and it's the part senior people read first.

## What the agent should NOT do without asking

Don't switch the dependent variable to something other than mid-quote returns without checking. Don't add deep learning anywhere; the IV-DML framework's whole point is that the ML is a nuisance-function fitter, not a forecaster. Don't expand to corporates or other futures contracts before the TY analysis is complete and reviewed; scope creep on a first project is the silent killer. Don't regenerate plots with different aesthetics every five minutes; pick a style early and stick with it.

## What I want the agent to surface to me, not decide alone

Any data anomaly that requires a judgment call (gaps, suspicious prints, schema changes). Any case where an instrument has weak first-stage power. Any result that contradicts the prior I sketched in the previous message (OLS biased up in liquid regimes, biased down in stress). Any temptation to drop observations to make a result look cleaner.

## Time budget

Total: roughly 3 weeks of focused agent time, assuming I review at the phase boundaries. Phases 1 and 4 are the long poles. If something blows up, it'll be the first-stage power on auction-surprise instruments, which I'd put at maybe 30% probability of being too weak to support headline claims. Backup plan if that happens: lean harder on FOMC-window and quarter-end instruments, narrow the analysis to those subsamples, and reframe as "impact during scheduled macro events."

## Concrete first prompt to the agent

> Read PROJECT.md (this document, saved at repo root). Set up phase 0 scaffolding only. Initialize the repo, create the directory structure, set up uv with the listed dependencies, configure pre-commit and pytest, write a stub Makefile with the targets that just echo their names. Confirm `make all` runs end-to-end on stubs. Commit and stop. Do not begin phase 1 until I review.

Then phase by phase from there, reviewing the data inventory after phase 1 and the baseline numbers after phase 3 before letting it loose on the IV estimator.
