"""Content-sniffing read-only adapters."""

from adapters.base import AdapterRegistry
from adapters.config_adapter import ConfigAdapter
from adapters.csv_adapter import CsvAdapter
from adapters.git_adapter import GitAdapter
from adapters.json_adapter import JsonAdapter
from adapters.log_adapter import LogAdapter
from adapters.text_adapter import TextAdapter


def default_registry(
    *,
    default_year: int = 2026,
    default_timezone: str | None = None,
) -> AdapterRegistry:
    """Return the default deterministic ``AdapterRegistry``."""
    return AdapterRegistry(
        [
            GitAdapter(),
            JsonAdapter(default_year=default_year, default_timezone=default_timezone),
            ConfigAdapter(),
            CsvAdapter(),
            LogAdapter(default_year=default_year, default_timezone=default_timezone),
            TextAdapter(),
        ]
    )


__all__ = ["AdapterRegistry", "default_registry"]
