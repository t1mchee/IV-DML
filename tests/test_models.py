"""Tests for Phase 3 OLS baseline."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from fi_impact.models import ols_baseline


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
