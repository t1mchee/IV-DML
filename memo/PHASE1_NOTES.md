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
| `databento_zn` | 1,674,828 | 2020-01-02 → 2026-04-29, 1-min bars | Databento GLBX.MDP3 | OK ($131.10 spent) |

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

## ZN data — landed

Pulled `trades` schema for `ZN.c.0` (front-month continuous), 2020-01-02 to
2026-04-30, billed $131.10 against the $140 confirm-cost cap.

- Raw: 1.4 GB `.dbn.zst` (Databento native), 2.5 GB intermediate trades
  parquet, both kept under `data/raw/databento_zn/`.
- Cleaned: 1,674,828 1-minute bars (16 MB parquet) under
  `data/interim/databento_zn.parquet`. Schema:
  `minute, open, high, low, close, volume, signed_volume, n_trades`.
- Net signed-flow imbalance: −0.34% over 1.83B contracts traded — clean
  evidence the tick rule is well-balanced.
- Three days flagged "degraded" by Databento at download time
  (2020-02-27, 2020-02-28, 2020-06-30). Surfaced; non-blocking but worth
  flagging if Phase 4 first-stage F is weak around those dates.

**Signed-flow caveat (architectural):** the `trades` schema doesn't include
quotes, so we can't run true Lee-Ready (trade vs midpoint). We use the pure
tick test (uptick=buy, downtick=sell, zero-tick carries forward last sign).
This is the standard fallback in the literature when only trade prints are
available. If you'd rather have true Lee-Ready, the upgrade is `mbp-1` schema
(top-of-book quotes alongside trades) — costs ~$320 for the same date range.

## Original cost matrix (kept for reference)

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
make test            # unit tests against fixtures (no network)
# Re-pull ZN if you want to refresh / extend coverage:
uv run python -m fi_impact.ingest databento_zn --confirm-cost <usd>
```
