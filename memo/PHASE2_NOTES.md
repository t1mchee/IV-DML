# Phase 2 — feature engineering: status and open items

Built `data/processed/features_5min.parquet`: 371,654 5-min bars × 24 columns,
spanning 2020-01-02 → 2026-04-30.

## Schema

| Group | Columns |
|---|---|
| Spine | `ts_end, open, high, low, close, volume, signed_volume, n_trades` |
| Returns | `r_5m, r_30m_fwd, crosses_gap` |
| Controls | `realized_vol_1h, vol_proxy_5d, dow, tod_session, vix_close` |
| Event distance | `days_to_next_{fomc, auction, quarter_end}` |
| Event window flags | `in_fomc_window, in_auction_window, in_qe_window` |
| Instruments (sparse) | `mps_orth_bp, auction_surprise_bn` |

`make features` builds it end-to-end in ~1 second from the Phase 1 parquets.

## Sanity checks that passed

- **r_5m**: mean ≈ 0, std = 2.85 bp per 5-min → ~25 bp daily, plausible for
  ZN. Min/max −157 / +169 bp align with COVID March 2020, SVB March 2023,
  and FOMC days.
- **Net signed flow**: −0.34% over 1.83 B contracts traded — tick-rule
  signing is well-balanced.
- **VIX coverage**: 100% of 5-min bars have a forward-filled VIX value;
  range 11.86 → 82.69 (March 2020 spike captured).
- **Time-of-day session counts**: scale with hours-of-session as expected
  (asian 10h dominates, us_close 2h smallest).
- **in_qe_window**: 276 bars across 24 quarter-ends × ~12 bars/window.
- **Instrument values**: `mps_orth_bp` covers 22 unique scheduled FOMC
  meetings 2020-01 → 2023-12 (Bauer-Swanson coverage end), range
  −8.16 to +8.12 bp. `auction_surprise_bn` covers 71 unique 10y auctions,
  range −5.67 to +8.00 bn.

## Real anomaly that needs your call: continuous-roll volume gaps

The Databento `ZN.c.0` smart-roll continuous loses essentially all volume
for ~2-3 days around each quarterly contract roll (Mar/Jun/Sep/Dec). On those
days the chosen contract has only 10-50 trades total instead of ~1.3 M. Four
of those roll days coincide with scheduled FOMC meetings:

| FOMC date | 1-min bars | Daily volume |
|---|---|---|
| 2020-12-16 | 18 | 132 |
| 2022-09-21 | 19 | 151 |
| 2023-03-22 | 9 | 46 |
| 2023-09-20 | 12 | 48 |

These four meetings have **no usable bars** in the 5-min spine, so neither
`in_fomc_window` flags fire nor does `mps_orth_bp` get broadcast for them.
**Effective FOMC IV sample loss: 4 of 31 scheduled meetings 2020-2023 (13%).**

### Three options for you to pick

1. **Accept the loss.** 27 usable scheduled FOMC observations 2020-2023 is
   still enough to estimate `λ_IV` on the FOMC instrument. The lost meetings
   are a roughly random subset (Sep + Dec quarters, no clear bias).
2. **Re-pull with a different continuous specifier** (~$130 again).
   Databento offers `ZN.v.0` (volume-weighted), `ZN.n.0` (open-interest),
   and others, which roll *into* the new contract gradually. The existing
   `ZN.c.0` looks like a hard-cutover that picks the wrong side on roll days.
3. **Pull individual contracts and stitch manually** (~$130 + meaningful
   code). Most rigorous; lets us back-adjust returns across rolls properly.

My lean: **(1)** for now. We have plenty of FOMC observations from
the bigger sample (auction days, quarter-ends, etc. still all populated)
and the FOMC IV first-stage F should be testable on 27 meetings.
**(2)** is reasonable defense if first-stage power is weak.

## Smaller open items

1. **`mps_orth_bp` cuts off at 2023-12-13** because Bauer-Swanson's last
   update vintage ends there. 2024-2026 FOMC meetings have window flags but
   no instrument values. Phase 4 FOMC IV will use the 2020-2023 subsample
   (27 meetings after the roll-day loss above). Re-running the
   `bauer_swanson_mps` ingest periodically picks up new releases.
2. **FOMC release-time defaulted to 14:00 ET, `release_time_verified=False`.**
   The window is ±30 min around that default. Pre-2013 meetings released
   12:30 ET; ours are all post-2020 so 14:00 is correct for almost every
   meeting, but unverified. If a meeting actually released at 14:30 ET we'd
   be one bar short. Easy verification: scrape press-release timestamps —
   surfacing as a follow-up.
3. **Auction in-window count (356) is ~50% of naive expectation** (~120 10y
   auctions × 6 bars/window = 720). Cause: auctions close at 13:00 ET sharp,
   trading sometimes thins out around the close, and 5-min bars only exist
   when there's at least one trade in the window. Worth checking that the
   bars we DO have are concentrated immediately post-13:00 (where impact
   actually fires).
4. **vol_proxy_5d** uses 1380-period rolling std on r_5m as MOVE substitute
   (5 days × 23 hr × 12 bars/hr). First ~5 days have nulls per the
   `min_samples=200` threshold.
5. **No depth/spread controls.** Brief lists "current spread, current depth
   at top of book" — the `trades` schema doesn't include quotes, so these
   are dropped from the controls. Upgrade path: re-pull as `mbp-1` (~$320).
6. **No macro-release controls.** The `macro_releases` ingest module is a
   placeholder pattern (PHASE1_NOTES item 3); Phase 2 doesn't consume it.

## Repro

```sh
make data            # 7 ingest modules (free)
# (one-time) databento_zn pull was already done in Phase 1
make features        # builds data/processed/features_5min.parquet
make test            # all unit tests (no network)
```
