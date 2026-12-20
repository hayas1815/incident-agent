# Third-Party Licenses and Attribution

Track all open-source libraries, models, and external assets used by this project (per `docs/RULES.MD` rule 9).

Version and license values below are read directly from `importlib.metadata` for the installed environment.

| Package | Version | License | Purpose | Notes |
| --- | --- | --- | --- | --- |
| pydantic | 2.14.4 | MIT | Data validation and schema enforcement | From `License` metadata |
| sqlglot | 30.41.0 | MIT | Read-only SQL AST parsing and validation | From `License` metadata |
| networkx | 3.6.1 | BSD-3-Clause | Dependency and evidence graph utilities | From `License` metadata |
| jinja2 | 3.1.6 | License :: OSI Approved :: BSD License | Approval package rendering templates | From `Classifier` metadata (`License` / `License-Expression` unset) |
| PyYAML | 6.0.5 | MIT | Safe YAML config parsing (`safe_load` only) | Added to `pyproject.toml`; used with yaml.safe_load only |

## Transitive and development dependencies

Versions and licences are read from `importlib.metadata` of the installed environment.

| Package | Version | License |
| --- | --- | --- |
| annotated-types | 0.8.0 | MIT |
| iniconfig | 2.3.1 | MIT |
| Jinja2 | 3.1.6 | BSD License |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| networkx | 3.6.1 | BSD-3-Clause |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pip | 26.2.2 | MIT |
| pluggy | 1.7.0 | MIT |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.2.0 | MIT |
| PyYAML | 6.0.5 | MIT |
| setuptools | 84.2.1 | MIT |
| sqlglot | 30.41.0 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 | IANA time-zone database for the opt-in manifest timezone hint | From installed metadata |