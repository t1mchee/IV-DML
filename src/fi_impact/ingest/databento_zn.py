"""CME ZN (10y T-Note futures) intraday data from Databento.

Replaces the cme_ty_ticks stub. Pulls trades from Databento's GLBX.MDP3 dataset
for the front-month continuous contract (`ZN.c.0`). Roll behavior is built in
by Databento (smart roll on volume/open-interest).

COST GATE: download() is skipped by `make data` orchestration unless invoked
directly with --confirm-cost. This avoids accidental billing — every call
fetches a cost estimate first, compares to confirm_cost_usd, and only proceeds
if the estimate fits.

Pipeline:
  download()  - Databento .dbn.zst → data/raw/databento_zn/trades_*.dbn.zst
  _to_trades_parquet()  - decode dbn → data/raw/databento_zn/trades_*.parquet
                          (Rust-side streaming via Databento's to_parquet)
  clean()  - polars LazyFrame aggregates trades → 1-minute bars with tick-rule
             signed flow. Output: data/interim/databento_zn.parquet (small).

The 1-minute layout is what Phase 2 needs (returns + signed volume at 1/5/30
min). Trades are NOT kept in interim — the raw .dbn and intermediate trades
parquet stay under data/raw and can be re-aggregated if a different bar size
is needed.

Signed-flow caveat: pure tick test (uptick=buy, downtick=sell, zero-tick carry
forward), not Lee-Ready. We don't have quotes in the trades schema. This is
the standard fallback when only trade prints are available.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import databento as db
import polars as pl
from dotenv import load_dotenv

from ._common import RAW, assert_schema, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "databento_zn"
DATASET = "GLBX.MDP3"
SYMBOL = "ZN.c.0"  # continuous front-month
DEFAULT_START = "2020-01-02"
DEFAULT_END = "2026-04-30"
DEFAULT_SCHEMA = "trades"
SOURCE_URL = f"databento:{DATASET}/{SYMBOL}"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "minute": pl.Datetime("us", "UTC"),
    "open": pl.Float64,
    "high": pl.Float64,
    "low": pl.Float64,
    "close": pl.Float64,
    "volume": pl.Int64,
    "signed_volume": pl.Int64,  # +/- via tick test
    "n_trades": pl.UInt32,
}


def _client() -> db.Historical:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    if not os.environ.get("DATABENTO_API_KEY"):
        raise RuntimeError("DATABENTO_API_KEY not set; put it in .env at repo root")
    return db.Historical()


def estimate_cost(
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
    schema: str = DEFAULT_SCHEMA,
) -> float:
    return float(
        _client().metadata.get_cost(
            dataset=DATASET,
            symbols=[SYMBOL],
            schema=schema,
            start=start,
            end=end,
            stype_in="continuous",
        )
    )


def download(
    skip_network: bool = False,
    *,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
    schema: str = DEFAULT_SCHEMA,
    confirm_cost_usd: float = 0.0,
) -> Path:
    out_dir = RAW / NAME
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{schema}_{start}_{end}.dbn.zst"
    if skip_network:
        if not out.exists():
            raise FileNotFoundError(f"skip_network set but {out} missing")
        return out
    cost = estimate_cost(start, end, schema)
    if cost > confirm_cost_usd:
        raise RuntimeError(
            f"download cost ${cost:.2f} exceeds confirm_cost_usd=${confirm_cost_usd:.2f}. "
            f"Re-invoke with --confirm-cost {cost:.2f} (or higher) to authorize this billing."
        )
    log.info("%s: cost-confirmed ${:.2f} (limit ${:.2f}); downloading...", NAME, cost, confirm_cost_usd)
    _client().timeseries.get_range(
        dataset=DATASET,
        symbols=[SYMBOL],
        schema=schema,
        start=start,
        end=end,
        stype_in="continuous",
        path=str(out),
    )
    log.info("%s: wrote %d bytes to %s", NAME, out.stat().st_size, out)
    return out


def _to_trades_parquet(dbn_path: Path) -> Path:
    """Stream-decode a .dbn.zst into a parquet of raw trades (one row per print)."""
    out = dbn_path.with_suffix(".parquet")
    if out.exists() and out.stat().st_mtime > dbn_path.stat().st_mtime:
        return out
    store = db.DBNStore.from_file(str(dbn_path))
    store.to_parquet(str(out), price_type="float", pretty_ts=True, map_symbols=False)
    return out


def _aggregate_to_minute_bars(trades_pq: Path) -> pl.DataFrame:
    """trades parquet → 1-minute OHLCV with tick-rule signed volume."""
    lazy = pl.scan_parquet(trades_pq)
    # Standardize column names; Databento writes ts_event, price, size, side, etc.
    lazy = lazy.select(
        pl.col("ts_event").cast(pl.Datetime("us", "UTC")),
        pl.col("price").cast(pl.Float64),
        pl.col("size").cast(pl.Int64),
    ).sort("ts_event")
    # Tick rule on the trade stream
    lazy = lazy.with_columns(
        pl.when(pl.col("price") > pl.col("price").shift(1))
        .then(1)
        .when(pl.col("price") < pl.col("price").shift(1))
        .then(-1)
        .otherwise(None)
        .alias("_dir")
    ).with_columns(pl.col("_dir").forward_fill().fill_null(0).alias("_signed"))
    lazy = lazy.with_columns((pl.col("_signed") * pl.col("size")).cast(pl.Int64).alias("signed_size"))
    bars = (
        lazy.group_by_dynamic("ts_event", every="1m", closed="left")
        .agg(
            pl.col("price").first().alias("open"),
            pl.col("price").max().alias("high"),
            pl.col("price").min().alias("low"),
            pl.col("price").last().alias("close"),
            pl.col("size").sum().alias("volume"),
            pl.col("signed_size").sum().alias("signed_volume"),
            pl.len().cast(pl.UInt32).alias("n_trades"),
        )
        .rename({"ts_event": "minute"})
        .sort("minute")
    )
    return bars.collect(engine="streaming")


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    """Decode .dbn.zst → trades parquet → 1-minute bars with tick-rule signing."""
    if raw_path is None:
        cands = sorted((RAW / NAME).glob("trades_*.dbn.zst"))
        if not cands:
            raise FileNotFoundError(f"no trade files in {RAW / NAME}; run download() first")
        raw_path = cands[-1]
    trades_pq = _to_trades_parquet(raw_path)
    log.info("%s: decoded %s → %s (%.1f MB)", NAME, raw_path.name, trades_pq.name, trades_pq.stat().st_size / 1e6)
    bars = _aggregate_to_minute_bars(trades_pq)
    log.info("%s: aggregated to %d 1-minute bars", NAME, bars.height)
    return bars.select(list(SCHEMA.keys()))


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty 1-min bars dataframe")
    for col in ("open", "high", "low", "close"):
        s = df[col].drop_nulls()
        if s.len() == 0:
            continue
        if s.min() < 80 or s.max() > 160:
            raise ValueError(f"ZN {col} out of plausible [80, 160]: [{s.min()}, {s.max()}]")
    bad_hl = df.filter(
        (pl.col("high") < pl.col("low")) | (pl.col("close") > pl.col("high")) | (pl.col("close") < pl.col("low"))
    )
    if bad_hl.height > 0:
        raise ValueError(f"OHLC inconsistency in {bad_hl.height} bars")
    if (df["volume"] < 0).any():
        raise ValueError("negative volume in bars")
    # Sanity: net signed flow shouldn't be wildly biased over a long sample.
    net = df["signed_volume"].sum()
    gross = df["volume"].sum()
    if gross > 0 and abs(net) / gross > 0.5:
        log.warning("%s: net signed flow imbalance %.1f%% — investigate", NAME, 100 * net / gross)


def run(skip_network: bool = False) -> Path:
    """Skipped by default — pulling ticks costs real money. Invoke directly:
    `uv run python -m fi_impact.ingest databento_zn --confirm-cost 150`.
    """
    raise NotImplementedError(
        f"{NAME} is cost-gated. Run via: "
        f"`uv run python -m fi_impact.ingest databento_zn --confirm-cost <usd>`. "
        f"Estimate first with: `python -c 'from fi_impact.ingest.databento_zn import estimate_cost; "
        f"print(estimate_cost())'`."
    )


def run_with_confirm(
    confirm_cost_usd: float,
    start: str = DEFAULT_START,
    end: str = DEFAULT_END,
    schema: str = DEFAULT_SCHEMA,
) -> Path:
    raw = download(start=start, end=end, schema=schema, confirm_cost_usd=confirm_cost_usd)
    df = clean(raw)
    validate(df)
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description=(
            f"CME ZN ({SYMBOL}) {schema} from Databento {DATASET}, "
            f"{start} to {end}. Tick-rule signed flow added in clean()."
        ),
        files=[raw, out],
        rows=df.height,
        notes=(
            "side column is Databento's native aggressor flag where available; "
            "signed_size is computed via the tick rule for consistency across rows. "
            "Front-month continuous contract — Databento handles the roll smartly."
        ),
    )
    return out
