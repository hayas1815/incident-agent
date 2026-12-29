# Source Code

- **GitHub repository:** https://github.com/hayas1815/incident-agent (public)
- **Team:** Team EiGen — Karthika I, Keerthanadevi Murugan, Deepan Ananda Kumar A, Hayagreevan K
- **Hackathon:** IITM FedEx SMART Center Hackathon — SHAASTRA 2027 Self-Healing Platform (Level 1 + Level 2 submission)

A downloadable archive of the repository (`incident-agent-source.zip`) is also included in this folder.

## Quick start

```sh
make setup          # create .venv and install dependencies (Python 3.11+)
make test           # run the automated test suite
make check-model    # verify local Ollama model (qwen3.5:4b)
make samples        # regenerate 13 synthetic incident bundles into outputs/incidents/
make run INCIDENT=outputs/incidents/sql_error_dev
make demo-all       # run all 13 bundles -> outputs/runs/<name>/
make submission     # rebuild submission/ (samples zip, generated outputs, docs)
```

The default model is local Ollama (`config/llm.yaml`, `qwen3.5:4b`). Any OpenAI-compatible endpoint can be
configured there; API keys are read from environment variables only. Investigation is read-only and every
run stops at `approval_gate.decision = "PENDING"`.
