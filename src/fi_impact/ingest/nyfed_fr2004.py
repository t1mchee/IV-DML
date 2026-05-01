"""NY Fed Primary Dealer Statistics — net dealer position in US Treasuries (ex-TIPS).

Series: PDPOSGST-TOT (Total - U.S. Treasury Securities, dealer position long minus
short, in $millions). Weekly frequency, Wednesday as-of date.

KNOWN GAP: this series begins 2013-04-03 in the current API. The 2010-2013 portion
of FR 2004 used a different reporting form/schema that's not exposed here.
"""

from __future__ import annotations

import logging
from io import StringIO
from pathlib import Path

import polars as pl

from ._common import RAW, assert_schema, http_client, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "nyfed_fr2004"
SERIES = "PDPOSGST-TOT"
SOURCE_URL = f"https://markets.newyorkfed.org/api/pd/get/{SERIES}.csv"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "as_of_date": pl.Date,
    "series_id": pl.Utf8,
    "net_position_usd_mm": pl.Int64,
}


def download(skip_network: bool = False) -> Path:
    out = RAW / NAME / f"{SERIES}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    if skip_network:
        if not out.exists():
            raise FileNotFoundError(f"skip_network set but {out} missing")
        return out
    with http_client() as c:
        r = c.get(SOURCE_URL)
        r.raise_for_status()
        out.write_text(r.text)
    log.info("%s: fetched %d bytes", NAME, len(r.text))
    return out


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    raw_path = raw_path or (RAW / NAME / f"{SERIES}.csv")
    df = pl.read_csv(StringIO(raw_path.read_text()), try_parse_dates=True)
    df = (
        df.rename(
            {
                "As Of Date": "as_of_date",
                "Time Series": "series_id",
                "Value (millions)": "net_position_usd_mm",
            }
        )
        .select(["as_of_date", "series_id", "net_position_usd_mm"])
        .sort("as_of_date")
    )
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty FR 2004 dataframe")
    if (df["series_id"] != SERIES).any():
        raise ValueError(f"unexpected series_id values: {df['series_id'].unique().to_list()}")
    dates = df["as_of_date"].to_list()
    if dates != sorted(dates):
        raise ValueError("dates not sorted")
    # Weekly cadence — gaps shouldn't exceed ~14 days outside of holidays.
    diffs = [(b - a).days for a, b in zip(dates[:-1], dates[1:], strict=True)]
    big = [d for d in diffs if d > 21]
    if big:
        raise ValueError(f"unexpected weekly-cadence gaps: max {max(big)} days")


def run(skip_network: bool = False) -> Path:
    raw = download(skip_network=skip_network)
    df = clean(raw)
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description="NY Fed primary dealer NET position in US Treasuries (ex-TIPS), weekly, $millions.",
        files=[raw, out],
        rows=df.height,
        notes="Series begins 2013-04-03 — pre-2013 dealer positions need a separate source (different FR 2004 form).",
    )
    return out
