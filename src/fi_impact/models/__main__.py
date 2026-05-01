"""CLI: `uv run python -m fi_impact.models` runs Phase 3 (OLS baseline)."""

from __future__ import annotations

import logging
import sys

from . import iv_dml, ols_baseline


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
    ols_baseline.run()
    iv_dml.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
