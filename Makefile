.PHONY: install dev test eval lint run-cli run-web tf-init tf-validate tf-plan clean

PYTHON ?= python3

install:
	pip install -e .

dev:
	pip install -e ".[dev]"

test:
	pytest tests/

eval:
	$(PYTHON) -m eval.run_eval_harness

adk-eval:
	adk eval trialmatch_ops eval/golden_dataset.evalset.json --config_file_path eval/eval_config.json

lint:
	ruff check trialmatch_ops eval tests

run-cli:
	$(PYTHON) -m trialmatch_ops.main

run-web:
	adk web .

# Agent Starter Pack scaffolding reference (documented in README.md)
# uvx agent-starter-pack enhance . --adk -d agent_engine

tf-init:
	cd terraform && terraform init -backend=false

tf-validate:
	cd terraform && terraform fmt -check -recursive && terraform validate

tf-plan:
	cd terraform && terraform plan

clean:
	rm -rf .pytest_cache .ruff_cache __pycache__ *.db
