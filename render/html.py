"""Plain, self-contained HTML renderer for ``agent.schemas.Package`` (Step 11).

All evidence, signal, and model strings are treated as untrusted data and
escaped via Jinja2 autoescaping. No JavaScript, no external resources, and no
``|safe`` filter anywhere.

Usage:
    python -m render.html <package.json>
"""

from __future__ import annotations

import argparse
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from agent.schemas import Package
from graph.timeline import ordering_caveats

_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def _build_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_TEMPLATE_DIR)),
        autoescape=select_autoescape(
            enabled_extensions=("html", "htm", "j2", "xml"),
            default_for_string=True,
            default=True,
        ),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_package_html(package: Package) -> str:
    """Render a validated ``Package`` to plain, autoescaped, self-contained HTML."""
    env = _build_env()
    template = env.get_template("package.html.j2")

    evidence_ids = {ev.id for ev in package.investigation.evidence}
    flagged_ids = {
        flag.evidence_id
        for flag in package.security.injection_flags
        if flag.evidence_id in evidence_ids
    }
    caveats = ordering_caveats(package.investigation.evidence)

    # Match each causal link to a verified claim quote citing any shared evidence ID.
    link_quotes: list[str] = []
    for link in package.investigation.causal_links:
        link_ev = set(link.evidence_ids)
        quote = ""
        for claim in package.diagnosis.claims:
            if claim.quote and link_ev.intersection(claim.evidence_ids):
                quote = claim.quote
                break
        link_quotes.append(quote)

    rubric_lines = [
        part.strip()
        for part in package.diagnosis.confidence.rationale.split(";")
        if part.strip()
    ]
    confidence_one_line = (
        rubric_lines[0] + "; " + rubric_lines[-1]
        if len(rubric_lines) >= 2
        else package.diagnosis.confidence.rationale
    )

    comp = (package.incident.first_affected_component or "").strip().lower()
    component_verified = bool(
        comp and comp != "unknown" and "unverified" not in comp
    )

    return template.render(
        pkg=package,
        evidence_ids=evidence_ids,
        flagged_ids=flagged_ids,
        ordering_caveats=caveats,
        link_quotes=link_quotes,
        rubric_lines=rubric_lines,
        confidence_one_line=confidence_one_line,
        component_verified=component_verified,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a package.json file to plain, self-contained package.html."
    )
    parser.add_argument("package_json", type=Path, help="Path to package.json")
    args = parser.parse_args(argv)

    if not args.package_json.is_file():
        print(f"ERROR: file not found: {args.package_json}")
        return 1

    raw = args.package_json.read_text(encoding="utf-8")
    pkg = Package.model_validate_json(raw)
    html = render_package_html(pkg)
    out_path = args.package_json.with_name("package.html")
    out_path.write_text(html, encoding="utf-8")
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
