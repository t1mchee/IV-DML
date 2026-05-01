"""Bauer-Swanson Monetary Policy Surprise (MPS) series.

Replaces the cme_ff_futures stub. The Bauer-Swanson series is the published,
peer-reviewed FOMC policy news shock — extracted from a 30-min window around
each FOMC announcement using fed funds + Eurodollar futures, then
orthogonalized against pre-meeting macro state to satisfy the
high-frequency-identification exogeneity assumption.

For our IV-DML setup we use MPS_ORTH (the orthogonalized composite) on the
"FOMC (update 2023)" sheet, restricted to scheduled meetings (Unscheduled=0),
multiplied by 100 to get basis points.

Reference: Bauer & Swanson (2023), "A Reassessment of Monetary Policy Surprises
and High-Frequency Identification", NBER Macroeconomics Annual.
"""

from __future__ import annotations

import datetime as dt
import logging
from io import BytesIO
from pathlib import Path

import openpyxl
import polars as pl

from ._common import RAW, assert_schema, http_client, write_interim, write_manifest

log = logging.getLogger(__name__)

NAME = "bauer_swanson_mps"
SOURCE_URL = "https://www.frbsf.org/wp-content/uploads/monetary-policy-surprises-data.xlsx"
SHEET = "FOMC (update 2023)"

SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "meeting_date": pl.Date,
    "meeting_time_et": pl.Utf8,
    "is_unscheduled": pl.Boolean,
    "mps_bp": pl.Float64,  # raw composite policy news shock (bp)
    "mps_orth_bp": pl.Float64,  # orthogonalized composite (bp) — primary instrument
    "ff1_bp": pl.Float64,  # front fed-funds futures change (bp)
    "ff2_bp": pl.Float64,  # 2nd-month fed-funds futures change (bp)
    "tnote10_bp": pl.Float64,  # 10y note yield change (bp) in same window
}


def download(skip_network: bool = False) -> Path:
    out = RAW / NAME / "monetary-policy-surprises-data.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    if skip_network:
        if not out.exists():
            raise FileNotFoundError(f"skip_network set but {out} missing")
        return out
    with http_client() as c:
        r = c.get(SOURCE_URL)
        r.raise_for_status()
        out.write_bytes(r.content)
    log.info("%s: fetched %d bytes", NAME, len(r.content))
    return out


def _to_date(v: object) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        try:
            return dt.datetime.fromisoformat(v[:10]).date()
        except ValueError:
            return None
    return None


def _to_time_str(v: object) -> str | None:
    if isinstance(v, dt.datetime):
        return v.strftime("%H:%M")
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    if isinstance(v, str) and v:
        return v.strip()
    return None


def _bp(v: object) -> float | None:
    """Parse a value reported in percentage points and return basis points."""
    if v is None or v == "":
        return None
    try:
        return float(v) * 100.0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def clean(raw_path: Path | None = None) -> pl.DataFrame:
    raw_path = raw_path or (RAW / NAME / "monetary-policy-surprises-data.xlsx")
    wb = openpyxl.load_workbook(BytesIO(raw_path.read_bytes()), data_only=True, read_only=True)
    if SHEET not in wb.sheetnames:
        raise ValueError(f"sheet {SHEET!r} missing from xlsx; have {wb.sheetnames}")
    ws = wb[SHEET]
    rows_iter = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(rows_iter)]
    idx = {name: i for i, name in enumerate(header)}
    required = {"Date", "Time", "Unscheduled", "MPS", "MPS_ORTH", "FF1", "FF2", "TNOTE10"}
    missing = required - set(idx)
    if missing:
        raise ValueError(f"missing columns in {SHEET!r}: {missing}")
    out: list[dict] = []
    for row in rows_iter:
        d = _to_date(row[idx["Date"]])
        if d is None:
            continue
        out.append(
            {
                "meeting_date": d,
                "meeting_time_et": _to_time_str(row[idx["Time"]]),
                "is_unscheduled": bool(row[idx["Unscheduled"]] or 0),
                "mps_bp": _bp(row[idx["MPS"]]),
                "mps_orth_bp": _bp(row[idx["MPS_ORTH"]]),
                "ff1_bp": _bp(row[idx["FF1"]]),
                "ff2_bp": _bp(row[idx["FF2"]]),
                "tnote10_bp": _bp(row[idx["TNOTE10"]]),
            }
        )
    df = pl.DataFrame(out, schema=SCHEMA).sort("meeting_date")
    return df


def validate(df: pl.DataFrame) -> None:
    assert_schema(df, SCHEMA)
    if df.height == 0:
        raise ValueError("empty Bauer-Swanson MPS dataframe")
    # Plausible range for a 30-min FOMC surprise: ±50 bp (Bear Stearns / GFC era hit ~30bp).
    for col in ("mps_bp", "mps_orth_bp", "ff1_bp", "ff2_bp", "tnote10_bp"):
        s = df[col].drop_nulls()
        if s.len() and (s.min() < -100 or s.max() > 100):
            raise ValueError(f"{col} out of plausible ±100bp range: [{s.min()}, {s.max()}]")


def run(skip_network: bool = False) -> Path:
    raw = download(skip_network=skip_network)
    df = clean(raw)
    validate(df)
    if df["meeting_date"].min() > dt.date(1990, 1, 1):
        raise ValueError("full-history check failed: expected pre-1990 history")
    out = write_interim(df, NAME)
    write_manifest(
        name=NAME,
        source_url=SOURCE_URL,
        description=(
            "Bauer-Swanson Monetary Policy Surprise series, FOMC sheet (update 2023). "
            "MPS_ORTH is the headline orthogonalized policy-news shock; use as primary FOMC instrument."
        ),
        files=[raw, out],
        rows=df.height,
        notes=(
            "All shock columns scaled to basis points (raw xlsx is in percentage points; we ×100). "
            "Filter to is_unscheduled=False for scheduled-meeting analysis. "
            "Updated irregularly by the authors — re-run periodically."
        ),
    )
    return out
