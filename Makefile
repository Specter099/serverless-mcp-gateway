SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
VENV := .venv
PY := $(VENV)/bin/python
CDK := npx --yes aws-cdk@2
# Credential-free synth: dummy account/region unless the caller sets real ones.
SYNTH_ENV := CDK_DEFAULT_ACCOUNT=$${CDK_DEFAULT_ACCOUNT:-123456789012} CDK_DEFAULT_REGION=$${CDK_DEFAULT_REGION:-us-east-1}
LINT_PATHS := app.py infra runtime scripts servers templates tests

.PHONY: help setup lock build lint audit test synth diff deploy destroy run new-server smoke clean

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Create .venv and install the hash-pinned dev lock
	python3 -m venv $(VENV)
	$(PY) -m pip install --quiet --disable-pip-version-check --require-hashes -r requirements/dev.lock

lock: ## Re-resolve requirements/*.lock from requirements/*.in (with hashes)
	$(VENV)/bin/pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url \
		-o requirements/runtime.lock requirements/runtime.in
	$(VENV)/bin/pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url \
		-o requirements/dev.lock requirements/dev.in

build: ## Build the Lambda layer (linux/aarch64, cp313) and function assets into build/
	$(PY) scripts/build.py

lint: ## ruff (lint + format check) and bandit
	$(VENV)/bin/ruff check $(LINT_PATHS)
	$(VENV)/bin/ruff format --check $(LINT_PATHS)
	$(VENV)/bin/bandit -q -c pyproject.toml -r app.py infra runtime scripts servers

audit: ## pip-audit both lockfiles (needs network)
	$(VENV)/bin/pip-audit --progress-spinner off --require-hashes --disable-pip -r requirements/runtime.lock
	$(VENV)/bin/pip-audit --progress-spinner off --require-hashes --disable-pip -r requirements/dev.lock

test: ## Unit, protocol and CDK assertion tests (no Docker, no AWS credentials)
	$(PY) -m pytest -q

synth: build ## Synthesize both stacks with placeholder config
	source $(VENV)/bin/activate && $(SYNTH_ENV) $(CDK) synth --quiet

diff: build ## cdk diff against the deployed stacks (needs AWS credentials)
	source $(VENV)/bin/activate && $(CDK) diff --all

deploy: build ## Deploy both stacks (needs AWS credentials; run `cdk bootstrap` once first)
	source $(VENV)/bin/activate && $(CDK) deploy --all --require-approval broadening

destroy: ## Destroy both stacks (the user pool and KMS key are retained)
	source $(VENV)/bin/activate && $(CDK) destroy --all

run: ## Run one server locally with auth off on 127.0.0.1:8000: make run SERVER=example
	@test -n "$(SERVER)" || { echo "usage: make run SERVER=<name>"; exit 2; }
	PYTHONPATH=runtime $(PY) -m mcp_gateway.local servers/$(SERVER)

new-server: ## Scaffold servers/<name> from the template: make new-server NAME=<name>
	@test -n "$(NAME)" || { echo "usage: make new-server NAME=<name>"; exit 2; }
	$(PY) scripts/new_server.py "$(NAME)"

clean: ## Remove build output and caches
	rm -rf build cdk.out .pytest_cache .ruff_cache
