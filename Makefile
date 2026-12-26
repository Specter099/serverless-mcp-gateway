SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
VENV := .venv
PY := $(VENV)/bin/python
# Pinned: `aws-cdk@2` lets npx reuse an older global CLI, which cannot read the
# cloud assembly aws-cdk-lib writes. Bump with aws-cdk-lib.
CDK_CLI_VERSION := 2.1149.0
CDK := npx --yes aws-cdk@$(CDK_CLI_VERSION)
# Optional deployment config outside the repo: make deploy CONFIG=~/.config/x.toml
CDK_CONFIG := $(if $(CONFIG),-c config=$(CONFIG),)
# Credential-free synth: dummy account/region unless the caller sets real ones.
SYNTH_ENV := CDK_DEFAULT_ACCOUNT=$${CDK_DEFAULT_ACCOUNT:-123456789012} CDK_DEFAULT_REGION=$${CDK_DEFAULT_REGION:-us-east-1}
LINT_PATHS := app.py mcp_gateway_cdk runtime scripts servers templates tests

.PHONY: help setup lock build lint audit test synth bootstrap diff deploy destroy run new-server clean

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Create .venv and install the hash-pinned dev lock
	python3 -m venv $(VENV)
	$(PY) -m pip install --quiet --disable-pip-version-check --require-hashes -r requirements/dev.txt

lock: ## Re-resolve requirements/*.txt lockfiles from requirements/*.in (with hashes)
	$(VENV)/bin/pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url \
		-o requirements/runtime.txt requirements/runtime.in
	$(VENV)/bin/pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url \
		-o requirements/dev.txt requirements/dev.in

build: ## Build the Lambda layer (linux/aarch64, cp313) and function assets into build/
	$(PY) scripts/build.py

lint: ## ruff (lint + format check) and bandit
	$(VENV)/bin/ruff check $(LINT_PATHS)
	$(VENV)/bin/ruff format --check $(LINT_PATHS)
	$(VENV)/bin/bandit -q -c pyproject.toml -r app.py mcp_gateway_cdk runtime scripts servers

audit: ## pip-audit both lockfiles (needs network)
	$(VENV)/bin/pip-audit --progress-spinner off --require-hashes --disable-pip -r requirements/runtime.txt
	$(VENV)/bin/pip-audit --progress-spinner off --require-hashes --disable-pip -r requirements/dev.txt

test: ## Unit, protocol and CDK assertion tests (no Docker, no AWS credentials)
	$(PY) -m pytest -q

synth: build ## Synthesize both stacks with placeholder config
	source $(VENV)/bin/activate && $(SYNTH_ENV) $(CDK) synth --quiet $(CDK_CONFIG)

bootstrap: build ## One-time CDK bootstrap of the target account/region (needs AWS credentials)
	source $(VENV)/bin/activate && $(CDK) bootstrap $(CDK_CONFIG)

diff: build ## cdk diff against the deployed stacks (needs AWS credentials)
	source $(VENV)/bin/activate && $(CDK) diff --all $(CDK_CONFIG)

deploy: build ## Deploy both stacks (needs AWS credentials; run `cdk bootstrap` once first)
	source $(VENV)/bin/activate && $(CDK) deploy --all --require-approval broadening $(CDK_CONFIG)

destroy: build ## Destroy both stacks (the user pool and KMS key are retained)
	source $(VENV)/bin/activate && $(CDK) destroy --all $(CDK_CONFIG)

run: ## Run one server locally with auth off on 127.0.0.1:8000: make run SERVER=example
	@test -n "$(SERVER)" || { echo "usage: make run SERVER=<name>"; exit 2; }
	PYTHONPATH=runtime $(PY) -m mcp_gateway.local servers/$(SERVER)

new-server: ## Scaffold servers/<name> from the template: make new-server NAME=<name>
	@test -n "$(NAME)" || { echo "usage: make new-server NAME=<name>"; exit 2; }
	$(PY) scripts/new_server.py "$(NAME)"

clean: ## Remove build output and caches
	rm -rf build cdk.out .pytest_cache .ruff_cache
