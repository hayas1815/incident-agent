PYTHON ?= python3.11
VENV ?= .venv

.PHONY: setup test run check-model

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install -e ".[dev]"

test:
	$(VENV)/bin/pytest

check-model:
	$(VENV)/bin/python -m llm.check_local

run:
	@echo "incident-agent: no full pipeline entrypoint yet (check model with: make check-model)"
