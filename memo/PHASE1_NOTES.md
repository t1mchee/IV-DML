# Phase 1 — data ingestion: status and open items

Eight ingest modules implemented per the brief. Each exposes
`download() / clean() / validate() / run()`, writes a manifest.json under
`data/raw/<module>/`, and a parquet under `data/interim/<module>.parquet`.
`make data` runs the lot (cost-gated for the one Databento module).

## Inventory after one clean run

| Module | Rows | Coverage | Source | Status |
|---|---|---|---|---|
| `quarter_ends` | 84 | 2010-2030 | (computed) | OK |
| `treasurydirect` | 198 | 2010-01 → 2026-04 | fiscaldata.treasury.gov | OK |
| `fred` (VIX only) | 4,260 | 2010-01-04 → present | fredgraph.csv | OK |
| `fomc` | 146 | 2010-2027 (8/yr) | federalreserve.gov scrape | OK |
| `macro_releases` | 476 | 2010-2026 | (pattern generator) | **placeholder** |
| `nyfed_fr2004` | 682 | 2013-04-03 → present, weekly | NY Fed markets API | OK (history gap) |
| `bauer_swanson_mps` | 361 | 1988-02 → 2023-12, 293 scheduled | FRBSF xlsx | OK |
| `databento_zn` | — | gated | Databento GLBX.MDP3 | **awaits user OK on cost** |

## Substitutions vs original brief

The brief named two CME data sources I couldn't get freely. Replacements:

- **`cme_ff_futures` → `bauer_swanson_mps`.** The brief's plan was to compute
  the FOMC surprise from a 30-min window in front fed funds futures (Kuttner
  2001). Bauer-Swanson publish the orthogonalized version of exactly this
  surprise (`MPS_ORTH`, in basis points) for 1988-2023 — peer-reviewed,
  free, more rigorous than DIY (handles the "Fed responds to news" failure
  mode that contaminates raw fed-funds-futures shocks). This is the
  standard literature choice, so the swap is an upgrade. Headline IV in
  Phase 4 will use `MPS_ORTH`, scheduled meetings only, with raw `MPS` as
  a robustness check.
- **`cme_ty_ticks` → `databento_zn`.** Replaces the DataMine stub with
  Databento's GLBX.MDP3 dataset for ZN front-month continuous (`ZN.c.0`,
  Databento handles the roll). Cost-gated — see below.

## The one decision still owed: ZN tick cost

Live cost matrix from Databento (CME data starts 2010-06-06 there):

| Schema | Full 2010+ | 2020+ subsample | What it is |
|---|---|---|---|
| `ohlcv-1m` | $15 | — | 1-minute OHLCV (no signed flow) |
| `ohlcv-1s` | $136 | — | 1-second OHLCV |
| `trades` | $374 | **$131** | Trade prints + sizes |
| `mbp-1` | $593 | $322 | Top-of-book quotes + trades |
| `mbo` | (post-2017) | $368 | Full order-book messages |

Free credit on signup is $125. Pure `ohlcv-1m` is the only thing that fits
comfortably free, but without trades you can't sign flow independently of
returns and the impact regression collapses (signed volume becomes
`sign(return) × |volume|`, mechanically correlated with the LHS).

**My recommendation**: `trades` schema, 2020-01-02 to 2026-04-30, ~$131 (~$6
over the standard free credit, will likely cost a few real dollars).
Tick-rule signing in `clean()` is standard practice when only trades are
available. Headline study scope shrinks from 16 years to 6, but the 6 years
include the 2022-23 hiking cycle — exactly the high-vol regime where the
brief's hypothesis (impact bias differs in stress) is most testable.

To proceed once approved, I'll run:
```
uv run python -m fi_impact.ingest databento_zn --confirm-cost 140
```
The module won't fire without an explicit cost cap.

Alternative if you want a more conservative spend:
- `trades` 2022-01 → 2026-04 (~$60, ~3 years covering the hiking cycle only)
- `ohlcv-1m` full + `trades` 2022+ (~$75, full-coverage returns + signed
  flow only on the recent stress regime)

Tell me which.

## Other open items still surfaced from the original notes

1. **MOVE substitute.** Will use realized vol of TY (computable directly
   from the Databento data once we have it). Decided.
2. **FOMC statement release timestamps.** Defaulted to 14:00 ET,
   `release_time_verified=False`. With ZN ticks in hand, will derive the
   real release moment empirically from the volatility burst around the
   default time on each meeting day. Decided.
3. **Macro release timestamps.** Same approach: empirical detection from
   ZN ticks once we have them. Decided.
4. **NY Fed FR 2004 starts 2013-04-03.** Pre-2013 dealer positions remain
   unavailable — accept the shorter coverage for that one control.
5. **Quarter-end SIFMA holidays.** Weekday-only adjustment, accepted.
6. **CFTC TFF positioning.** Skipped for now per discretion; can add later
   if a control is needed.

## Repro

```sh
make data            # 7 modules, ~10s, free
# After approval:
uv run python -m fi_impact.ingest databento_zn --confirm-cost 140
make test            # unit tests against fixtures (no network)
```
