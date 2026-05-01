"""CME ZN (10y T-Note futures) intraday data from Databento.

Replaces the cme_ty_ticks stub. Pulls trades or top-of-book from Databento's
GLBX.MDP3 dataset for the front-month continuous contract (`ZN.c.0`). Roll
behavior is built in by Databento (smart roll on volume/open-interest).

COST GATE: download() is skipped by `make data` orchestration unless invoked
directly with --confirm-cost. This avoids accidental billing — every call
fetches a cost estimate first, compares to confirm_cost_usd, and only proceeds
if the estimate fits.

Default plan (matches Phase 1 recommendation): schema=`trades`, 2020-01-02 to
present, ~$131 on Databento pricing. Tick-rule signing in clean(): aggressor
side inferred from price change vs prior trade (uptick=buy, downtick=sell,
zero-tick=carry forward). Approximate Lee-Ready that's standard for trades-only
data.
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
    "ts_event": pl.Datetime("us", "UTC"),
    "price": pl.Float64,
    "size": pl.Int64,
    "side": pl.Utf8,  # native aggressor flag from Databento ('A' ask=buy / 'B' bid=sell / 'N')
    "signed_size": pl.Int64,  # tick-rule-signed: +size for buys, -size for sells
    "instrument_id": pl.UInt32,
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


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    """Decode the Databento .dbn.zst file, sign trades via the tick rule."""
    if raw_path is None:
        cands = sorted((RAW / NAME).glob("trades_*.dbn.zst"))
        if not cands:
            raise FileNotFoundError(f"no trade files in {RAW / NAME}; run download() first")
        raw_path = cands[-1]
    store = db.DBNStore.from_file(str(raw_path))
    df_pd = store.to_df(price_type="decimal")
    df = pl.from_pandas(df_pd.reset_index())
    df = df.rename({c: c.lower() for c in df.columns})
    keep = [c for c in ["ts_event", "price", "size", "side", "instrument_id"] if c in df.columns]
    df = df.select(keep)
    df = df.with_columns(
        pl.col("price").cast(pl.Float64),
        pl.col("size").cast(pl.Int64),
    ).sort("ts_event")
    # Tick rule: +1 if price > prior price, -1 if <, else carry forward.
    df = df.with_columns(
        pl.when(pl.col("price") > pl.col("price").shift(1))
        .then(1)
        .when(pl.col("price") < pl.col("price").shift(1))
        .then(-1)
        .otherwise(None)
        .alias("_dir")
    )
    df = df.with_columns(pl.col("_dir").forward_fill().fill_null(0).alias("_dir_filled"))
    df = df.with_columns((pl.col("_dir_filled") * pl.col("size")).cast(pl.Int64).alias("signed_size"))
    df = df.drop(["_dir", "_dir_filled"])
    if "side" not in df.columns:
        df = df.with_columns(pl.lit(None, dtype=pl.Utf8).alias("side"))
    df = df.with_columns(pl.col("side").cast(pl.Utf8))
    if "instrument_id" not in df.columns:
        df = df.with_columns(pl.lit(0, dtype=pl.UInt32).alias("instrument_id"))
    df = df.select(list(SCHEMA.keys()))
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty trades dataframe")
    p = df["price"].drop_nulls()
    if p.min() < 80 or p.max() > 160:
        raise ValueError(f"ZN price out of plausible range [80, 160]: [{p.min()}, {p.max()}]")
    if (df["size"] <= 0).any():
        raise ValueError("non-positive trade sizes present")
    # Sanity: signed_size sums shouldn't be wildly biased — equal proportions of
    # buys and sells over many trades. Net imbalance >50% over the full sample
    # would be suspicious.
    net = df["signed_size"].sum()
    gross = df["size"].sum()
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
