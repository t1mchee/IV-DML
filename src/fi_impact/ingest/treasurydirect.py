"""10-year US Treasury note auction calendar and results.

Source: api.fiscaldata.treasury.gov auctions_query (snake_case fields, full
history). Filtered to original_security_term == "10-Year", security_type == "Note",
auction_date >= 2010-01-01. Includes original issues and reopenings.

Note: PROJECT.md cited the legacy treasurydirect.gov/TA_WS endpoint, but that
endpoint caps at 250 records (~5y). fiscaldata returns the full series.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any

import polars as pl

from ._common import RAW, assert_schema, http_client, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "treasurydirect"
BASE = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query"
SOURCE_URL = f"{BASE}?filter=original_security_term:eq:10-Year,security_type:eq:Note," "auction_date:gte:2010-01-01"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "cusip": pl.Utf8,
    "auction_date": pl.Date,
    "announcement_date": pl.Date,
    "issue_date": pl.Date,
    "maturity_date": pl.Date,
    "security_term": pl.Utf8,
    "is_reopening": pl.Boolean,
    "offering_amt_usd": pl.Float64,
    "total_accepted_usd": pl.Float64,
    "bid_to_cover_ratio": pl.Float64,
    "high_yield_pct": pl.Float64,
    "indirect_pct": pl.Float64,
    "direct_pct": pl.Float64,
    "primary_dealer_pct": pl.Float64,
}

_FIELDS = [
    "cusip",
    "auction_date",
    "announcemt_date",
    "issue_date",
    "maturity_date",
    "security_term",
    "original_security_term",
    "reopening",
    "offering_amt",
    "total_accepted",
    "bid_to_cover_ratio",
    "high_yield",
    "indirect_bidder_accepted",
    "direct_bidder_accepted",
    "primary_dealer_accepted",
]


def download(skip_network: bool = False) -> Path:
    out = RAW / NAME / "auctions.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if skip_network:
        if not out.exists():
            raise FileNotFoundError(f"skip_network set but {out} missing")
        return out
    params = {
        "filter": (
            "original_security_term:eq:10-Year,security_type:eq:Note,"
            "inflation_index_security:eq:No,auction_date:gte:2010-01-01"
        ),
        "fields": ",".join(_FIELDS),
        "page[size]": "1000",
        "sort": "auction_date",
    }
    with http_client() as c:
        r = c.get(BASE, params=params)
        r.raise_for_status()
        payload = r.json()
    rows = payload.get("data", [])
    expected = payload.get("meta", {}).get("total-count")
    if expected is not None and expected != len(rows):
        raise RuntimeError(f"pagination required: got {len(rows)} of {expected} rows; raise page[size]")
    out.write_text(json.dumps(rows, indent=2))
    log.info("%s: fetched %d auction records", NAME, len(rows))
    return out


def _f(x: Any) -> float | None:
    if x in (None, "", "null"):
        return None
    try:
        return float(str(x).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return None


def _d(x: Any) -> dt.date | None:
    if not x:
        return None
    s = str(x)[:10]
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    raw_path = raw_path or (RAW / NAME / "auctions.json")
    records = json.loads(raw_path.read_text())
    parsed = []
    for r in records:
        offering = _f(r.get("offering_amt"))
        accepted = _f(r.get("total_accepted"))
        indirect = _f(r.get("indirect_bidder_accepted"))
        direct = _f(r.get("direct_bidder_accepted"))
        dealer = _f(r.get("primary_dealer_accepted"))
        # Convert competitive-allocation dollars to percentages of total accepted.
        # All three are reported as accepted dollars at competitive auction.
        denom = accepted if accepted else None
        parsed.append(
            {
                "cusip": r.get("cusip"),
                "auction_date": _d(r.get("auction_date")),
                "announcement_date": _d(r.get("announcemt_date")),
                "issue_date": _d(r.get("issue_date")),
                "maturity_date": _d(r.get("maturity_date")),
                "security_term": r.get("security_term"),
                "is_reopening": str(r.get("reopening", "")).strip().lower() == "yes",
                "offering_amt_usd": offering,
                "total_accepted_usd": accepted,
                "bid_to_cover_ratio": _f(r.get("bid_to_cover_ratio")),
                "high_yield_pct": _f(r.get("high_yield")),
                "indirect_pct": (indirect / denom * 100.0) if (indirect is not None and denom) else None,
                "direct_pct": (direct / denom * 100.0) if (direct is not None and denom) else None,
                "primary_dealer_pct": (dealer / denom * 100.0) if (dealer is not None and denom) else None,
            }
        )
    df = pl.DataFrame(parsed, schema=SCHEMA).sort("auction_date")
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("no auction rows after cleaning")
    hy = df["high_yield_pct"].drop_nulls()
    if hy.len() and (hy.min() < 0 or hy.max() > 20):
        raise ValueError(f"high_yield_pct out of plausible range: [{hy.min()}, {hy.max()}]")
    btc = df["bid_to_cover_ratio"].drop_nulls()
    if btc.len() and btc.min() < 1.0:
        # B/C < 1.0 means undersubscribed; extremely rare for 10y. Surface, do not silently pass.
        bad = df.filter(pl.col("bid_to_cover_ratio") < 1.0)
        raise ValueError(f"undersubscribed auction(s) — surface to user: {bad.to_dicts()}")
    seq_bad = df.filter(
        (pl.col("auction_date") < pl.col("announcement_date")) | (pl.col("issue_date") < pl.col("auction_date"))
    )
    if seq_bad.height > 0:
        raise ValueError(f"date sequence violation in {seq_bad.height} rows")
    alloc_sum = (
        pl.col("indirect_pct").fill_null(0)
        + pl.col("direct_pct").fill_null(0)
        + pl.col("primary_dealer_pct").fill_null(0)
    )
    pct_bad = df.filter(alloc_sum > 102.0)
    if pct_bad.height > 0:
        raise ValueError(f"allocation pct sums >102% in {pct_bad.height} rows — accounting issue")


def run(skip_network: bool = False) -> Path:
    raw = download(skip_network=skip_network)
    df = clean(raw)
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description=(
            "10y US Treasury note auctions (incl. reopenings) since 2010, "
            "from fiscaldata.treasury.gov auctions_query."
        ),
        files=[raw, out],
        rows=df.height,
        notes=(
            "Indirect/direct/primary_dealer percentages computed from accepted-dollar "
            "fields divided by total_accepted (the API ships dollars, not pcts)."
        ),
    )
    return out
