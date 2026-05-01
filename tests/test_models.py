"""Tests for Phase 3 OLS baseline."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from fi_impact.models import iv_dml, ols_baseline


def _synthetic_features(n_days: int = 30, bars_per_day: int = 60, seed: int = 0) -> pl.DataFrame:
    """Generate a synthetic feature dataset where r = 1e-6 · sign(q)·|q|^0.5 + noise."""
    rng = np.random.default_rng(seed)
    rows = []
    base_ts = dt.datetime(2024, 3, 1, 13, 0, tzinfo=dt.UTC)
    LAMBDA_TRUE = 5e-6  # ≈ 1.6 bp per $100MM
    for d in range(n_days):
        for b in range(bars_per_day):
            ts = base_ts + dt.timedelta(days=d, minutes=5 * b)
            q = int(rng.integers(-500, 500))
            q_root = (np.sign(q) * np.sqrt(abs(q))) if q != 0 else 0.0
            noise = rng.normal(0, 1e-5)
            r = LAMBDA_TRUE * q_root + noise
            rows.append(
                {
                    "ts_end": ts,
                    "signed_volume": q,
                    "r_5m": r,
                    "realized_vol_1h": 1e-4 + rng.normal(0, 1e-5),
                    "vol_proxy_5d": 1e-4 + 2e-5 * d / n_days,
                    "vix_close": 15.0 + 5 * d / n_days,
                    "days_to_next_fomc": 30 - d,
                    "days_to_next_auction": 5,
                    "dow": (b + d) % 5,
                    "tod_session": "us_main",
                    "crosses_gap": False,
                }
            )
    return pl.DataFrame(
        rows,
        schema={
            "ts_end": pl.Datetime("us", "UTC"),
            "signed_volume": pl.Int64,
            "r_5m": pl.Float64,
            "realized_vol_1h": pl.Float64,
            "vol_proxy_5d": pl.Float64,
            "vix_close": pl.Float64,
            "days_to_next_fomc": pl.Int32,
            "days_to_next_auction": pl.Int32,
            "dow": pl.Int8,
            "tod_session": pl.Utf8,
            "crosses_gap": pl.Boolean,
        },
    )


def test_prepare_adds_treatment_and_quartile() -> None:
    df = _synthetic_features(n_days=20, bars_per_day=40)
    out = ols_baseline.prepare(df)
    assert "q_signed_root" in out.columns
    assert "vol_quartile" in out.columns
    assert set(out["vol_quartile"].drop_nulls().unique().to_list()) <= {"q1", "q2", "q3", "q4"}


def test_fit_recovers_known_lambda_within_tolerance() -> None:
    df = ols_baseline.prepare(_synthetic_features(n_days=40, bars_per_day=60, seed=42))
    res = ols_baseline.fit_regime(df, "synthetic")
    # True λ = 5e-6 ≈ 1.58 bp/$100MM. With 2400 obs and clean noise, fit should be close.
    assert abs(res["lambda_bp_per_100mm"] - 1.58) < 0.5
    assert res["t_stat"] > 5.0  # should be highly significant


def test_bp_conversion_matches_hand_calc() -> None:
    # 1 bp per $100MM ⇒ λ_raw = 1e-4 / sqrt(1000) ≈ 3.162e-6
    target_bp = 1.0
    lam_raw = target_bp / (np.sqrt(ols_baseline.CONTRACTS_PER_HEADLINE) * 1e4)
    assert abs(ols_baseline._bp_per_100mm(lam_raw) - target_bp) < 1e-9


# ---------- IV-DML ----------


def _synthetic_iv_data(
    n_days: int = 50, bars_per_day: int = 50, seed: int = 7, lambda_true: float = 5e-6, conf_strength: float = 0.5
):
    """Generate a synthetic dataset with a confounder so that OLS is biased
    relative to IV. Instruments shift treatment but not (directly) outcome.
    """
    rng = np.random.default_rng(seed)
    rows = []
    base_ts = dt.datetime(2024, 3, 1, 13, 0, tzinfo=dt.UTC)
    for d in range(n_days):
        # One instrument fires per day on average (sparse), magnitude ~U(-5, 5)
        z_strength = rng.uniform(-5, 5) if rng.random() < 0.3 else 0.0
        for b in range(bars_per_day):
            ts = base_ts + dt.timedelta(days=d, minutes=5 * b)
            # Confounder u → both q and r (creates OLS bias)
            u = rng.normal(0, 1)
            # Instrument fires only in a few bars per day (window indicator)
            in_window = b == bars_per_day // 2
            z = z_strength if in_window else 0.0
            # Treatment q is driven by instrument + confounder + noise
            q = int(200 * z + 100 * u + rng.normal(0, 50))
            q_root = (np.sign(q) * np.sqrt(abs(q))) if q != 0 else 0.0
            # Outcome r driven by treatment (TRUE λ) + confounder + noise
            r = lambda_true * q_root + conf_strength * 1e-5 * u + rng.normal(0, 1e-5)
            rows.append(
                {
                    "ts_end": ts,
                    "signed_volume": q,
                    "r_5m": r,
                    "realized_vol_1h": 1e-4,
                    "vol_proxy_5d": 1e-4,
                    "vix_close": 15.0,
                    "days_to_next_fomc": 5,
                    "days_to_next_auction": 3,
                    "dow": d % 5,
                    "tod_session": "us_main",
                    "crosses_gap": False,
                    "auction_surprise_bn": z,  # auction surprise IS the instrument
                    "mps_orth_bp": 0.0,
                    "in_qe_window": False,
                }
            )
    df = pl.DataFrame(
        rows,
        schema={
            "ts_end": pl.Datetime("us", "UTC"),
            "signed_volume": pl.Int64,
            "r_5m": pl.Float64,
            "realized_vol_1h": pl.Float64,
            "vol_proxy_5d": pl.Float64,
            "vix_close": pl.Float64,
            "days_to_next_fomc": pl.Int32,
            "days_to_next_auction": pl.Int32,
            "dow": pl.Int8,
            "tod_session": pl.Utf8,
            "crosses_gap": pl.Boolean,
            "auction_surprise_bn": pl.Float64,
            "mps_orth_bp": pl.Float64,
            "in_qe_window": pl.Boolean,
        },
    )
    return df


def test_iv_prepare_constructs_instruments() -> None:
    df = ols_baseline.prepare(_synthetic_iv_data(n_days=20, bars_per_day=20))
    out = iv_dml.prepare(df)
    assert {"z_auction", "z_fomc", "z_qe"} <= set(out.columns)


def test_iv_recovers_lambda_with_valid_instrument() -> None:
    """OLS would be biased upward by the confounder; IV (with a clean instrument)
    should recover a value closer to the true λ."""
    df = iv_dml.prepare(_synthetic_iv_data(n_days=80, bars_per_day=40, seed=11, lambda_true=5e-6, conf_strength=2.0))
    pdf = iv_dml._build_design(df)
    res = iv_dml.crossfit(pdf)
    fit = iv_dml.fit_iv(res)
    # First-stage F should be strong on this construction
    assert fit["first_stage_f"] > 10
    # IV should be in a reasonable neighbourhood of true λ (within 1 bp)
    true_bp = ols_baseline._bp_per_100mm(5e-6)
    assert abs(fit["lambda_bp_per_100mm"] - true_bp) < 1.5
