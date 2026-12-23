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
	@if [ -z "$(INCIDENT)" ]; then \
		echo "Usage: make run INCIDENT=<bundle_dir>"; \
		exit 1; \
	fi
	$(VENV)/bin/python -m agent.run "$(INCIDENT)"
