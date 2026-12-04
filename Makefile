# Thresholds sit a little below one real run (Llama 3.1 8B via Ollama: 76% accuracy, p95 133s). Re-measure when you change model or hardware.
MIN_ACCURACY ?= 0.70
MAX_P95 ?= 150

.PHONY: test eval
test:
	python -m pytest -q

# Regression gate: run the 50-email eval against the model in .env; fails (exit 1) if it regresses.
#   make eval                                  # accuracy and p95 gate (0.70 / 150s)
#   make eval MIN_ACCURACY=0.75 MAX_P95=120    # override the thresholds
eval:
	python -m evals.run --min-accuracy $(MIN_ACCURACY) $(if $(MAX_P95),--max-p95 $(MAX_P95))
