"""FRED daily series — currently VIX only.

MOVE is NOT freely available on FRED (it's a proprietary ICE BofA index). For
fixed-income vol regimes we'll need either: (a) a licensed MOVE feed, or
(b) a DIY rates-vol proxy from realized vol of TY futures or option-implied vol
on TY options. This module fetches VIX as a sanity-check vol regressor and a
reasonable second-best regime indicator until MOVE is sourced.

Endpoint: fredgraph.csv (no API key required for public CSV downloads).
"""

from __future__ import annotations

import logging
from io import StringIO
from pathlib import Path

import polars as pl

from ._common import RAW, assert_schema, http_client, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "fred"
SERIES = ("VIXCLS",)  # Add MOVE-equivalent here when sourced.
BASE = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SOURCE_URL = f"{BASE}?id={','.join(SERIES)}"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "date": pl.Date,
    "vix_close": pl.Float64,
}


def download(skip_network: bool = False) -> Path:
    out = RAW / NAME / "fredgraph.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    if skip_network:
        if not out.exists():
            raise FileNotFoundError(f"skip_network set but {out} missing")
        return out
    with http_client() as c:
        r = c.get(BASE, params={"id": ",".join(SERIES)})
        r.raise_for_status()
        out.write_text(r.text)
    log.info("%s: fetched %d bytes", NAME, len(r.text))
    return out


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    raw_path = raw_path or (RAW / NAME / "fredgraph.csv")
    csv = raw_path.read_text()
    # FRED uses "." as the missing-value sentinel.
    df = pl.read_csv(StringIO(csv), null_values=["."], try_parse_dates=True)
    df = df.rename({"observation_date": "date", "VIXCLS": "vix_close"})
    df = df.filter(pl.col("date") >= pl.date(2010, 1, 1))
    return df.select(["date", "vix_close"]).sort("date")


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty dataframe")
    vx = df["vix_close"].drop_nulls()
    if vx.len() == 0:
        raise ValueError("VIX column is all null")
    if vx.min() < 5 or vx.max() > 200:
        raise ValueError(f"VIX out of plausible range: [{vx.min()}, {vx.max()}]")
    dates = df["date"].to_list()
    if dates != sorted(dates):
        raise ValueError("dates not sorted")


def run(skip_network: bool = False) -> Path:
    raw = download(skip_network=skip_network)
    df = clean(raw)
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description="FRED daily series — VIX close since 2010.",
        files=[raw, out],
        rows=df.height,
        notes="MOVE not on FRED; needs licensed feed or DIY rates-vol proxy. Surfaced as Phase 2 open question.",
    )
    return out
