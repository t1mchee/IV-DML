# fi-impact

IV-DML estimator of price impact in 10-year Treasury futures (TY), benchmarked against an OLS impact baseline. The aim is to characterize where and when the two diverge, and quantify the bias on a representative trade in stress regimes.

See [PROJECT.md](PROJECT.md) for the full brief.

## Status

Phase 0 — scaffolding only. Pipeline targets are stubs.

## Reproduce

```sh
uv sync                # provision env from pyproject.toml
uv run pre-commit install
make all               # data -> features -> estimate -> memo (currently stubs)
make test              # smoke test
```

## Layout

```
data/{raw,interim,processed}   # gitignored
src/fi_impact/
  ingest/        # one module per data source (Phase 1)
  features/      # returns, signed flow, controls (Phase 2)
  instruments/   # auction / FOMC / quarter-end IVs (Phase 2)
  models/        # OLS baseline (Phase 3), IV-DML (Phase 4)
  eval/          # diagnostics, plots (Phase 5)
tests/
memo/            # one-page writeup (Phase 6)
```

## What this isn't

- Not a forecasting model. The ML in IV-DML fits nuisance functions; the target is a causal coefficient, not a prediction.
- Not a trading signal. Impact estimates inform execution sizing and TCA, not directional bets.
- Not a multi-asset study. Scope is TY front-month only until the framework is validated.
- Not a substitute for trader judgment in stress regimes — it's a calibrated prior, with diagnostics that flag where the calibration is weak.
