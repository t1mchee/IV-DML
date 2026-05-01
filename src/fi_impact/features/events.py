"""Event distance + window flags for FOMC, Treasury auctions, quarter-ends.

Distance columns: days_to_next_{fomc, auction, quarter_end} (Int32, ≥0).
Window flags (boolean) mark bars inside the IV-relevant period:

  in_fomc_window     ts_end within ±30 min of meeting release (default 14:00 ET,
                     release_time_verified=False per Phase 1 — see PHASE1_NOTES).
                     Scheduled meetings only (is_unscheduled excluded by the join
                     in instruments.add_fomc_instrument).
  in_auction_window  ts_end within [13:00, 13:30) ET on a 10y note auction day.
                     Treasury auctions close at 13:00 ET; results print
                     ~13:00:30; impact dynamics resolve in the next ~30 min.
  in_qe_window       ts_end within last hour of trading (15:00–16:00 ET) on
                     the last business day of a quarter.
"""

from __future__ import annotations

import datetime as dt
import logging

import polars as pl

from ..ingest._common import INTERIM

log = logging.getLogger(__name__)

FOMC_PATH = INTERIM / "fomc.parquet"
TD_PATH = INTERIM / "treasurydirect.parquet"
QE_PATH = INTERIM / "quarter_ends.parquet"

# FOMC window: ±30 min around release time. Default release time defaulted to
# 14:00 ET in the fomc ingest module.
FOMC_RELEASE_HOUR_ET = 14
FOMC_WINDOW_MIN = 30

# Auction: 13:00 ET close, watch for [13:00, 13:30) ET.
AUCTION_HOUR_ET = 13
AUCTION_WINDOW_MIN = 30

# Quarter-end: last hour of trading [15:00, 16:00) ET.
QE_START_HOUR_ET = 15
QE_END_HOUR_ET = 16


def _add_days_to_next(df: pl.DataFrame, event_dates: list[dt.date], col: str) -> pl.DataFrame:
    """Days from each row's ET trading date to the next date in event_dates (>=0)."""
    if not event_dates:
        return df.with_columns(pl.lit(None, dtype=pl.Int32).alias(col))
    et_date = pl.col("ts_end").dt.convert_time_zone("America/New_York").dt.date()
    sorted_events = sorted(set(event_dates))
    events_df = pl.DataFrame({col + "_event": sorted_events}).with_columns(pl.col(col + "_event").cast(pl.Date))
    out = (
        df.with_columns(et_date.alias("_et_date"))
        .sort("_et_date")
        .join_asof(events_df, left_on="_et_date", right_on=col + "_event", strategy="forward")
        .with_columns((pl.col(col + "_event") - pl.col("_et_date")).dt.total_days().cast(pl.Int32).alias(col))
        .drop(["_et_date", col + "_event"])
        .sort("ts_end")
    )
    return out


def add_days_to_events(df: pl.DataFrame) -> pl.DataFrame:
    fomc_dates = pl.read_parquet(FOMC_PATH)["meeting_date"].to_list()
    td = pl.read_parquet(TD_PATH).filter(pl.col("auction_date").is_not_null())
    auction_dates = td["auction_date"].to_list()
    qe_dates = pl.read_parquet(QE_PATH)["date"].to_list()
    df = _add_days_to_next(df, fomc_dates, "days_to_next_fomc")
    df = _add_days_to_next(df, auction_dates, "days_to_next_auction")
    df = _add_days_to_next(df, qe_dates, "days_to_next_quarter_end")
    return df


def add_event_windows(df: pl.DataFrame) -> pl.DataFrame:
    et_ts = pl.col("ts_end").dt.convert_time_zone("America/New_York")
    et_date = et_ts.dt.date()
    # Cast hour/minute to Int32 — they default to Int8 which overflows on `* 60`.
    et_hour = et_ts.dt.hour().cast(pl.Int32)
    et_minute = et_ts.dt.minute().cast(pl.Int32)
    minute_of_day = et_hour * 60 + et_minute

    fomc_minute = FOMC_RELEASE_HOUR_ET * 60
    auction_minute = AUCTION_HOUR_ET * 60
    qe_start_min = QE_START_HOUR_ET * 60
    qe_end_min = QE_END_HOUR_ET * 60

    fomc_set = set(pl.read_parquet(FOMC_PATH)["meeting_date"].to_list())
    auction_set = set(pl.read_parquet(TD_PATH)["auction_date"].drop_nulls().to_list())
    qe_set = set(pl.read_parquet(QE_PATH)["date"].to_list())

    return df.with_columns(
        (et_date.is_in(list(fomc_set)) & ((minute_of_day - fomc_minute).abs() < FOMC_WINDOW_MIN))
        .fill_null(False)
        .alias("in_fomc_window"),
        (
            et_date.is_in(list(auction_set))
            & (minute_of_day >= auction_minute)
            & (minute_of_day < auction_minute + AUCTION_WINDOW_MIN)
        )
        .fill_null(False)
        .alias("in_auction_window"),
        (et_date.is_in(list(qe_set)) & (minute_of_day >= qe_start_min) & (minute_of_day < qe_end_min))
        .fill_null(False)
        .alias("in_qe_window"),
    )
