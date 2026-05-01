# Phase 4 — IV-DML: weak first-stage, exactly as the brief flagged at 30%

## Headline: weak instruments across all three regimes

| Regime | n_obs | n_days | λ_IV (bp/$100MM) | bootstrap CI | First-stage F | Sargan p |
|---|---|---|---|---|---|---|
| **full** | 355,523 | 1,898 | **+3.10** | [+0.42, +5.82] | **2.2 ⚠️** | 0.041 |
| **high-vol Q4** | 74,794 | 479 | **+4.67** | [−0.37, +12.89] | **1.8 ⚠️** | 0.037 |
| **low-vol Q1** | 95,709 | 478 | **+0.53** | [−0.40, +1.24] | **5.9 ⚠️** | 0.021 |

All three first-stage F-stats are well below the F=10 weak-instrument threshold.
Per the brief: *"Weak instruments make the IV estimate worse than OLS, not
better, and we don't want to hide that."*

Sargan over-identification p-values are all in [0.02, 0.04], suggesting the
three instruments do not satisfy the over-identifying restrictions at the 5%
level — consistent with at least one of them being non-exogenous (likely the
quarter-end indicator, which has no surprise component).

## Side-by-side with the OLS baseline

| Regime | λ_OLS | λ_IV | IV / OLS | OLS in IV's CI? |
|---|---|---|---|---|
| full | 0.85 | 3.10 | 3.6× | No (CI excludes 0.85) |
| high-vol | 1.31 | 4.67 | 3.6× | Yes (CI is huge) |
| low-vol | 0.53 | 0.53 | 1.0× | Yes |

The pattern *would* be interpretable if the F-stats were not so weak: in a
weak-instrument regime, point estimates are biased toward OLS *and* have wide
CIs, so the IV "headline" of 3.1 bp is not credible as a causal estimate.

## Per-instrument first-stage diagnostics (full sample)

| Instrument | Coef on t̃ | t-stat | F (single) | Partial R² |
|---|---|---|---|---|
| z_auction (auction surprise × in-window) | +1.91 | +1.13 | 1.3 | 1×10⁻⁵ |
| z_fomc (MPS_ORTH × in-window) | **−1.50** | **−2.08** | 4.4 | 1×10⁻⁵ |
| z_qe (quarter-end window indicator) | +4.76 | +0.95 | 0.9 | 1×10⁻⁵ |

`z_fomc` has the *correct* sign (hawkish surprise → bond selling → negative
signed flow) and is the only one with a t-stat > 2. `z_auction` and `z_qe`
contribute essentially no first-stage explanatory power.

## What this means

The brief assigned 30% probability to this exact outcome and prescribed the
backup: *"lean harder on FOMC-window and quarter-end instruments, narrow the
analysis to those subsamples, and reframe as 'impact during scheduled macro
events.'"*

I tried two of the prescribed narrowings (event-day-only sample, single
instrument) — both still have F < 10. The candid summary:

- **`z_fomc` alone** (event-day only, just-identified): λ = +6.1 bp, SE = 3.8,
  F = 4.4. Not weak-instrument-clean.
- **`z_auction` alone**: λ = +2.2 bp, F = 1.3. Effectively no signal.
- **`z_qe` alone**: λ = +0.8 bp, F = 0.9. The window indicator has too little
  cross-sectional variation in z (it's binary, mostly 0).

## The candid options for next steps

1. **Accept and reframe.** Report OLS results as the headline (with the brief's
   sanity range met) and Phase 4 as "first-stage power analysis." The
   contribution becomes "we tried these three natural instruments, none are
   strong enough to replace OLS in this market." That's a real finding.
2. **Strengthen z_auction.** The current "size minus 4-week trailing avg"
   surprise is small — Treasury rarely deviates from announced sizes by much.
   Better: scrape primary-dealer survey forecasts and use forecast errors.
   That's per-auction work — not free, but doable.
3. **Strengthen z_fomc.** MPS_ORTH variation is concentrated in a few large
   surprises (FOMC pivot moments). Restricting to non-trivial surprises
   (|MPS_ORTH| > 1 bp) might lift first-stage power but reduces sample to
   ~10 events. Borderline.
4. **Add new instruments.** ECB / BoJ overnight policy-rate moves bleed into
   US 10y; Bond-market open after weekends; option-expiry dates. Each adds
   one more shot at first-stage power.
5. **Walk away from IV.** Some markets just don't have clean exogenous
   variation in flow at high frequency. The headline "OLS impact estimate
   for ZN, with diagnostics showing why a clean IV alternative is
   infeasible with public data" is a publishable contribution.

My lean: **(1) + (3) combined.** Make the headline of the memo "we ran the
sanity-checked OLS impact and tried the canonical IV instruments; instruments
were weak; here's the lessons-learned table." Add a follow-up subsection
sketching options (2)-(4) as next-iteration improvements.

## Caveats / methodology

- **Cross-fit**: 5-fold day-grouped CV with `sklearn.model_selection.GroupKFold`
  (no observation appears in both train and test for any day).
- **Nuisance learner**: `lightgbm.LGBMRegressor` with modest hyperparameters
  (200 trees, lr=0.05, num_leaves=31). Fit Ê[Y|X], Ê[T|X], Ê[Z_j|X] separately
  per fold.
- **2SLS**: `linearmodels.IV2SLS` on the residualized variables, with
  cluster-robust SE by ET trading day.
- **Bootstrap**: pairs bootstrap by day, 1000 reps, on the *residualized*
  arrays (nuisance fits not refit per replicate — standard fast-DML approach;
  ignores estimation variance from the nuisance step but that's small relative
  to the second-stage variance here).
- **FOMC roll-day data gap from Phase 2** removed 4/31 scheduled meetings
  2020-2023 from the `z_fomc` non-zero population. Worth re-pulling as
  `ZN.v.0` (PHASE2_NOTES) before declaring the FOMC instrument dead.
- Sample window is 2020-2026 (Phase 1 budget constraint). The brief's
  hypothesis "OLS biased up in liquid regimes, biased down in stress" cannot
  be tested cleanly here because the IV is too noisy.

## Output

`data/processed/iv_dml_results.parquet` — one row per regime with λ_IV (raw +
bp/$100MM), SE, day-clustered analytical CI, bootstrap CI, first-stage F,
partial R², Sargan J, p-value, n_obs, n_days.

## Repro

```sh
make estimate     # runs OLS baseline + IV-DML in ~50s, writes both result parquets
```
