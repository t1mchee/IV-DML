"""Instrument values broadcast onto the 5-minute grid.

  mps_orth_bp           Bauer-Swanson orthogonalized FOMC surprise (basis points).
                        Non-null for bars where in_fomc_window is True AND the
                        meeting is scheduled (is_unscheduled=False).
  auction_surprise_bn   Signed deviation of announced offering size from the
                        4-week trailing average of announced sizes, in $B.
                        Treasury changes auction sizes in chunks, so this is a
                        defensible expected-value proxy. Non-null for bars where
                        in_auction_window is True.

Both instruments are sparse — they're 0/null for the vast majority of bars and
take their meaningful value only in their respective event windows.
"""

from __future__ import annotations

import logging

import polars as pl

from ..ingest._common import INTERIM

log = logging.getLogger(__name__)

MPS_PATH = INTERIM / "bauer_swanson_mps.parquet"
TD_PATH = INTERIM / "treasurydirect.parquet"

AUCTION_TRAILING_WEEKS = 4


def add_fomc_instrument(df: pl.DataFrame) -> pl.DataFrame:
    mps = (
        pl.read_parquet(MPS_PATH)
        .filter(~pl.col("is_unscheduled"))
        .select(
            pl.col("meeting_date").alias("_meeting_date"),
            pl.col("mps_orth_bp"),
        )
    )
    et_date = pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.date()
    out = (
        df.with_columns(et_date.alias("_et_date"))
        .join(mps, left_on="_et_date", right_on="_meeting_date", how="left")
        .with_columns(
            pl.when(pl.col("in_fomc_window")).then(pl.col("mps_orth_bp")).otherwise(None).alias("mps_orth_bp")
        )
        .drop("_et_date")
    )
    return out


def add_auction_instrument(df: pl.DataFrame) -> pl.DataFrame:
    """Compute auction surprise = announced_size - 4-week trailing avg, broadcast to in_auction_window."""
    td = (
        pl.read_parquet(TD_PATH)
        .filter(pl.col("auction_date").is_not_null() & pl.col("offering_amt_usd").is_not_null())
        .sort("auction_date")
    )
    # 4-week trailing avg of offering size, per auction_date sequence.
    # Treasury auctions ~3/month, so 4-week ≈ 3 prior auctions. Use rolling mean
    # over the prior 3 auctions (excluding the current).
    td = (
        td.with_columns(
            pl.col("offering_amt_usd").shift(1).rolling_mean(3, min_samples=1).alias("_trailing_avg"),
        )
        .with_columns(
            ((pl.col("offering_amt_usd") - pl.col("_trailing_avg")) / 1e9).alias("auction_surprise_bn"),
        )
        .select(
            pl.col("auction_date").alias("_auction_date"),
            pl.col("auction_surprise_bn"),
        )
    )
    et_date = pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.date()
    out = (
        df.with_columns(et_date.alias("_et_date"))
        .join(td, left_on="_et_date", right_on="_auction_date", how="left")
        .with_columns(
            pl.when(pl.col("in_auction_window"))
            .then(pl.col("auction_surprise_bn"))
            .otherwise(None)
            .alias("auction_surprise_bn")
        )
        .drop("_et_date")
    )
    return out
