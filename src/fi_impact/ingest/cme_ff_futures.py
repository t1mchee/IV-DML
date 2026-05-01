"""CME ZQ 30-day Fed Funds futures daily settles — STUB.

No free public source has the full front-12-contracts daily settle history
needed for FOMC surprise computation:
  - CME publishes only ~30-90 days of settles on the public web.
  - Quandl/Nasdaq Data Link's free Fed Funds dataset was discontinued.
  - DataMine has full history but requires subscription.

For Phase 1 this module is a contract-only stub. Once a CSV is dropped into
data/raw/cme_ff_futures/zq_settles.csv with the documented schema, clean()
and validate() will work.

Documented raw schema:
  - settle_date (date)
  - contract (e.g. "ZQH26")
  - expiry_year (int), expiry_month (int)
  - settle_price (Float64; 100 - implied avg fed funds rate * 100)
"""

from __future__ import annotations

import logging
from pathlib import Path

import polars as pl

from ._common import RAW, assert_schema, write_manifest

log = logging.getLogger(__name__)

NAME = "cme_ff_futures"
RAW_DIR = RAW / NAME
SOURCE_URL = "https://www.cmegroup.com/markets/interest-rates/stirs/30-day-federal-fund.html"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "settle_date": pl.Date,
    "contract": pl.Utf8,
    "expiry_year": pl.Int32,
    "expiry_month": pl.Int32,
    "settle_price": pl.Float64,
    "implied_rate_pct": pl.Float64,  # = 100 - settle_price
}


def download(skip_network: bool = False) -> Path:
    raise NotImplementedError(
        "ZQ daily settles require CME DataMine, a vendor feed, or manual CSV "
        "import. Drop a CSV into data/raw/cme_ff_futures/zq_settles.csv and "
        "implement clean()."
    )


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    raw_path = raw_path or (RAW_DIR / "zq_settles.csv")
    if not raw_path.exists():
        raise FileNotFoundError(f"no raw ZQ settles file at {raw_path}")
    raise NotImplementedError("Cleaner not yet implemented — Phase 1 stubs the contract only.")


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty ZQ settles dataframe")
    sp = df["settle_price"]
    if sp.min() < 90 or sp.max() > 105:
        raise ValueError("ZQ settle out of plausible range (90-105)")
    # implied_rate should equal 100 - settle_price
    diff = (df["implied_rate_pct"] - (100.0 - df["settle_price"])).abs()
    if diff.max() > 1e-6:
        raise ValueError("implied_rate_pct inconsistent with 100 - settle_price")


def run(skip_network: bool = False) -> Path:
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description="CME ZQ 30-day Fed Funds futures daily settles — stub. Requires DataMine or vendor feed.",
        files=[],
        rows=0,
        notes="Not implemented end-to-end pending data source. download()/clean() raise NotImplementedError.",
    )
    raise NotImplementedError(f"{NAME}: stub only — drop ZQ settles CSV into {RAW_DIR} and implement clean().")
