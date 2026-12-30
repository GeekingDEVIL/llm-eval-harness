.DEFAULT_GOAL := help
PY ?= .venv/bin/python
PROMPTFOO ?= npx -y promptfoo@0.128.0
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1 PROMPTFOO_DISABLE_SHARING=1

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

venv: ## create .venv and install the package with dev extras
	python3 -m venv .venv && .venv/bin/pip install -q -e '.[dev]'

lint: ## ruff + format check
	$(PY) -m ruff check src tests scripts promptfoo
	$(PY) -m ruff format --check src tests scripts promptfoo

typecheck: ## mypy strict
	$(PY) -m mypy

test: ## unit and e2e tests with coverage (fails under 90%)
	$(PY) -m pytest -q --cov=evalharness --cov-report=term-missing --cov-report=xml

cases: ## validate and count the cases
	$(PY) -m evalharness.cli cases

smoke: ## oracle must pass everything, null baseline nothing
	$(PY) -m evalharness.cli smoke --out results/smoke

run-fake: ## offline run of the good persona -> results/good
	$(PY) -m evalharness.cli run --provider fake:good --out results/good

run-regressed: ## offline run of the regressed persona -> results/regressed
	$(PY) -m evalharness.cli run --provider fake:regressed --out results/regressed

gate: ## gate results/good against the committed baseline
	$(PY) -m evalharness.cli gate --candidate results/good --baseline baselines/fake-good.json

gate-regressed: ## gate the regressed run: passes only if the gate exits 3
	@$(PY) -m evalharness.cli gate --candidate results/regressed --baseline baselines/fake-good.json; \
	code=$$?; test $$code -eq 3 && echo "gate failed as expected (exit 3)" || { echo "expected exit 3, got $$code"; exit 1; }

run-live: ## real model (needs ANTHROPIC_API_KEY or `ant auth login`); MODEL=claude-opus-5-6
	$(PY) -m evalharness.cli run --provider anthropic --model $(or $(MODEL),claude-opus-5-6) --out results/live-$(or $(MODEL),claude-opus-5-6)

promptfoo-config: ## regenerate promptfoo/promptfooconfig.yaml from the cases
	$(PY) scripts/export_promptfoo.py

promptfoo: promptfoo-config ## run promptfoo offline against the good persona
	cd promptfoo && PROMPTFOO_PYTHON=$(abspath $(PY)) $(PROMPTFOO) eval -c promptfooconfig.yaml --no-cache --no-progress-bar -o output/results.json

site: run-fake run-regressed ## build the Pages site (report + gate) into site/
	-$(PY) -m evalharness.cli gate --candidate results/good --baseline baselines/fake-good.json
	-$(PY) -m evalharness.cli gate --candidate results/regressed --baseline baselines/fake-good.json
	$(PY) scripts/build_site.py

check: lint typecheck test cases smoke run-fake run-regressed gate ## everything CI runs offline, in one go
	@echo "--- regressed persona must fail the gate with exit 3"
	@$(PY) -m evalharness.cli gate --candidate results/regressed --baseline baselines/fake-good.json >/dev/null; \
	code=$$?; test $$code -eq 3 && echo "gate failed as expected (exit 3)" || { echo "expected exit 3, got $$code"; exit 1; }

docker-build: ## build the image
	docker build -t llm-eval-harness .

docker-check: docker-build ## run the offline check inside the image
	docker run --rm llm-eval-harness

clean: ## remove generated files
	rm -rf results site promptfoo/output promptfoo/.promptfoo .pytest_cache .mypy_cache .ruff_cache coverage.xml .coverage

.PHONY: help venv lint typecheck test cases smoke run-fake run-regressed gate gate-regressed run-live promptfoo-config promptfoo site check docker-build docker-check clean
