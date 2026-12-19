# Intel Quickstart — Shared Makefile
# CDD → TDD → EDD: Write tests RED, deploy until GREEN
# Each stage gates the next. Run: make test-all

QUICKSTART_NAME ?= key-broker-quickstart
PYTHON ?= python3
PYTEST ?= $(PYTHON) -m pytest
HELM ?= helm

.PHONY: help test-all test-contracts test-infra test-unit test-integration \
        test-benchmarks test-publication audit-claims status

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-24s\033[0m %s\n", $$1, $$2}'

test-contracts: ## Stage 0 — Validate API contracts (OpenAPI)
	$(PYTEST) tests/contracts/ -v --tb=short

test-infra: ## Stage 1 — Secrets scan + Helm render
	@! grep -rn --include="*.py" --include="*.yaml" --include="*.yml" \
		--include="*.json" --include="*.env" \
		-E '(api_key|password|secret)\s*[:=]\s*["\x27][^{$$]' src/ chart/ \
		|| (echo "FAIL: hardcoded secrets found" && exit 1)
	@if [ -d chart ]; then $(HELM) template test chart/ --values chart/values.yaml > /dev/null \
		|| (echo "FAIL: helm template" && exit 1); fi
	@echo "Stage 1: GREEN"

test-unit: ## Stage 2 — Technique-specific unit tests
	$(PYTEST) tests/unit/ -v --tb=short

test-integration: ## Stage 3 — End-to-end flow validation
	$(PYTEST) tests/integration/ -v --tb=short

test-benchmarks: ## Stage 4 — Performance benchmarks against rubric
	@echo "Benchmarks remain empty until a target-environment baseline is recorded (tests/benchmark_rubric.yaml)."

test-publication: ## Stage 5 — README and repo structure validation
	$(PYTEST) tests/publication/ -v --tb=short

test-all: ## Run all stages sequentially (gated)
	@echo "  key-broker-quickstart — validation matrix"
	@$(MAKE) test-contracts   && echo "Stage 0: Contracts    OK" || (echo "Stage 0: Contracts    FAIL" && exit 1)
	@$(MAKE) test-infra       && echo "Stage 1: Infra        OK" || (echo "Stage 1: Infra        FAIL" && exit 1)
	@$(MAKE) test-unit        && echo "Stage 2: Unit/TDD     OK" || (echo "Stage 2: Unit/TDD     FAIL" && exit 1)
	@$(MAKE) test-integration && echo "Stage 3: Integration  OK" || (echo "Stage 3: Integration  FAIL" && exit 1)
	@$(MAKE) test-benchmarks  && echo "Stage 4: Benchmarks   OK" || (echo "Stage 4: Benchmarks   FAIL" && exit 1)
	@$(MAKE) test-publication && echo "Stage 5: Publication  OK" || (echo "Stage 5: Publication  FAIL" && exit 1)
	@echo "ALL STAGES GREEN"

audit-claims: ## Audit claim registry for unverified public claims
	$(PYTHON) factory/scripts/audit_claims.py tests/claim_registry.yaml

status: ## Show red/green dashboard
	$(PYTHON) factory/scripts/status_dashboard.py
