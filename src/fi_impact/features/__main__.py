"""CLI entry: `uv run python -m fi_impact.features` builds features_5min.parquet."""

from __future__ import annotations

import logging
import sys

from . import build


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
    build.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
