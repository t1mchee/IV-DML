"""CME TY (ZN) 10-year Treasury futures tick data — STUB.

Requires CME DataMine subscription. Once raw files are available under
data/raw/cme_ty_ticks/<YYYY-MM>.csv.gz with the documented schema, the
clean/validate functions here will work end-to-end.

Documented raw schema (CME DataMine "Time and Sales" + "Best Bid Best Offer"):
  - timestamp_utc (microsecond precision)
  - contract (e.g. "ZNH26")
  - price (decimal-32nds, will be normalized to USD per $100)
  - size (contracts)
  - aggressor_side ("B"/"S"/null if unsignable)
  - bid_price, bid_size
  - ask_price, ask_size

Roll handling: clean() must build the continuous front-month series and emit
roll-date metadata as a sidecar parquet (data/interim/cme_ty_ticks_rolls.parquet).
Returns across roll dates are flagged via a `crosses_roll` boolean.
"""

from __future__ import annotations

import logging
from pathlib import Path

import polars as pl

from ._common import RAW, assert_schema, write_manifest

log = logging.getLogger(__name__)

NAME = "cme_ty_ticks"
RAW_DIR = RAW / NAME
SOURCE_URL = "https://www.cmegroup.com/market-data/datamine-historical-data.html"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "ts_utc": pl.Datetime("us"),
    "contract": pl.Utf8,
    "price": pl.Float64,
    "size": pl.Int64,
    "aggressor_side": pl.Utf8,
    "bid_price": pl.Float64,
    "bid_size": pl.Int64,
    "ask_price": pl.Float64,
    "ask_size": pl.Int64,
    "is_front_month": pl.Boolean,
    "crosses_roll": pl.Boolean,
}


def download(skip_network: bool = False) -> Path:
    raise NotImplementedError(
        "CME ZN tick data requires a CME DataMine subscription. "
        "Manually drop monthly CSV.gz files into data/raw/cme_ty_ticks/, then "
        "run clean()/validate() — both work without network access. "
        f"See {SOURCE_URL}."
    )


def clean(raw_dir: Path | None = None) -> pl.DataFrame:
    raw_dir = raw_dir or RAW_DIR
    files = sorted(raw_dir.glob("*.csv.gz")) if raw_dir.exists() else []
    if not files:
        raise FileNotFoundError(f"no raw tick files in {raw_dir}")
    raise NotImplementedError(
        "Cleaner not yet implemented — Phase 1 only stubs the contract. "
        "Will be filled in once a sample DataMine extract is dropped in."
    )


def validate(df: pl.DataFrame) -> None:
    """Validates a fixture or live-cleaned ticks DataFrame against SCHEMA."""
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty ticks dataframe")
    if df["price"].min() < 80 or df["price"].max() > 160:
        raise ValueError("ZN price out of plausible range (80-160 per $100 face)")
    if (df["bid_price"] >= df["ask_price"]).any():
        raise ValueError("bid >= ask in some rows")


def run(skip_network: bool = False) -> Path:
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description="CME ZN (10y T-Note) tick data — stub. Requires DataMine subscription.",
        files=[],
        rows=0,
        notes=(
            "Not implemented end-to-end pending CME DataMine credentials. "
            "Module exposes the documented schema and validate(); download() and "
            "clean() raise NotImplementedError."
        ),
    )
    raise NotImplementedError(
        f"{NAME}: stub only — drop CME DataMine extracts into {RAW_DIR} and " "implement clean() to proceed."
    )
