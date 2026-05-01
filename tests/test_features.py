"""Per-module feature tests on tiny fixtures (no real data, no network)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl
import pytest

from fi_impact.features import bars, controls, events, instruments, returns

# ---------- bars ----------


def _toy_1m_bars(start: dt.datetime, n_minutes: int = 30, base_price: float = 110.50) -> pl.DataFrame:
    rows = []
    for i in range(n_minutes):
        rows.append(
            {
                "minute": start + dt.timedelta(minutes=i),
                "open": base_price + 0.01 * (i % 4),
                "high": base_price + 0.02 + 0.01 * (i % 4),
                "low": base_price - 0.02 + 0.01 * (i % 4),
                "close": base_price + 0.015 + 0.01 * (i % 4),
                "volume": 100 + i * 5,
                "signed_volume": (-1 if i % 2 else 1) * (50 + i * 2),
                "n_trades": 20 + i,
            }
        )
    return pl.DataFrame(
        rows,
        schema={
            "minute": pl.Datetime("us", "UTC"),
            "open": pl.Float64,
            "high": pl.Float64,
            "low": pl.Float64,
            "close": pl.Float64,
            "volume": pl.Int64,
            "signed_volume": pl.Int64,
            "n_trades": pl.UInt32,
        },
    )


def test_bars_aggregate_to_5m_validate() -> None:
    start = dt.datetime(2024, 3, 15, 13, 30, tzinfo=dt.UTC)
    b1m = _toy_1m_bars(start, n_minutes=30)
    b5m = bars.aggregate_to_5m(b1m)
    bars.validate(b5m)
    assert b5m.height == 6  # 30 minutes / 5 = 6 bars
    # ts_end = window-end (start + 5min)
    assert b5m["ts_end"][0] == start + dt.timedelta(minutes=5)
    # First bar: 5 minutes of data
    assert b5m["volume"][0] == sum(100 + i * 5 for i in range(5))


# ---------- returns ----------


def test_returns_add_returns() -> None:
    start = dt.datetime(2024, 3, 15, 13, 30, tzinfo=dt.UTC)
    b1m = _toy_1m_bars(start, n_minutes=60)
    b5m = bars.aggregate_to_5m(b1m)
    out = returns.add_returns(b5m)
    assert "r_5m" in out.columns
    assert "r_30m_fwd" in out.columns
    assert "crosses_gap" in out.columns
    # First row r_5m is null (no prior bar)
    assert out["r_5m"][0] is None
    # crosses_gap is True at the first row (no prior bar)
    assert out["crosses_gap"][0] is True
    # r_5m on row 1 = log(close[1] / close[0])
    import math

    expected = math.log(out["close"][1] / out["close"][0])
    assert abs(out["r_5m"][1] - expected) < 1e-12


# ---------- controls ----------


def test_controls_time_features() -> None:
    rows = [
        {"ts_end": dt.datetime(2024, 3, 15, 19, 0, tzinfo=dt.UTC)},  # 15:00 ET → us_close
        {"ts_end": dt.datetime(2024, 3, 15, 17, 30, tzinfo=dt.UTC)},  # 13:30 ET → us_main
        {"ts_end": dt.datetime(2024, 3, 15, 14, 0, tzinfo=dt.UTC)},  # 10:00 ET → us_morning
        {"ts_end": dt.datetime(2024, 3, 15, 9, 0, tzinfo=dt.UTC)},  # 05:00 ET → european
        {"ts_end": dt.datetime(2024, 3, 15, 4, 0, tzinfo=dt.UTC)},  # 00:00 ET → asian
    ]
    df = pl.DataFrame(rows, schema={"ts_end": pl.Datetime("us", "UTC")})
    out = controls.add_time_features(df)
    assert out["tod_session"].to_list() == [
        "us_close",
        "us_main",
        "us_morning",
        "european",
        "asian",
    ]


def test_controls_realized_vol() -> None:
    # 30 5-min bars with constant returns → vol should be 0 once warmed up
    df = pl.DataFrame(
        {
            "ts_end": [dt.datetime(2024, 3, 15, h, m, tzinfo=dt.UTC) for h in range(13, 16) for m in range(0, 60, 5)],
            "r_5m": [0.001] * 36,
        },
        schema={"ts_end": pl.Datetime("us", "UTC"), "r_5m": pl.Float64},
    )
    out = controls.add_realized_vol(df.head(30))
    # By row 20 (well warmed up), realized_vol_1h should be ~0 (constant returns)
    v = out["realized_vol_1h"][20]
    assert v is not None and abs(v) < 1e-12


# ---------- events ----------


def test_events_days_to_next_and_windows(tmp_path: Path) -> None:
    # Stub the ingest paths by monkey-patching
    fomc_path = tmp_path / "fomc.parquet"
    td_path = tmp_path / "td.parquet"
    qe_path = tmp_path / "qe.parquet"

    pl.DataFrame({"meeting_date": [dt.date(2024, 3, 20)]}, schema={"meeting_date": pl.Date}).write_parquet(fomc_path)
    pl.DataFrame({"auction_date": [dt.date(2024, 3, 18)]}, schema={"auction_date": pl.Date}).write_parquet(td_path)
    pl.DataFrame({"date": [dt.date(2024, 3, 29)]}, schema={"date": pl.Date}).write_parquet(qe_path)

    # Patch module-level paths
    events.FOMC_PATH = fomc_path
    events.TD_PATH = td_path
    events.QE_PATH = qe_path

    df = pl.DataFrame(
        {
            "ts_end": [
                dt.datetime(2024, 3, 15, 13, 30, tzinfo=dt.UTC),  # 09:30 ET, 5 days to FOMC
                dt.datetime(2024, 3, 20, 18, 5, tzinfo=dt.UTC),  # 14:05 ET on FOMC day, in window
                dt.datetime(2024, 3, 18, 17, 5, tzinfo=dt.UTC),  # 13:05 ET on auction day, in window
            ]
        },
        schema={"ts_end": pl.Datetime("us", "UTC")},
    )
    out = events.add_days_to_events(df)
    # add_days_to_events sorts by ts_end; expectations are in chronological order:
    #   row 0: 13:30 UTC = 09:30 ET on 3-15 → 5 days to FOMC, not in any window
    #   row 1: 17:05 UTC = 13:05 ET on 3-18 → 2 days to FOMC, in_auction_window
    #   row 2: 18:05 UTC = 14:05 ET on 3-20 → 0 days to FOMC, in_fomc_window
    out = events.add_event_windows(out)
    assert out["days_to_next_fomc"].to_list() == [5, 2, 0]
    assert out["in_fomc_window"].to_list() == [False, False, True]
    assert out["in_auction_window"].to_list() == [False, True, False]


# ---------- instruments ----------


def test_instruments_fomc_and_auction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mps_path = tmp_path / "mps.parquet"
    td_path = tmp_path / "td.parquet"

    pl.DataFrame(
        {
            "meeting_date": [dt.date(2024, 3, 20)],
            "is_unscheduled": [False],
            "mps_orth_bp": [-3.5],
        },
        schema={"meeting_date": pl.Date, "is_unscheduled": pl.Boolean, "mps_orth_bp": pl.Float64},
    ).write_parquet(mps_path)

    pl.DataFrame(
        {
            "auction_date": [dt.date(2024, 1, 10), dt.date(2024, 2, 7), dt.date(2024, 3, 6), dt.date(2024, 3, 18)],
            "offering_amt_usd": [37e9, 37e9, 38e9, 42e9],  # 4-week trailing avg ≈ 37.33e9, surprise ≈ 4.67
        },
        schema={"auction_date": pl.Date, "offering_amt_usd": pl.Float64},
    ).write_parquet(td_path)

    monkeypatch.setattr(instruments, "MPS_PATH", mps_path)
    monkeypatch.setattr(instruments, "TD_PATH", td_path)

    df = pl.DataFrame(
        {
            "ts_end": [
                dt.datetime(2024, 3, 20, 18, 5, tzinfo=dt.UTC),  # FOMC day, in window
                dt.datetime(2024, 3, 18, 17, 5, tzinfo=dt.UTC),  # auction day, in window
                dt.datetime(2024, 3, 15, 13, 30, tzinfo=dt.UTC),  # neither
            ],
            "in_fomc_window": [True, False, False],
            "in_auction_window": [False, True, False],
        },
        schema={"ts_end": pl.Datetime("us", "UTC"), "in_fomc_window": pl.Boolean, "in_auction_window": pl.Boolean},
    )
    out = instruments.add_fomc_instrument(df)
    out = instruments.add_auction_instrument(out)
    assert out["mps_orth_bp"].to_list() == [-3.5, None, None]
    # auction surprise: 42 - mean(37,37,38) = 42 - 37.333 = 4.667
    assert abs(out["auction_surprise_bn"][1] - (42 - (37 + 37 + 38) / 3)) < 1e-9
    assert out["auction_surprise_bn"][0] is None
    assert out["auction_surprise_bn"][2] is None
