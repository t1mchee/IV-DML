"""5-minute bar spine — the analysis grid.

Aggregates the 1-minute ZN bars from `data/interim/databento_zn.parquet` into
5-minute OHLCV bars with summed volume, signed_volume, and trade count. The
5-minute timestamp is the END of the window (ts_end), so a bar covering
[13:00, 13:05) UTC has ts_end = 13:05 UTC. Returns and controls in later
modules attach to this same `ts_end` index.
"""

from __future__ import annotations

import logging
from pathlib import Path

import polars as pl

from ..ingest._common import INTERIM, assert_schema

log = logging.getLogger(__name__)

NAME = "bars_5m"
SOURCE_1M = INTERIM / "databento_zn.parquet"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "ts_end": pl.Datetime("us", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Int64,
    "signed_volume": pl.Int64,
    "n_trades": pl.UInt32,
}


def load_bars_1m(path: Path | None = None) -> pl.DataFrame:
    p = path or SOURCE_1M
    if not p.exists():
        raise FileNotFoundError(f"missing {p} — run `make data` (and the cost-gated databento_zn step)")
    return pl.read_parquet(p)


def aggregate_to_5m(bars_1m: pl.DataFrame) -> pl.DataFrame:
    """Roll up 1-min bars to 5-min, label by window-end timestamp."""
    df = bars_1m.sort("minute")
    bars = (
        df.group_by_dynamic("minute", every="5m", closed="left", label="left")
        .agg(
            pl.col("open").first().alias("open"),
            pl.col("high").max().alias("high"),
            pl.col("low").min().alias("low"),
            pl.col("close").last().alias("close"),
            pl.col("volume").sum().alias("volume"),
            pl.col("signed_volume").sum().alias("signed_volume"),
            pl.col("n_trades").sum().cast(pl.UInt32).alias("n_trades"),
        )
        .with_columns((pl.col("minute") + pl.duration(minutes=5)).alias("ts_end"))
        .drop("minute")
        .select(list(SCHEMA.keys()))
        .sort("ts_end")
    )
    return bars


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty 5-min bars")
    if (df["high"] < df["low"]).any():
        raise ValueError("high < low in some bars")
    if (df["volume"] < 0).any() or (df["n_trades"] == 0).any():
        raise ValueError("invalid volume/n_trades")
