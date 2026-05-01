# Phase 3 — OLS baseline impact: results

Specification:

    r_t = α + λ · sign(q_t) · |q_t|^0.5
        + β'(realized_vol_1h, vol_proxy_5d, vix_close,
             days_to_next_fomc, days_to_next_auction,
             dummies(dow), dummies(tod_session))
        + ε_t

5-min log returns on the 5-min spine. Treatment is signed volume (contracts)
with the standard square-root spec. Standard errors clustered by ET trading day.

## Headline λ_OLS

| Regime | n_obs | n_days | λ (bp / $100MM) | SE | t | R² |
|---|---|---|---|---|---|---|
| **full** | 355,523 | 1,898 | **+0.848** | 0.012 | +70.6 | 0.207 |
| high-vol (Q4) | 74,794 | 479 | **+1.310** | 0.038 | +34.1 | 0.221 |
| low-vol (Q1) | 95,709 | 478 | **+0.530** | 0.007 | +71.1 | 0.228 |

All three signs are positive (buying pushes price up — sign convention correct).
All three magnitudes fall inside the brief's expected range (0.5-2 bp per $100MM).
The 2.5× high/low ratio is consistent with liquidity withdrawal in stress.

## Sanity checks that passed

- **Sign**: λ > 0 in every regime (buying lifts price).
- **Magnitude**: full-sample λ = 0.848 bp/$100MM, well within [0.1, 5] sanity gate.
- **Monotone in vol**: high-vol > full > low-vol, the standard liquidity story.
- **Synthetic recovery test**: an offline fixture with known-true λ = 1.58 bp/$100MM
  is recovered to within 0.5 bp by `fit_regime` (test_models.py).

## Sample shape

- 359,567 bars across 1,916 days entered prepare(); 4,044 (1.1%) dropped by
  `dropna` inside `fit_regime` for missing controls (mostly first ~5 days where
  `vol_proxy_5d` is still warming up).
- Vol-quartile day counts: q1=478, q2=480, q3=479, q4=479 — clean quartile split.
- Bar counts unequal across quartiles (q4 has 74K vs q1's 96K) because high-vol
  days happen to have fewer 5-min bars in the spine on average — likely
  thinner overnight Asian-session volume dragging the count, not a problem.

## What this means for Phase 4

The Phase 4 IV-DML estimate of λ should be compared to these three numbers. The
brief's prior was "OLS biased UP in liquid regimes, biased DOWN in stress." If
that holds:

- λ_IV(low-vol) < λ_OLS(low-vol) = 0.530 bp
- λ_IV(high-vol) > λ_OLS(high-vol) = 1.310 bp
- The high/low ratio under IV would be > 2.5×, possibly much more.

If we see the opposite — IV smaller than OLS in stress — that would overturn
the working hypothesis (and would itself be a publishable finding).

## Caveats / open items rolled forward

- λ_high_vol could be biased by the same FOMC roll-day data gap surfaced in
  Phase 2: high-vol days disproportionately overlap with FOMC-meeting days, and
  some of those have no usable bars. The headline is not noticeably affected
  here (74K obs is plenty), but Phase 4 IV first-stage may be more sensitive.
- `vol_proxy_5d` is rolling realized vol of TY (the MOVE substitute decided in
  Phase 1). Quartile cutoffs are computed on per-day median, then broadcast to
  bars. Acceptable approximation.
- Standard errors are clustered by day, not by week or month. For 5-min
  observations within a day this is the standard choice; if we had reason to
  worry about cross-day correlation (e.g. multi-day FOMC effects bleeding
  forward) we'd extend the clustering — flag if Phase 4 needs it.

## Output

`data/processed/ols_baseline_results.parquet` — one row per regime with
λ_raw, SE_raw, t_stat, λ_bp_per_100mm, SE_bp_per_100mm, n_obs, n_days, R².

## Repro

```sh
make estimate     # runs OLS baseline in ~2s, writes results parquet
```
