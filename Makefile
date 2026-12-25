PYTHON ?= python3.11
VENV ?= .venv

.PHONY: setup test run check-model samples demo-all submission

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

samples:
	$(VENV)/bin/python -c "from pathlib import Path; from tests.incident_factory.cli import generate_scenario; from tests.incident_factory.scenarios import SCENARIOS; [generate_scenario(sid, output_dir=Path('outputs/incidents') / sid) for sid in sorted(SCENARIOS)]"

demo-all: samples
	@for dir in outputs/incidents/*; do \
		if [ -d "$$dir" ]; then \
			$(VENV)/bin/python -m agent.run "$$dir" || exit 1; \
		fi; \
	done

level2-ui:
	.venv/bin/python -m agent.level2_server

level2-cli:
	.venv/bin/python -m agent.level2_cli list

submission:
	$(VENV)/bin/python -m agent.schema_doc
	$(VENV)/bin/python -m agent.usage_declaration outputs/runs --out docs/USAGE_DECLARATION.md
	$(VENV)/bin/python -m agent.build_submission --out submission
