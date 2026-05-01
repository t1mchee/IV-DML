"""IV-DML price-impact estimator (Phase 4).

Outcome:    r_5m
Treatment:  q_signed_root = sign(q) · |q|^0.5  (q = signed_volume in 5-min window)
Instruments (3 total — sparse, ≈0 outside event windows):
    z_auction    auction_surprise_bn × in_auction_window
    z_fomc       mps_orth_bp        × in_fomc_window  (Bauer-Swanson MPS_ORTH)
    z_qe         in_qe_window indicator (no surprise magnitude)
Controls X: same as OLS baseline — realized_vol_1h, vol_proxy_5d, vix_close,
            days_to_next_{fomc,auction}, dummies(dow), dummies(tod_session).

Algorithm (DML-IV with cross-fitting):
  1. Day-grouped 5-fold CV. For each fold, fit lightgbm nuisance models on TRAIN:
        Ê[Y|X], Ê[T|X], Ê[Z_j|X]  for j ∈ {auction, fomc, qe}
     Predict on TEST and compute residuals: ỹ, t̃, z̃.
  2. Stack residuals across folds.
  3. Fit 2SLS on (ỹ, t̃, z̃) with day-clustered SE via linearmodels.IV2SLS.
  4. Diagnostics:
       - First-stage F (joint significance of z̃ in predicting t̃).
       - Partial R² of the first stage.
       - Sargan / Hansen J test for over-identification.
  5. Bootstrap: residual pairs bootstrap by day, 1000 reps → percentile CIs.

Three regimes — full, top-quartile-vol, bottom-quartile-vol — share one set
of nuisance fits (full sample), then run 2SLS + bootstrap on the regime-filtered
residuals. This is faster and uses more data for nuisance fitting.

Output: data/processed/iv_dml_results.parquet — one row per regime with
λ_IV (raw + bp/$100MM), SE, day-clustered analytical CI, bootstrap CI,
first-stage F, partial R², Sargan J p-value, n_obs, n_days.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import polars as pl
import statsmodels.api as sm
from linearmodels.iv import IV2SLS
from sklearn.model_selection import GroupKFold

from ..ingest._common import PROCESSED
from . import ols_baseline

log = logging.getLogger(__name__)

FEATURES_PATH = PROCESSED / "features_5min.parquet"
RESULTS_PATH = PROCESSED / "iv_dml_results.parquet"

# LightGBM hyperparameters — modest and fast (we're fitting nuisance, not forecasting).
LGB_PARAMS = dict(
    n_estimators=200,
    learning_rate=0.05,
    num_leaves=31,
    min_data_in_leaf=200,
    feature_fraction=0.8,
    bagging_fraction=0.8,
    bagging_freq=5,
    verbose=-1,
)

CONTROL_NUMERIC = [
    "realized_vol_1h",
    "vol_proxy_5d",
    "vix_close",
    "days_to_next_fomc",
    "days_to_next_auction",
]
CONTROL_CATEGORICAL = ["dow", "tod_session"]
INSTRUMENT_COLS = ["z_auction", "z_fomc", "z_qe"]

N_FOLDS = 5
N_BOOT = 1000
F_WEAK_THRESHOLD = 10.0
SEED = 42


@dataclass
class CrossfitResiduals:
    """Stacked DML residuals across all CV folds, plus the day index."""

    y: np.ndarray
    t: np.ndarray
    z: np.ndarray  # shape (n, 3)
    day: np.ndarray  # ET trading day per row, length n
    vol_quartile: np.ndarray  # for downstream regime filtering


def prepare(df: pl.DataFrame | None = None) -> pl.DataFrame:
    """Same prep as OLS baseline + null→0 fill of instrument values."""
    df = ols_baseline.prepare(df)
    df = df.with_columns(
        pl.col("auction_surprise_bn").fill_null(0.0).alias("z_auction"),
        pl.col("mps_orth_bp").fill_null(0.0).alias("z_fomc"),
        pl.col("in_qe_window").cast(pl.Float64).alias("z_qe"),
    )
    return df


def _build_design(df: pl.DataFrame) -> pd.DataFrame:
    """Return a pandas frame with all columns the crossfit needs, NaN-dropped."""
    cols = ["r_5m", "q_signed_root", *INSTRUMENT_COLS] + CONTROL_NUMERIC + CONTROL_CATEGORICAL + ["day", "vol_quartile"]
    pdf = df.select(cols).drop_nulls(subset=["r_5m", "q_signed_root", *CONTROL_NUMERIC]).to_pandas()
    # Categorical encoding for lightgbm — pandas categorical dtype; lgb handles natively.
    for c in CONTROL_CATEGORICAL:
        pdf[c] = pdf[c].astype("category")
    return pdf


def crossfit(pdf: pd.DataFrame) -> CrossfitResiduals:
    """Day-grouped 5-fold CV crossfit. Returns stacked residuals."""
    feat = CONTROL_NUMERIC + CONTROL_CATEGORICAL
    X = pdf[feat]
    y = pdf["r_5m"].to_numpy()
    t = pdf["q_signed_root"].to_numpy()
    Z = pdf[INSTRUMENT_COLS].to_numpy()
    groups = pdf["day"].to_numpy()

    y_resid = np.zeros_like(y)
    t_resid = np.zeros_like(t)
    z_resid = np.zeros_like(Z)

    cv = GroupKFold(n_splits=N_FOLDS)
    for fold_i, (tr, te) in enumerate(cv.split(X, y, groups=groups), 1):
        log.info("  fold %d/%d: train %d rows / test %d rows", fold_i, N_FOLDS, len(tr), len(te))
        m_y = lgb.LGBMRegressor(**LGB_PARAMS, random_state=SEED).fit(
            X.iloc[tr],
            y[tr],
            categorical_feature=CONTROL_CATEGORICAL,
        )
        m_t = lgb.LGBMRegressor(**LGB_PARAMS, random_state=SEED).fit(
            X.iloc[tr],
            t[tr],
            categorical_feature=CONTROL_CATEGORICAL,
        )
        y_resid[te] = y[te] - m_y.predict(X.iloc[te])
        t_resid[te] = t[te] - m_t.predict(X.iloc[te])
        for j in range(len(INSTRUMENT_COLS)):
            m_z = lgb.LGBMRegressor(**LGB_PARAMS, random_state=SEED).fit(
                X.iloc[tr],
                Z[tr, j],
                categorical_feature=CONTROL_CATEGORICAL,
            )
            z_resid[te, j] = Z[te, j] - m_z.predict(X.iloc[te])
    return CrossfitResiduals(
        y=y_resid,
        t=t_resid,
        z=z_resid,
        day=groups,
        vol_quartile=pdf["vol_quartile"].to_numpy(),
    )


def _first_stage_diagnostics(t_resid: np.ndarray, z_resid: np.ndarray, day: np.ndarray) -> dict:
    """OLS of t̃ on z̃ + constant; report joint F, partial R²."""
    Z_ = sm.add_constant(z_resid)
    fs = sm.OLS(t_resid, Z_).fit(cov_type="cluster", cov_kwds={"groups": day})
    z_names = [f"x{i + 1}" for i in range(z_resid.shape[1])]  # statsmodels names sans const
    f_test = fs.f_test(" = ".join(z_names) + " = 0")
    return {
        "first_stage_f": float(f_test.fvalue),
        "first_stage_partial_r2": float(fs.rsquared),
    }


def fit_iv(res: CrossfitResiduals, mask: np.ndarray | None = None) -> dict:
    """2SLS of ỹ on t̃ instrumented by z̃ on the masked sample.

    Drops near-zero-variance instrument columns automatically (e.g. when a
    regime mask leaves z_fomc constant at 0).
    """
    sel = np.ones_like(res.y, dtype=bool) if mask is None else mask
    y, t, z, day = res.y[sel], res.t[sel], res.z[sel], res.day[sel]
    z_keep = [j for j in range(z.shape[1]) if z[:, j].std() > 1e-12]
    if not z_keep:
        raise ValueError("no instrument has non-zero variance in the masked sample")
    z = z[:, z_keep]
    pdf = pd.DataFrame(
        {
            "y": y,
            "t": t,
            "g": day,
            **{f"z{j}": z[:, j] for j in range(z.shape[1])},
        }
    )
    pdf["const"] = 1.0
    iv = IV2SLS(
        dependent=pdf["y"],
        exog=pdf[["const"]],
        endog=pdf[["t"]],
        instruments=pdf[[f"z{j}" for j in range(z.shape[1])]],
    ).fit(cov_type="clustered", clusters=pdf["g"])
    lam_raw = float(iv.params["t"])
    se_raw = float(iv.std_errors["t"])
    diag = _first_stage_diagnostics(t, z, day)
    sargan = iv.sargan
    return {
        "n_obs": int(len(y)),
        "n_days": int(pd.Series(day).nunique()),
        "lambda_iv_raw": lam_raw,
        "se_iv_raw": se_raw,
        "t_stat": lam_raw / se_raw if se_raw > 0 else float("nan"),
        "lambda_bp_per_100mm": ols_baseline._bp_per_100mm(lam_raw),
        "se_bp_per_100mm": ols_baseline._bp_per_100mm(se_raw),
        "first_stage_f": diag["first_stage_f"],
        "first_stage_partial_r2": diag["first_stage_partial_r2"],
        "sargan_j": float(sargan.stat),
        "sargan_pvalue": float(sargan.pval),
        "sargan_df": int(sargan.df),
    }


def bootstrap_iv(
    res: CrossfitResiduals, mask: np.ndarray | None = None, n_reps: int = N_BOOT, seed: int = SEED
) -> tuple[float, float]:
    """Pairs bootstrap by day on the residuals (nuisance fits NOT refit per rep).

    Returns the (2.5%, 97.5%) percentile CI for λ_iv_raw.
    """
    sel = np.ones_like(res.y, dtype=bool) if mask is None else mask
    y, t, z, day = res.y[sel], res.t[sel], res.z[sel], res.day[sel]
    z_keep = [j for j in range(z.shape[1]) if z[:, j].std() > 1e-12]
    z = z[:, z_keep] if z_keep else z[:, :1]  # bootstrap also tolerates dropped instruments
    rng = np.random.default_rng(seed)
    unique_days, day_inverse = np.unique(day, return_inverse=True)
    # Build per-day index lists once.
    day_to_rows = [np.where(day_inverse == i)[0] for i in range(len(unique_days))]

    lambdas = np.empty(n_reps)
    n_days = len(unique_days)
    for rep in range(n_reps):
        sampled = rng.integers(0, n_days, size=n_days)
        idx = np.concatenate([day_to_rows[i] for i in sampled])
        ys, ts = y[idx], t[idx]
        zs = z[idx]
        # Quick & light 2SLS via numpy: λ = (Z'T̂)^(-1) Z'Y where T̂ = Z(Z'Z)^(-1)Z'T
        # But IV2SLS via numpy: project T onto Z, then OLS Y on projected T.
        # With one endogenous variable and >=1 instruments: λ = (T'P_Z T)^(-1) T' P_Z Y.
        ztz_inv = np.linalg.inv(zs.T @ zs + 1e-12 * np.eye(zs.shape[1]))
        zt = zs.T @ ts
        # First-stage projection: T̂ = Z (Z'Z)^-1 Z' T = Z (ztz_inv @ zt)
        pi = ztz_inv @ zt
        t_hat = zs @ pi
        lambdas[rep] = float((t_hat @ ys) / (t_hat @ ts))
    lo, hi = np.percentile(lambdas, [2.5, 97.5])
    return float(lo), float(hi)


def run_regime(res: CrossfitResiduals, regime: str) -> dict:
    if regime == "full":
        mask = np.ones_like(res.y, dtype=bool)
    elif regime == "high_vol_q4":
        mask = res.vol_quartile == "q4"
    elif regime == "low_vol_q1":
        mask = res.vol_quartile == "q1"
    else:
        raise ValueError(f"unknown regime {regime!r}")
    fit = fit_iv(res, mask=mask)
    lo, hi = bootstrap_iv(res, mask=mask)
    return {
        "regime": regime,
        **fit,
        "boot_ci_lo_raw": lo,
        "boot_ci_hi_raw": hi,
        "boot_ci_lo_bp_per_100mm": ols_baseline._bp_per_100mm(lo),
        "boot_ci_hi_bp_per_100mm": ols_baseline._bp_per_100mm(hi),
    }


def run() -> Path:
    log.info("loading features and preparing instruments")
    df = prepare()
    pdf = _build_design(df)
    log.info("crossfitting nuisance models on %d rows × %d days", len(pdf), pdf["day"].nunique())
    res = crossfit(pdf)
    rows = [run_regime(res, r) for r in ("full", "high_vol_q4", "low_vol_q1")]
    out = pl.DataFrame(rows)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    out.write_parquet(RESULTS_PATH)
    log.info("wrote %s", RESULTS_PATH)
    for r in rows:
        weak = " ⚠️ WEAK" if r["first_stage_f"] < F_WEAK_THRESHOLD else ""
        log.info(
            "  %-12s n=%6d days=%4d  λ_IV=%+8.3f bp/$100MM  CI=[%+.3f, %+.3f]  " "first-stage F=%6.1f%s  Sargan p=%.3f",
            r["regime"],
            r["n_obs"],
            r["n_days"],
            r["lambda_bp_per_100mm"],
            r["boot_ci_lo_bp_per_100mm"],
            r["boot_ci_hi_bp_per_100mm"],
            r["first_stage_f"],
            weak,
            r["sargan_pvalue"],
        )
    return RESULTS_PATH
