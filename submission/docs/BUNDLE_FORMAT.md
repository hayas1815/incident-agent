# Bundle Format Specification

> **Important:** This document describes **our** synthetic and test bundle layout.
> The hackathon organizers' real incident bundle format is unknown, and the
> loader (`agent/bundle.py`) does **not** depend on any specific folder layout.

## Optional Directory Hints

Folder names are **hints only**. Adapters sniff file contents (JSON, JSONL, CSV,
YAML/INI/`.env`, logs, git log/show, plain text) regardless of folder or extension.

| Path | Purpose (hint only) |
| --- | --- |
| `manifest.json` | Optional metadata. Untrusted data; loader reads **only** `"timezone"` (validated as `UTC`, `±HH:MM`, or IANA-style name) and returns it as a hint parameter without applying it silently. |
| `signal.json` or `alerts/*.json` | Triggering alert(s) or ticket(s), normalized tolerantly into `Signal` objects with deterministic IDs (`S-001`, `S-002`, ...) and sanitized via `safety.pipeline.sanitize_signal`. |
| `logs/` | Application, worker, or pipeline logs. |
| `configs/` | YAML, INI, `.env`, or JSON configuration files. |
| `metadata/` | Run metadata, lineage, schema snapshots. |
| `changes/` | Deploy/config change records. |
| `audit/` | Audit logs (e.g., nested JSON events). |
| `git/` | Local git repository directory (`.git/` is recorded in `Inventory.git_repos` and not descended into; inspect via `GitReadOnlySource`). |
| `data/` | CSV, JSONL, or SQLite files (`.sqlite`/`.db` are recorded as `parsed=False` for `SqliteReadOnlySource`). |
| `past_incidents/` | Optional prior incident summaries. |

## Safety & Inventory Rules

- **Inventory is NOT evidence:** `load_bundle()` runs strictly through its own
  `ReadOnlyBroker` instance and creates **zero** `EvidenceLedger` entries.
  `parsed=True` means **an adapter will be used** for that file, not that its
  contents are guaranteed to be valid.
- **Repository isolation (`agent/bundle_guard.py`):** `check_bundle_root()`
  refuses a bundle root that equals `repo_root` or contains
  `<repo_root>/tests/expected` (or lies inside it). Bundles under
  `tests/incidents/<name>/` are allowed.
- **Escaping symlinks:** `make_bundle_source()` enables
  `mark_escaping_symlinks=True` on `FileReadOnlySource`. Escaping symlinks are
  recorded as `parsed=False` with reason `"escaping symlink: not followed"`
  rather than rejecting the entire bundle.
- **Special entries & caps:**
  - `.git/` directories are recorded once (`"git repository (use git source)"`)
    and added to `Inventory.git_repos`.
  - `.sqlite`, `.sqlite3`, and `.db` files are recorded as `parsed=False`
    (`"sqlite database: query via SQL source"`).
  - Unsupported binary/office formats (e.g., `.xlsx`, `.pdf`, `.zip`) and
    binary payloads are recorded as `parsed=False` with a clear reason.
  - `max_entries` (default `5000`) and `max_depth` (default `16`) cap traversal
    and record an error when hit.
