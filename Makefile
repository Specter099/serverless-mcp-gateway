SHELL := /bin/bash
VENV := .venv
ACTIVATE := source $(VENV)/bin/activate
CDK := npx --yes aws-cdk@2

.PHONY: setup lint test synth diff deploy destroy

setup: ## Create .venv and install dependencies
	python3 -m venv $(VENV)
	$(ACTIVATE) && pip install -r requirements-dev.txt

lint:
	$(ACTIVATE) && ruff check . && ruff format --check .

test:
	$(ACTIVATE) && python -m pytest -q

synth:
	$(ACTIVATE) && $(CDK) synth --quiet

diff:
	$(ACTIVATE) && $(CDK) diff --all

# First time in an account/region: run `$(CDK) bootstrap` once.
deploy:
	$(ACTIVATE) && $(CDK) deploy --all --require-approval broadening

destroy:
	$(ACTIVATE) && $(CDK) destroy --all
