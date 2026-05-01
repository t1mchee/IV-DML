"""FOMC meeting calendar (2010-present), scraped from federalreserve.gov.

Two HTML formats: the current calendar page covers ~5 years back with structured
divs (`fomc-meeting__month` / `fomc-meeting__date`), and per-year historical
pages use `<h5>Month dd-dd Meeting - YYYY</h5>` headers. Pulls and normalizes
both into a single meetings table.

KNOWN GAP: statement release timestamps are NOT verified per-meeting. Defaulted
to 14:00 ET (the post-2013 standard); pre-2013 meetings released around 12:30 ET.
release_time_verified is False for every row. This needs a separate per-meeting
lookup of the press-release timestamp before being used to define the FOMC
surprise window.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path

import polars as pl

from ._common import RAW, assert_schema, http_client, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "fomc"
CURRENT_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
HIST_URL = "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
HIST_YEARS = range(2010, 2021)  # 2021+ is on the current calendar page
SOURCE_URL = f"{CURRENT_URL} (+ historical {min(HIST_YEARS)}-{max(HIST_YEARS)})"

_MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
MONTHS: dict[str, int] = {m: i for i, m in enumerate(_MONTH_NAMES, 1)}
# Allow common 3-letter abbreviations used in cross-month notation ("Jan/Feb").
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
SEP_MONTHS = {3, 6, 9, 12}  # quarterly Summary of Economic Projections meetings since 2007

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "meeting_date": pl.Date,
    "is_two_day": pl.Boolean,
    "has_projections": pl.Boolean,
    "release_time_et": pl.Utf8,
    "release_time_verified": pl.Boolean,
    "source_url": pl.Utf8,
}


def download(skip_network: bool = False) -> list[Path]:
    out_dir = RAW / NAME
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [out_dir / "current.html"] + [out_dir / f"hist_{y}.html" for y in HIST_YEARS]
    if skip_network:
        missing = [p for p in paths if not p.exists()]
        if missing:
            raise FileNotFoundError(f"skip_network set but missing: {missing}")
        return paths
    with http_client() as c:
        r = c.get(CURRENT_URL)
        r.raise_for_status()
        paths[0].write_text(r.text)
        for year, p in zip(HIST_YEARS, paths[1:], strict=True):
            r = c.get(HIST_URL.format(year=year))
            r.raise_for_status()
            p.write_text(r.text)
    log.info("%s: fetched %d pages", NAME, len(paths))
    return paths


def _split_month_date(label: str) -> tuple[str, str] | None:
    """Split a free-form FOMC meeting label into (month_token, date_token).

    Handles: "January 27-28", "Jan/Feb 31-1", "July 31-August 1",
    "January 27-28*", "March 17-18 (cancelled)". Skips notation votes.
    """
    if "notation" in label.lower():
        return None
    # Two-month form: "Month dd - Month dd"
    m = re.match(r"\s*([A-Za-z]+)\s+(\d+)\s*[-–]\s*([A-Za-z]+)\s+(\d+)", label)
    if m:
        return f"{m.group(1)}/{m.group(3)}", f"{m.group(2)}-{m.group(4)}"
    # Single-month or slash form: "Jan/Feb 31-1" or "January 27-28*"
    m = re.match(r"\s*([A-Za-z/]+)\s+(\d+(?:\s*[-–]\s*\d+)?\*?)", label)
    if m:
        return m.group(1), m.group(2).replace(" ", "").replace("–", "-")
    return None


def _parse_modern(html: str) -> list[tuple[int, str, str]]:
    """(year, month, date_text) entries from the structured calendar page."""
    out: list[tuple[int, str, str]] = []
    markers = list(re.finditer(r'<a id="\d+">\s*(\d{4})\s+FOMC\s+Meetings?\s*</a>', html))
    for i, m in enumerate(markers):
        year = int(m.group(1))
        section = html[m.end() : markers[i + 1].start() if i + 1 < len(markers) else len(html)]
        for row in re.finditer(
            r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>\s*</div>\s*"
            r'<div class="fomc-meeting__date[^"]*"[^>]*>([^<]+)</div>',
            section,
        ):
            month, date_text = row.group(1).strip(), row.group(2).strip()
            split = _split_month_date(f"{month} {date_text}")
            if split is None:
                continue
            out.append((year, split[0], split[1]))
    return out


def _parse_historical(html: str) -> list[tuple[int, str, str]]:
    """(year, month, date_text) entries from a per-year historical page."""
    out: list[tuple[int, str, str]] = []
    for m in re.finditer(r"<h5[^>]*>\s*(.+?)\s+Meeting\s*-\s*(\d{4})\s*</h5>", html):
        split = _split_month_date(m.group(1))
        if split is None:
            continue
        out.append((int(m.group(2)), split[0], split[1]))
    return out


def _resolve(year: int, month_name: str, date_text: str) -> tuple[dt.date, bool, bool]:
    """Return (release_date, is_two_day, has_projections).

    Release date = last calendar day of the meeting (statement issues on day 2
    for two-day meetings). month_name may be a single name ("January"), a 3-letter
    abbrev ("Jan"), or a slash-joined cross-month form ("Jan/Feb"). date_text is a
    range like "27-28" (single month, two days), "31-1" (cross-month), or "15"
    (single day). Asterisk in date_text marks projections meetings on the current
    calendar page.
    """
    has_proj_marker = "*" in date_text
    text = date_text.replace("*", "").strip()
    nums = re.split(r"[-/]", text)
    first_day, last_day = int(nums[0]), int(nums[-1])
    month_tokens = [t.strip() for t in month_name.split("/")]
    unknown = [t for t in month_tokens if t not in MONTHS]
    if unknown:
        raise ValueError(f"unknown month token(s) {unknown!r} in {month_name!r}")
    first_month = MONTHS[month_tokens[0]]
    last_month = MONTHS[month_tokens[-1]]
    is_two_day = first_day != last_day or first_month != last_month
    last_year = year + 1 if last_month < first_month else year
    return (
        dt.date(last_year, last_month, last_day),
        is_two_day,
        has_proj_marker or last_month in SEP_MONTHS,
    )


def clean(paths: list[Path] | None = None) -> pl.DataFrame:
    if paths is None:
        out_dir = RAW / NAME
        paths = [out_dir / "current.html"] + [out_dir / f"hist_{y}.html" for y in HIST_YEARS]
    rows: list[dict] = []
    for p in paths:
        html = p.read_text()
        if "fomc-meeting__date" in html:
            entries = _parse_modern(html)
            src = CURRENT_URL
        else:
            entries = _parse_historical(html)
            year_match = re.search(r"hist_(\d{4})\.html", p.name)
            src = HIST_URL.format(year=year_match.group(1)) if year_match else str(p)
        for year, month, date_text in entries:
            try:
                d, two_day, has_proj = _resolve(year, month, date_text)
            except (ValueError, KeyError) as e:
                log.warning("%s: skipping malformed entry %r %r %r — %s", NAME, year, month, date_text, e)
                continue
            rows.append(
                {
                    "meeting_date": d,
                    "is_two_day": two_day,
                    "has_projections": has_proj,
                    "release_time_et": "14:00",
                    "release_time_verified": False,
                    "source_url": src,
                }
            )
    df = pl.DataFrame(rows, schema=SCHEMA).unique(subset=["meeting_date"]).sort("meeting_date")
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("no FOMC meetings parsed")
    by_year = (
        df.with_columns(pl.col("meeting_date").dt.year().alias("y")).group_by("y").agg(pl.len().alias("n")).sort("y")
    )
    # 8 scheduled meetings per year is the modern norm. Allow 7-10 (covers
    # unscheduled inter-meeting actions like 2020 emergency meetings).
    bad = by_year.filter((pl.col("n") < 7) | (pl.col("n") > 10))
    if bad.height > 0:
        raise ValueError(f"unexpected meeting counts per year: {bad.to_dicts()}")


def run(skip_network: bool = False) -> Path:
    paths = download(skip_network=skip_network)
    df = clean(paths)
    validate(df)
    if df["meeting_date"].min() > dt.date(2010, 12, 31):
        raise ValueError("full-history check failed: missing 2010 meetings")
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description="FOMC meeting calendar 2010-present, parsed from federalreserve.gov.",
        files=[*paths, out],
        rows=df.height,
        notes=(
            "release_time_et defaulted to 14:00 ET; release_time_verified=False for all rows. "
            "Pre-2013 meetings released ~12:30 ET. Verify per-meeting before using to define the "
            "surprise window."
        ),
    )
    return out
