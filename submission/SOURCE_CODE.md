# Source Code

- **Public repository:** https://github.com/hayas1815/incident-agent
- **Team:** Team EiGen — Karthika I, Keerthanadevi Murugan, Deepan Ananda Kumar A, Hayagreevan K
- **Hackathon:** IITM FedEx SMART Center Hackathon — SHAASTRA 2027 Self-Healing Platform

The downloadable `deliverables/Team_EiGen_Final_Submission.zip` contains a cleaned source archive under `Source_Code_Reference/incident-agent-source.zip` (no nested submission ZIP or demo video). The GitHub repository is the authoritative source.

## Quick start

```sh
make setup
make test
make check-model
make samples
make run INCIDENT=outputs/incidents/sql_error_dev
make demo-all
```

The project targets Python 3.11/3.12. The complete suite was not re-verified in the Windows/Python 3.10 packaging environment because approval handling imports Unix-only `fcntl`; the focused scorer/field-guard tests passed there.

The default model is local Ollama (`config/llm.yaml`, `qwen3.5:4b`). Any OpenAI-compatible endpoint must be explicitly configured. API keys are read from environment variables. Investigations use read-only tools and stop at `approval_gate.decision = PENDING`.
