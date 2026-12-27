PYTHON ?= python3.11
VENV ?= .venv

.PHONY: setup test run check-model samples demo-all submission level2-ui level2-cli

setup:
	@command -v $(PYTHON) >/dev/null 2>&1 || { \
		echo "ERROR: $(PYTHON) not found. Install Python 3.11+ or run 'make setup PYTHON=python3.12'."; \
		exit 1; \
	}
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements.lock
	$(VENV)/bin/pip install -c requirements.lock --no-deps -e .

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
	$(VENV)/bin/python -m agent.level2_server

level2-cli:
	$(VENV)/bin/python -m agent.level2_cli list

submission:
	$(VENV)/bin/python -m agent.schema_doc
	$(VENV)/bin/python -m agent.usage_declaration outputs/runs --out docs/USAGE_DECLARATION.md
	$(VENV)/bin/python -m agent.build_submission --out submission
	sh deliverables/finalize_submission.sh
