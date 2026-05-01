"""Baseline OLS price-impact regression (Phase 3).

Specification (Almgren et al. square-root impact):

    r_t = α + λ · sign(q_t) · |q_t|^0.5 + β'X_t + ε_t

with r_t the 5-min log return, q_t the signed volume in that 5-min window
(integer contracts, +buy / −sell from tick-rule signing), and X_t the control
vector. Standard errors are clustered by ET trading day.

We fit in three regimes — full sample, top-quartile-vol days, bottom-quartile-
vol days — using `vol_proxy_5d` as the daily-vol regime variable (MOVE
substitute; see PHASE1_NOTES / PHASE2_NOTES). Quartile cutoffs are computed on
DAILY median(vol_proxy_5d) so that within-day variation doesn't shuffle a
single day's bars across regimes.

Bars dropped from the regression:
  - r_5m null (first bar of the spine)
  - vol_proxy_5d null (first ~5 days, warmup)
  - crosses_gap=True (returns spanning a session/maintenance break)

Output: data/processed/ols_baseline_results.parquet — one row per regime with
λ, SE (day-clustered), t-stat, λ in bp per $100MM notional, n_obs, n_days, R².

Sanity gate: |λ_bp_per_100mm| should be in [0.1, 5] for the full sample. Outside
this range raises an error rather than silently writing implausible numbers.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import polars as pl
import statsmodels.formula.api as smf

from ..ingest._common import PROCESSED

log = logging.getLogger(__name__)

FEATURES_PATH = PROCESSED / "features_5min.parquet"
RESULTS_PATH = PROCESSED / "ols_baseline_results.parquet"

# ZN front-month contract face value in USD.
ZN_CONTRACT_FACE_USD = 100_000.0
# Notional benchmark for the headline impact estimate.
HEADLINE_NOTIONAL_USD = 100_000_000.0
# Contracts equivalent to one headline notional unit ($100MM / $100k face).
CONTRACTS_PER_HEADLINE = HEADLINE_NOTIONAL_USD / ZN_CONTRACT_FACE_USD  # 1000

# Sanity bounds for full-sample λ in bp per $100MM. Brief expects 0.5-2 bp;
# we allow [0.1, 5] to flag obvious wrong-units errors but tolerate noisy fits.
SANITY_LO_BP = 0.1
SANITY_HI_BP = 5.0

# Regression formula. Patsy expands C(...) into dummies (drop_first by default).
FORMULA = (
    "r_5m ~ q_signed_root + realized_vol_1h + vol_proxy_5d + vix_close "
    "+ days_to_next_fomc + days_to_next_auction + C(dow) + C(tod_session)"
)


def _bp_per_100mm(lambda_raw: float) -> float:
    """Translate raw λ into expected return for a $100MM signed trade, in bp."""
    return float(lambda_raw * np.sqrt(CONTRACTS_PER_HEADLINE) * 1e4)


def prepare(df: pl.DataFrame | None = None) -> pl.DataFrame:
    """Filter, sign-root the treatment, attach ET day, and add vol-regime quartile."""
    if df is None:
        df = pl.read_parquet(FEATURES_PATH)
    df = df.filter(~pl.col("crosses_gap") & pl.col("r_5m").is_not_null() & pl.col("vol_proxy_5d").is_not_null())
    df = df.with_columns(
        (pl.col("signed_volume").sign() * pl.col("signed_volume").abs().sqrt()).alias("q_signed_root"),
        pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.date().alias("day"),
    )
    daily_vol = df.group_by("day").agg(pl.col("vol_proxy_5d").median().alias("daily_vol")).sort("day")
    daily_vol = daily_vol.with_columns(
        pl.col("daily_vol").qcut(4, labels=["q1", "q2", "q3", "q4"], allow_duplicates=True).alias("vol_quartile")
    )
    df = df.join(daily_vol.select("day", "vol_quartile"), on="day", how="left")
    return df


def fit_regime(df: pl.DataFrame, regime_name: str) -> dict[str, float | int | str]:
    """Fit the baseline OLS on the given (already-filtered) DataFrame."""
    cols = [
        "r_5m",
        "q_signed_root",
        "realized_vol_1h",
        "vol_proxy_5d",
        "vix_close",
        "days_to_next_fomc",
        "days_to_next_auction",
        "dow",
        "tod_session",
        "day",
    ]
    # smf.ols silently drops rows with any NaN in the formula; we must do the
    # same drop explicitly so cov_kwds.groups aligns with the regression frame.
    pdf = df.select(cols).drop_nulls().to_pandas()
    res = smf.ols(FORMULA, data=pdf).fit(cov_type="cluster", cov_kwds={"groups": pdf["day"]})
    lam_raw = float(res.params["q_signed_root"])
    se_raw = float(res.bse["q_signed_root"])
    return {
        "regime": regime_name,
        "n_obs": int(res.nobs),
        "n_days": int(pdf["day"].nunique()),
        "lambda_raw": lam_raw,
        "se_raw": se_raw,
        "t_stat": lam_raw / se_raw if se_raw > 0 else float("nan"),
        "lambda_bp_per_100mm": _bp_per_100mm(lam_raw),
        "se_bp_per_100mm": _bp_per_100mm(se_raw),
        "r_squared": float(res.rsquared),
    }


def run() -> Path:
    log.info("loading features")
    df = prepare()
    log.info(
        "prepared %d bars across %d days; vol_quartile counts: %s",
        df.height,
        df["day"].n_unique(),
        dict(df.group_by("vol_quartile").agg(pl.len()).iter_rows()),
    )

    rows = [
        fit_regime(df, "full"),
        fit_regime(df.filter(pl.col("vol_quartile") == "q4"), "high_vol_q4"),
        fit_regime(df.filter(pl.col("vol_quartile") == "q1"), "low_vol_q1"),
    ]
    results = pl.DataFrame(rows)
    full = next(r for r in rows if r["regime"] == "full")
    full_lam_bp = float(full["lambda_bp_per_100mm"])
    if not (SANITY_LO_BP <= abs(full_lam_bp) <= SANITY_HI_BP):
        raise ValueError(
            f"full-sample λ = {full_lam_bp:.3f} bp per $100MM is outside the sanity "
            f"range [{SANITY_LO_BP}, {SANITY_HI_BP}] — check sign convention or units"
        )
    if full_lam_bp <= 0:
        raise ValueError(f"full-sample λ is non-positive ({full_lam_bp:.3f} bp) — sign error?")

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    results.write_parquet(RESULTS_PATH)
    log.info("wrote %s", RESULTS_PATH)
    for r in rows:
        log.info(
            "  %-12s n=%6d days=%4d  λ=%+8.3f bp/$100MM  (SE %.3f, t=%+5.2f)  R²=%.4f",
            r["regime"],
            r["n_obs"],
            r["n_days"],
            r["lambda_bp_per_100mm"],
            r["se_bp_per_100mm"],
            r["t_stat"],
            r["r_squared"],
        )
    return RESULTS_PATH
