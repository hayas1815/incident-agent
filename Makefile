PYTHON ?= python3.11
VENV ?= .venv

.PHONY: setup test run

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install -e ".[dev]"

test:
	$(VENV)/bin/pytest

run:
	@echo "incident-agent: no runnable entrypoint yet"
