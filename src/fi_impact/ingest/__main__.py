"""CLI orchestrator for ingest modules.

Usage:
  python -m fi_impact.ingest                # run all
  python -m fi_impact.ingest fred fomc      # run named modules
  python -m fi_impact.ingest --skip-network # use cached raw files
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from pathlib import Path

from . import (
    bauer_swanson_mps,
    databento_zn,
    fomc,
    fred,
    macro_releases,
    nyfed_fr2004,
    quarter_ends,
    treasurydirect,
)

REGISTRY: dict[str, Callable[..., Path]] = {
    "quarter_ends": quarter_ends.run,
    "treasurydirect": treasurydirect.run,
    "fred": fred.run,
    "fomc": fomc.run,
    "macro_releases": macro_releases.run,
    "nyfed_fr2004": nyfed_fr2004.run,
    "bauer_swanson_mps": bauer_swanson_mps.run,
    "databento_zn": databento_zn.run,  # cost-gated; raises unless --confirm-cost is set
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fi_impact.ingest")
    ap.add_argument("modules", nargs="*", help=f"subset of: {', '.join(REGISTRY)}")
    ap.add_argument("--skip-network", action="store_true", help="reuse cached raw files")
    ap.add_argument(
        "--confirm-cost", type=float, default=0.0, help="authorize Databento downloads up to this USD amount"
    )
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s — %(message)s")
    log = logging.getLogger("ingest")

    targets = args.modules or list(REGISTRY)
    unknown = [m for m in targets if m not in REGISTRY]
    if unknown:
        ap.error(f"unknown modules: {unknown}")

    failed: list[str] = []
    skipped: list[str] = []
    for name in targets:
        log.info("=== %s ===", name)
        try:
            if name == "databento_zn" and args.confirm_cost > 0:
                databento_zn.run_with_confirm(confirm_cost_usd=args.confirm_cost)
            else:
                REGISTRY[name](skip_network=args.skip_network)
        except NotImplementedError as e:
            log.warning("%s: SKIPPED — %s", name, e)
            skipped.append(name)
        except Exception as e:  # noqa: BLE001
            log.error("%s: FAILED — %s", name, e, exc_info=True)
            failed.append(name)
    log.info("done: %d ok, %d skipped, %d failed", len(targets) - len(failed) - len(skipped), len(skipped), len(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
