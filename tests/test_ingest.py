"""Per-module ingest tests using tiny fixtures (no network)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import polars as pl
import pytest

from fi_impact.ingest import (
    cme_ff_futures,
    cme_ty_ticks,
    fomc,
    fred,
    macro_releases,
    nyfed_fr2004,
    quarter_ends,
    treasurydirect,
)

# ---------- quarter_ends ----------


def test_quarter_ends_clean_validate() -> None:
    df = quarter_ends.clean()
    quarter_ends.validate(df)
    assert df.height == (quarter_ends.END_YEAR - quarter_ends.START_YEAR + 1) * 4


# ---------- treasurydirect ----------


def test_treasurydirect_clean_validate(tmp_path: Path) -> None:
    sample = [
        {
            "cusip": "91282CMW8",
            "auction_date": "2024-02-07",
            "announcemt_date": "2024-02-01",
            "issue_date": "2024-02-15",
            "maturity_date": "2034-02-15",
            "security_term": "10-Year",
            "original_security_term": "10-Year",
            "reopening": "No",
            "offering_amt": "42000000000",
            "total_accepted": "44900000000",
            "bid_to_cover_ratio": "2.56",
            "high_yield": "4.093",
            "indirect_bidder_accepted": "30000000000",
            "direct_bidder_accepted": "10000000000",
            "primary_dealer_accepted": "4900000000",
        },
    ]
    raw = tmp_path / "auctions.json"
    raw.write_text(json.dumps(sample))
    df = treasurydirect.clean(raw)
    treasurydirect.validate(df)
    assert df.height == 1
    assert df["is_reopening"][0] is False
    assert abs(df["indirect_pct"][0] - 30000000000 / 44900000000 * 100) < 1e-6


# ---------- fred ----------


def test_fred_clean_validate(tmp_path: Path) -> None:
    csv = "observation_date,VIXCLS\n2010-01-04,20.04\n2010-01-05,19.35\n2024-01-02,13.20\n"
    raw = tmp_path / "fredgraph.csv"
    raw.write_text(csv)
    df = fred.clean(raw)
    fred.validate(df)
    assert df.height == 3
    assert df.columns == ["date", "vix_close"]


# ---------- fomc ----------


def test_fomc_modern_parser() -> None:
    html = """
    <a id="42828">2026 FOMC Meetings</a>
    <div class="row fomc-meeting">
      <div class="fomc-meeting__month col-xs-5"><strong>March</strong></div>
      <div class="fomc-meeting__date col-xs-4">17-18*</div>
    </div>
    <div class="row fomc-meeting">
      <div class="fomc-meeting__month col-xs-5"><strong>January</strong></div>
      <div class="fomc-meeting__date col-xs-4">27-28</div>
    </div>
    """
    parsed = fomc._parse_modern(html)
    assert (2026, "March", "17-18*") in parsed
    assert (2026, "January", "27-28") in parsed


def test_fomc_historical_parser() -> None:
    html = '<h5 class="panel-heading">January 26-27 Meeting - 2010</h5>'
    parsed = fomc._parse_historical(html)
    assert parsed == [(2010, "January", "26-27")]


def test_fomc_resolve_release_date() -> None:
    # two-day meeting same month, with projections asterisk
    d, two_day, has_proj = fomc._resolve(2026, "March", "17-18*")
    assert d == dt.date(2026, 3, 18) and two_day and has_proj
    # cross-month meeting (e.g. Jan 31 - Feb 1); slash-form month name
    d, two_day, _ = fomc._resolve(2024, "Jan/Feb", "31-1")
    assert d == dt.date(2024, 2, 1) and two_day
    # full-name slash form ("July/August") used by historical "Month dd-Month dd"
    d, two_day, _ = fomc._resolve(2012, "July/August", "31-1")
    assert d == dt.date(2012, 8, 1) and two_day
    # single-day
    d, two_day, _ = fomc._resolve(2020, "March", "15")
    assert d == dt.date(2020, 3, 15) and not two_day


def test_fomc_split_month_date() -> None:
    assert fomc._split_month_date("January 27-28") == ("January", "27-28")
    assert fomc._split_month_date("Jan/Feb 31-1") == ("Jan/Feb", "31-1")
    assert fomc._split_month_date("July 31-August 1") == ("July/August", "31-1")
    assert fomc._split_month_date("January 27-28*") == ("January", "27-28*")
    assert fomc._split_month_date("August 22 (notation vote)") is None


def test_fomc_clean_validate(tmp_path: Path) -> None:
    cur = tmp_path / "current.html"
    cur.write_text(
        """
    <a id="111">2025 FOMC Meetings</a>
    """
        + "\n".join(
            f'<div class="fomc-meeting__month col-xs-5"><strong>{m}</strong></div>'
            f'<div class="fomc-meeting__date col-xs-4">15-16*</div>'
            for m in ("January", "March", "May", "June", "July", "September", "November", "December")
        )
    )
    paths = [cur]
    df = fomc.clean(paths)
    assert df.height == 8
    fomc.validate(df)


# ---------- macro_releases ----------


def test_macro_releases_clean_validate() -> None:
    df = macro_releases.clean()
    macro_releases.validate(df)
    assert df["release_time_verified"].any() is False
    assert set(df["indicator"].unique().to_list()) == {"NFP", "CPI", "GDP_advance"}


# ---------- nyfed_fr2004 ----------


def test_nyfed_fr2004_clean_validate(tmp_path: Path) -> None:
    csv = (
        '"As Of Date","Time Series","Value (millions)"\n'
        '"2013-04-03","PDPOSGST-TOT","108014"\n'
        '"2013-04-10","PDPOSGST-TOT","137924"\n'
    )
    raw = tmp_path / "PDPOSGST-TOT.csv"
    raw.write_text(csv)
    df = nyfed_fr2004.clean(raw)
    nyfed_fr2004.validate(df)
    assert df.height == 2


# ---------- cme stubs ----------


def test_cme_ty_ticks_validate_against_fixture() -> None:
    df = pl.DataFrame(
        {
            "ts_utc": [dt.datetime(2024, 3, 15, 13, 30, 0, 100)],
            "contract": ["ZNH4"],
            "price": [110.5],
            "size": [10],
            "aggressor_side": ["B"],
            "bid_price": [110.484375],
            "bid_size": [50],
            "ask_price": [110.515625],
            "ask_size": [60],
            "is_front_month": [True],
            "crosses_roll": [False],
        },
        schema=cme_ty_ticks.SCHEMA,
    )
    cme_ty_ticks.validate(df)


def test_cme_ty_ticks_download_raises() -> None:
    with pytest.raises(NotImplementedError):
        cme_ty_ticks.download()


def test_cme_ff_futures_validate_against_fixture() -> None:
    df = pl.DataFrame(
        {
            "settle_date": [dt.date(2024, 3, 15)],
            "contract": ["ZQH4"],
            "expiry_year": [2024],
            "expiry_month": [3],
            "settle_price": [94.7],
            "implied_rate_pct": [5.3],
        },
        schema=cme_ff_futures.SCHEMA,
    )
    cme_ff_futures.validate(df)


def test_cme_ff_futures_download_raises() -> None:
    with pytest.raises(NotImplementedError):
        cme_ff_futures.download()
