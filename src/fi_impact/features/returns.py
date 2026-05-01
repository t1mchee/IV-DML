"""Log returns at the 5-minute grid.

  r_5m       = ln(close_t / close_{t-5m})              # contemporaneous return
  r_30m_fwd  = ln(close_{t+30m} / close_t)             # forward 30-min, for impact-decay analysis

Both are simple shifts on the 5-min spine. Returns crossing a calendar gap
(weekend, daily maintenance break) get flagged via `crosses_gap` so Phase 4
can drop them from headline regressions.
"""

from __future__ import annotations

import logging

import polars as pl

log = logging.getLogger(__name__)

# Treat any inter-bar gap >7 minutes as a session break (5-min cadence + slop).
GAP_THRESHOLD_MIN = 7


def add_returns(bars_5m: pl.DataFrame) -> pl.DataFrame:
    """Append r_5m, r_30m_fwd, and a crosses_gap flag."""
    df = bars_5m.sort("ts_end").with_columns(
        (pl.col("close") / pl.col("close").shift(1)).log().alias("r_5m"),
        (pl.col("close").shift(-6) / pl.col("close")).log().alias("r_30m_fwd"),
        ((pl.col("ts_end") - pl.col("ts_end").shift(1)).dt.total_minutes() > GAP_THRESHOLD_MIN)
        .fill_null(True)
        .alias("crosses_gap"),
    )
    return df
