"""Controls at the 5-minute grid.

  realized_vol_1h     std of r_5m over prior 12 bars (~1 hour of 5-min returns)
  vol_proxy_5d        std of r_5m over prior 5 trading days (~390 obs/session × 5)
                       — used as MOVE substitute since MOVE isn't free
  dow                 weekday 0-4 (Mon-Fri)
  tod_session         categorical: asian / european / us_morning / us_main / us_close
                       based on the bar's wall-clock hour in America/New_York
  vix_close           daily VIX forward-filled onto the 5-min grid

Time-of-day boundaries are ET-based, matched to US Treasury cash market
conventions:
  asian       18:00-04:00 ET   (overnight, low liquidity)
  european    04:00-08:00 ET   (London active, US closed)
  us_morning  08:00-12:00 ET   (cash market open, FOMC/macro releases)
  us_main     12:00-15:00 ET   (most active, auction results)
  us_close    15:00-18:00 ET   (last hour + 17:00 daily reset)
"""

from __future__ import annotations

import logging

import polars as pl

from ..ingest._common import INTERIM

log = logging.getLogger(__name__)

VIX_PATH = INTERIM / "fred.parquet"

VOL_1H_LOOKBACK = 12  # 12 × 5min = 60 min
VOL_5D_LOOKBACK = 5 * 23 * 12  # ~5 days × 23 hr × 12 bars/hr — capped at available data


def _tod_session_expr() -> pl.Expr:
    """Return a polars expression that classifies ts_end into ET-based sessions."""
    et_hour = pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.hour()
    return (
        pl.when((et_hour >= 18) | (et_hour < 4))
        .then(pl.lit("asian"))
        .when((et_hour >= 4) & (et_hour < 8))
        .then(pl.lit("european"))
        .when((et_hour >= 8) & (et_hour < 12))
        .then(pl.lit("us_morning"))
        .when((et_hour >= 12) & (et_hour < 15))
        .then(pl.lit("us_main"))
        .otherwise(pl.lit("us_close"))
    )


def add_realized_vol(df: pl.DataFrame) -> pl.DataFrame:
    return df.with_columns(
        pl.col("r_5m").rolling_std(VOL_1H_LOOKBACK, min_samples=4).alias("realized_vol_1h"),
        pl.col("r_5m").rolling_std(VOL_5D_LOOKBACK, min_samples=200).alias("vol_proxy_5d"),
    )


def add_time_features(df: pl.DataFrame) -> pl.DataFrame:
    et_dt = pl.col("ts_end").dt.convert_time_zone("America/New_York")
    return df.with_columns(
        et_dt.dt.weekday().cast(pl.Int8).alias("dow"),
        _tod_session_expr().alias("tod_session"),
    )


def add_vix(df: pl.DataFrame, vix_path=None) -> pl.DataFrame:
    """Forward-fill daily VIX onto the 5-min grid by ET trading date."""
    p = vix_path or VIX_PATH
    vix = (
        pl.read_parquet(p)
        .select(
            pl.col("date"),
            pl.col("vix_close"),
        )
        .sort("date")
    )
    et_date = pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.date()
    return (
        df.with_columns(et_date.alias("_et_date"))
        .join(vix, left_on="_et_date", right_on="date", how="left")
        .with_columns(pl.col("vix_close").forward_fill().alias("vix_close"))
        .drop("_et_date")
    )
