# Thresholds are PLACEHOLDERS. After your first real run, set them a little below the numbers you actually measured.
MIN_ACCURACY ?= 0.80
MAX_P95 ?=

.PHONY: test eval
test:
	python -m pytest -q

# Regression gate: run the 50-email eval against the model in .env; fails (exit 1) if it regresses.
#   make eval                        # accuracy gate only
#   make eval MIN_ACCURACY=0.85 MAX_P95=20
eval:
	python -m evals.run --min-accuracy $(MIN_ACCURACY) $(if $(MAX_P95),--max-p95 $(MAX_P95))
