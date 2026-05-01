.PHONY: all data features estimate memo test lint typecheck clean help

UV := uv

help:
	@echo "Targets:"
	@echo "  make data       - run all ingest modules (Phase 1)"
	@echo "  make features   - build analysis-ready features (Phase 2)"
	@echo "  make estimate   - run OLS baseline + IV-DML (Phases 3-4)"
	@echo "  make memo       - render the one-page memo (Phase 6)"
	@echo "  make all        - data -> features -> estimate -> memo"
	@echo "  make test       - run pytest"
	@echo "  make lint       - run ruff"
	@echo "  make typecheck  - run mypy"
	@echo "  make clean      - remove interim/processed data"

all: data features estimate memo
	@echo "[all] pipeline complete"

data:
	@echo "[data] stub — Phase 1 not implemented"

features:
	@echo "[features] stub — Phase 2 not implemented"

estimate:
	@echo "[estimate] stub — Phases 3-4 not implemented"

memo:
	@echo "[memo] stub — Phase 6 not implemented"

test:
	$(UV) run pytest

lint:
	$(UV) run ruff check .

typecheck:
	$(UV) run mypy

clean:
	rm -rf data/interim/* data/processed/*
	@echo "[clean] cleared interim and processed; raw left intact"
