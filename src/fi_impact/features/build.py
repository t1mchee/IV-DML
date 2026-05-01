"""Phase 2 orchestrator: build the analysis-ready 5-min features dataset.

Pipeline:
  1. Load 1-min ZN bars (from Phase 1 ingest).
  2. Aggregate to 5-min OHLCV + signed_volume + n_trades.
  3. Add returns (r_5m, r_30m_fwd, crosses_gap).
  4. Add controls (realized_vol_1h, vol_proxy_5d, dow, tod_session, vix_close).
  5. Add event distances + window flags.
  6. Add instrument values (mps_orth_bp, auction_surprise_bn).
  7. Validate, write data/processed/features_5min.parquet.
"""

from __future__ import annotations

import logging
from pathlib import Path

import polars as pl

from ..ingest._common import PROCESSED, assert_schema
from . import bars, controls, events, instruments, returns

log = logging.getLogger(__name__)

OUT_PATH = PROCESSED / "features_5min.parquet"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    # spine
    "ts_end": pl.Datetime("us", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Int64,
    "signed_volume": pl.Int64,
    "n_trades": pl.UInt32,
    # returns
    "r_5m": pl.Float64,
    "r_30m_fwd": pl.Float64,
    "crosses_gap": pl.Boolean,
    # controls
    "realized_vol_1h": pl.Float64,
    "vol_proxy_5d": pl.Float64,
    "dow": pl.Int8,
    "tod_session": pl.Utf8,
    "vix_close": pl.Float64,
    # event distances
    "days_to_next_fomc": pl.Int32,
    "days_to_next_auction": pl.Int32,
    "days_to_next_quarter_end": pl.Int32,
    # event windows
    "in_fomc_window": pl.Boolean,
    "in_auction_window": pl.Boolean,
    "in_qe_window": pl.Boolean,
    # instrument values (sparse, non-null only in their respective windows)
    "mps_orth_bp": pl.Float64,
    "auction_surprise_bn": pl.Float64,
}


def build() -> pl.DataFrame:
    log.info("loading 1-min bars")
    b1m = bars.load_bars_1m()
    log.info("aggregating to 5-min spine (%d 1-min bars)", b1m.height)
    df = bars.aggregate_to_5m(b1m)
    bars.validate(df)
    log.info("returns")
    df = returns.add_returns(df)
    log.info("controls")
    df = controls.add_realized_vol(df)
    df = controls.add_time_features(df)
    df = controls.add_vix(df)
    log.info("event distances + windows")
    df = events.add_days_to_events(df)
    df = events.add_event_windows(df)
    log.info("instruments")
    df = instruments.add_fomc_instrument(df)
    df = instruments.add_auction_instrument(df)
    df = df.select(list(SCHEMA.keys()))
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty features dataframe")
    # Sanity: some FOMC and auction windows should have non-null instrument values
    n_mps = df["mps_orth_bp"].drop_nulls().len()
    n_auc = df["auction_surprise_bn"].drop_nulls().len()
    if n_mps == 0:
        raise ValueError("no FOMC instrument values populated — check window/date alignment")
    if n_auc == 0:
        raise ValueError("no auction instrument values populated — check window/date alignment")


def run() -> Path:
    df = build()
    validate(df)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(OUT_PATH)
    log.info("wrote %d rows × %d cols to %s", df.height, df.width, OUT_PATH)
    return OUT_PATH
