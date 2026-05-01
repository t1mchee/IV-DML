"""Quarter-end calendar (last business day of each quarter).

Pure compute — no network. Calendar covers 2010-01-01 through 2030-12-31.
Business-day adjustment is weekday-only; SIFMA holiday adjustment is NOT applied
(a Good Friday on a quarter-end would still be flagged as the q-end). Sufficient
for indicator features, not for trade settlement.
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import polars as pl

from ._common import assert_schema, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "quarter_ends"
START_YEAR = 2010
END_YEAR = 2030

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "date": pl.Date,
    "quarter": pl.Int32,
    "year": pl.Int32,
    "is_year_end": pl.Boolean,
}


def _last_business_day_of_quarter(year: int, q: int) -> dt.date:
    last_month = q * 3
    d = dt.date(year, 12, 31) if last_month == 12 else dt.date(year, last_month + 1, 1) - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def clean() -> pl.DataFrame:
    rows = [
        {
            "date": _last_business_day_of_quarter(y, q),
            "quarter": q,
            "year": y,
            "is_year_end": q == 4,
        }
        for y in range(START_YEAR, END_YEAR + 1)
        for q in (1, 2, 3, 4)
    ]
    return pl.DataFrame(rows, schema=SCHEMA)


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty dataframe")
    dates = df["date"].to_list()
    if dates != sorted(dates):
        raise ValueError("dates not sorted")
    if any(d.weekday() >= 5 for d in dates):
        raise ValueError("non-business-day in calendar")
    counts = df.group_by("year").agg(pl.len().alias("n")).sort("year")
    if not all(n == 4 for n in counts["n"].to_list()):
        raise ValueError("expected exactly 4 quarter-ends per year")


def run(skip_network: bool = False) -> Path:
    df = clean()
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url="(computed locally)",
        description="Last business day (weekday-only) of each quarter, 2010-2030.",
        files=[out],
        rows=df.height,
        notes="Weekday adjustment only — does not handle Good Friday or other holidays falling on a quarter-end.",
    )
    return out
