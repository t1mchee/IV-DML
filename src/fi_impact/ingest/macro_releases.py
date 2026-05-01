"""Scheduled macro release calendar — NFP, CPI, GDP-advance.

KNOWN GAP: there's no single canonical free API for historical release
TIMESTAMPS (the moment of release, needed to define a 5-30 minute event window).
BLS publishes future release dates via its "Schedule of Releases" but historical
exact timestamps require either a paid feed (Bloomberg ECO, Refinitiv) or
scraping individual press-release pages.

This module generates the SCHEDULED release dates from known patterns and
defaults the release time to the well-known 08:30 ET. release_time_verified is
False for every row — must be replaced with verified timestamps before being
used in event-study windows.

Patterns:
  - NFP (BLS Employment Situation): first Friday of the month, 08:30 ET.
    Some exceptions (e.g. holidays) can shift to second Friday.
  - CPI (BLS): mid-month, varies by month. We approximate as 10th-15th business
    day with day-of-month look-up by year/month from a static table is needed
    for accuracy; here we use a placeholder pattern and mark unverified.
  - GDP advance (BEA): one month after quarter-end, end of month at 08:30 ET.
"""

from __future__ import annotations

import calendar
import datetime as dt
import logging
from pathlib import Path

import polars as pl

from ._common import assert_schema, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "macro_releases"
START = dt.date(2010, 1, 1)
END = dt.date(2026, 12, 31)

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "release_date": pl.Date,
    "release_time_et": pl.Utf8,
    "release_time_verified": pl.Boolean,
    "indicator": pl.Utf8,
    "agency": pl.Utf8,
}


def _first_friday(year: int, month: int) -> dt.date:
    d = dt.date(year, month, 1)
    while d.weekday() != 4:  # Mon=0 ... Fri=4
        d += dt.timedelta(days=1)
    return d


def _last_business_day(year: int, month: int) -> dt.date:
    d = dt.date(year, month, calendar.monthrange(year, month)[1])
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def clean() -> pl.DataFrame:
    rows: list[dict] = []
    y = START.year
    while y <= END.year:
        for m in range(1, 13):
            rows.append(
                {
                    "release_date": _first_friday(y, m),
                    "release_time_et": "08:30",
                    "release_time_verified": False,
                    "indicator": "NFP",
                    "agency": "BLS",
                }
            )
            # CPI: placeholder — actual day varies. Use 13th of month as a
            # rough proxy and require external override before use.
            cpi_day = 13
            try:
                cpi_date = dt.date(y, m, cpi_day)
            except ValueError:
                continue
            rows.append(
                {
                    "release_date": cpi_date,
                    "release_time_et": "08:30",
                    "release_time_verified": False,
                    "indicator": "CPI",
                    "agency": "BLS",
                }
            )
        # GDP advance: roughly end-of-month following quarter-end (Apr/Jul/Oct/Jan)
        for m in (1, 4, 7, 10):
            rows.append(
                {
                    "release_date": _last_business_day(y, m),
                    "release_time_et": "08:30",
                    "release_time_verified": False,
                    "indicator": "GDP_advance",
                    "agency": "BEA",
                }
            )
        y += 1
    df = (
        pl.DataFrame(rows, schema=SCHEMA)
        .filter((pl.col("release_date") >= START) & (pl.col("release_date") <= END))
        .sort(["release_date", "indicator"])
    )
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty release calendar")
    counts = df.group_by("indicator").agg(pl.len().alias("n")).sort("indicator").to_dicts()
    expected_min = {"NFP": 12 * 15, "CPI": 12 * 15, "GDP_advance": 4 * 15}
    for c in counts:
        if c["n"] < expected_min[c["indicator"]]:
            raise ValueError(f"too few rows for {c['indicator']}: {c['n']}")


def run(skip_network: bool = False) -> Path:
    df = clean()
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url="(scheduled-pattern generator — no live source)",
        description="Scheduled NFP / CPI / GDP-advance release dates 2010-2026 with placeholder 08:30 ET timestamps.",
        files=[out],
        rows=df.height,
        notes=(
            "release_time_verified=False for all rows. Day-of-month for CPI is a "
            "13th-of-the-month approximation, NOT the verified release date. NFP first-Friday "
            "rule has exceptions. Replace with a verified source (Bloomberg ECO, ALFRED real-time "
            "release calendar, or per-release scraping of bls.gov / bea.gov press pages) before "
            "using to define event-study windows."
        ),
    )
    return out
