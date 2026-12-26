# Windows without make: use scripts/tasks.ps1 with the same task names.
.DEFAULT_GOAL := help
RUN := uv run --no-sync
.PHONY: help setup demo full run train optimize evaluate report snapshot test lint format screenshots docker clean

help: ## List the tasks
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | expand -t 14
setup: ## Install locked dependencies and the embedded PostgreSQL
	uv sync --frozen --extra embedded
demo: ## Build the small demo database, models and report
	$(RUN) pricepilot demo
full: ## Rebuild everything at full scale (1,000 products)
	PRICEPILOT_SCALE=full $(RUN) pricepilot demo --force
run: ## Start the dashboard and the API
	$(RUN) python scripts/run_local.py
train: ## Estimate elasticities and train forecasting models
	$(RUN) pricepilot train
optimize: ## Generate price recommendations
	$(RUN) pricepilot optimize
evaluate: ## Score against the hidden truth and simulate strategies
	$(RUN) pricepilot evaluate
report: ## Write the two-page executive PDF
	$(RUN) pricepilot report
snapshot: ## Export the read-only extract for the hosted demo
	$(RUN) pricepilot snapshot
test: ## Run every test with coverage
	$(RUN) pytest --cov --cov-report=term-missing
lint: ## Check style and formatting
	$(RUN) ruff check .
	$(RUN) ruff format --check .
format: ## Fix style and formatting
	$(RUN) ruff check --fix .
	$(RUN) ruff format .
screenshots: ## Retake the README screenshots (dashboard must be running)
	$(RUN) python scripts/screenshots.py
docker: ## Build and start everything in Docker
	docker compose up --build
clean: ## Delete generated data, models and the embedded database
	rm -rf data artifacts .pgdata
