"""Shared scaffolding for ingest modules: paths, HTTP, manifest, schema check."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
import polars as pl

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
RAW = DATA / "raw"
INTERIM = DATA / "interim"
PROCESSED = DATA / "processed"

USER_AGENT = "fi-impact/0.1 (research; contact: timothy@conway.ai)"
HTTP_TIMEOUT = 60.0


@contextmanager
def http_client(extra_headers: dict[str, str] | None = None) -> Iterator[httpx.Client]:
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    with httpx.Client(headers=headers, timeout=HTTP_TIMEOUT, follow_redirects=True) as c:
        yield c


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Manifest:
    name: str
    source_url: str
    description: str
    downloaded_at: str
    files: dict[str, str] = field(default_factory=dict)
    rows: int | None = None
    notes: str = ""

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, sort_keys=True))


def write_manifest(
    *,
    name: str,
    source_url: str,
    description: str,
    files: list[Path],
    rows: int | None = None,
    notes: str = "",
) -> Path:
    out_dir = RAW / name
    out_dir.mkdir(parents=True, exist_ok=True)
    rel_files = {}
    for p in files:
        try:
            key = str(p.relative_to(ROOT))
        except ValueError:
            key = str(p)
        rel_files[key] = sha256_file(p) if p.exists() else ""
    m = Manifest(
        name=name,
        source_url=source_url,
        description=description,
        downloaded_at=datetime.now(UTC).isoformat(),
        files=rel_files,
        rows=rows,
        notes=notes,
    )
    path = out_dir / "manifest.json"
    m.write(path)
    return path


def assert_schema(df: pl.DataFrame, expected: dict[str, pl.DataType | type[pl.DataType]]) -> None:
    actual = dict(df.schema)
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing or extra:
        raise ValueError(f"schema mismatch in dataframe — missing={missing} extra={extra}")
    bad = [(c, expected[c], actual[c]) for c in expected if actual[c] != expected[c]]
    if bad:
        msg = "; ".join(f"{c}: expected {e}, got {a}" for c, e, a in bad)
        raise ValueError(f"dtype mismatch — {msg}")


def write_interim(df: pl.DataFrame, name: str) -> Path:
    out = INTERIM / f"{name}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out)
    log.info("%s: wrote %d rows to %s", name, len(df), out)
    return out
