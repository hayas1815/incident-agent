"""Configuration adapter for YAML (safe_load only), INI, and .env files."""

from __future__ import annotations

import configparser
import re
from typing import Any

from adapters.base import EvidenceDraft, is_binary_text
from broker.sources import RetrievalResult

_YAML_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*\s*:")
_ENV_LINE_RE = re.compile(r"^(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*")
_INI_SECTION_RE = re.compile(r"^\s*\[[A-Za-z0-9_.-]+\]\s*$")
_YAML_ANCHOR_ALIAS_RE = re.compile(r"(?:^|[\s:,\[\]{}])([&*][A-Za-z_][A-Za-z0-9_-]*)")


def _has_yaml_alias_or_anchor(text: str) -> bool:
    for line in text.splitlines():
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        # Remove inline comments naively only when preceded by whitespace.
        code = re.split(r"\s+#", stripped, maxsplit=1)[0]
        # Strip quoted strings so '&' or '*' inside quotes do not trigger falsely.
        code = re.sub(r'"(?:\\.|[^"\\])*"', "", code)
        code = re.sub(r"'(?:''|[^'])*'", "", code)
        if _YAML_ANCHOR_ALIAS_RE.search(code):
            return True
    return False


class ConfigAdapter:
    """Parses YAML (no aliases/anchors, safe_load only), INI, and .env configs."""

    name = "config"

    def score(self, reference: str, text: str) -> float:
        if not text or is_binary_text(text):
            return 0.0
        base = reference.lower().split("[")[0].strip()
        if base.endswith((".yaml", ".yml", ".ini", ".cfg", ".conf", ".env")):
            return 0.9
        lines = [line.strip() for line in text.splitlines()[:30] if line.strip() and not line.strip().startswith("#")]
        if not lines:
            return 0.0
        if any(_INI_SECTION_RE.match(line) for line in lines):
            return 0.75
        env_hits = sum(1 for line in lines if _ENV_LINE_RE.match(line))
        if env_hits >= 2 and env_hits / len(lines) >= 0.6:
            return 0.75
        yaml_hits = sum(1 for line in lines if _YAML_KEY_RE.match(line))
        if yaml_hits >= 2 and yaml_hits / len(lines) >= 0.6:
            return 0.7
        return 0.0

    def _fallback(self, result: RetrievalResult, reason: str) -> list[EvidenceDraft]:
        return [
            EvidenceDraft(
                source=result.source_name,
                kind="text_chunk",
                content=result.content,
                timestamp=None,
                reference=result.reference,
                metadata={"fallback_reason": reason},
            )
        ]

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        text = result.content
        if not text.strip():
            return []

        base = result.reference.lower().split("[")[0].strip()
        non_empty = [
            line.strip()
            for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

        # 1. INI
        if base.endswith((".ini", ".cfg")) or any(_INI_SECTION_RE.match(line) for line in non_empty[:20]):
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read_string(text)
            except (configparser.Error, RecursionError) as exc:
                return self._fallback(result, f"ini_parse_error:{type(exc).__name__}")
            return [
                EvidenceDraft(
                    source=result.source_name,
                    kind="config",
                    content=text,
                    timestamp=None,
                    reference=result.reference,
                    metadata={"format": "ini", "top_level_keys": sorted(parser.sections())},
                )
            ]

        # 2. .env style key=value
        if base.endswith(".env") or (
            non_empty
            and sum(1 for line in non_empty if _ENV_LINE_RE.match(line)) / len(non_empty) >= 0.6
        ):
            keys: list[str] = []
            for line in non_empty:
                if "=" in line:
                    raw_key = line.split("=", 1)[0].strip()
                    if raw_key.startswith("export "):
                        raw_key = raw_key[7:].strip()
                    if raw_key and raw_key not in keys:
                        keys.append(raw_key)
            return [
                EvidenceDraft(
                    source=result.source_name,
                    kind="config",
                    content=text,
                    timestamp=None,
                    reference=result.reference,
                    metadata={"format": "env", "top_level_keys": sorted(keys)},
                )
            ]

        # 3. YAML (reject aliases/anchors before safe_load; never yaml.load).
        if _has_yaml_alias_or_anchor(text):
            return self._fallback(result, "yaml_aliases_or_anchors_rejected")

        try:
            import yaml
        except ImportError:
            return self._fallback(result, "pyyaml_not_installed")

        try:
            doc: Any = yaml.safe_load(text)
        except RecursionError:
            return self._fallback(result, "yaml_recursion_error")
        except yaml.YAMLError as exc:
            return self._fallback(result, f"yaml_parse_error:{type(exc).__name__}")

        top_keys = sorted(str(k) for k in doc.keys()) if isinstance(doc, dict) else []
        return [
            EvidenceDraft(
                source=result.source_name,
                kind="config",
                content=text,
                timestamp=None,
                reference=result.reference,
                metadata={"format": "yaml", "top_level_keys": top_keys},
            )
        ]
