#!/usr/bin/env python3
"""Render docs/DESIGN_DOC.md to the 3-page docs/Technical_Design_Document.pdf."""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "DESIGN_DOC.md"
PDF = ROOT / "docs" / "Technical_Design_Document.pdf"
CHROME = os.environ.get("CHROME_PATH") or next(
    (
        candidate
        for candidate in (
            shutil.which("chrome"),
            shutil.which("chrome.exe"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        )
        if candidate and Path(candidate).is_file()
    ),
    None,
)
if CHROME is None:
    raise SystemExit("ERROR: Chrome/Edge not found; set CHROME_PATH")
W, H = 794, 1123


def inline(text: str) -> str:
    out = html.escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return out


def table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def md_to_html(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    i = 0
    in_code = False
    code_buf: list[str] = []
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            if in_code:
                out.append("<pre>" + html.escape("\n".join(code_buf)) + "</pre>")
                code_buf, in_code = [], False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            header = table_cells(stripped)
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(table_cells(lines[i]))
                i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(c)}</th>" for c in header) + "</tr></thead><tbody>")
            for row in rows:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>")
            out.append("</tbody></table>")
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if stripped.startswith(("- ", "* ")):
            items: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(("- ", "* ")):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            out.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in items) + "</ul>")
            continue
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            out.append("<ol>" + "".join(f"<li>{inline(x)}</li>" for x in items) + "</ol>")
            continue
        para = [stripped]
        i += 1
        while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith(("#", "- ", "* ", "|", "```")):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + inline(" ".join(para)) + "</p>")
    return "\n".join(out)


def main() -> None:
    body = md_to_html(SRC.read_text(encoding="utf-8"))
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 13mm 14mm 12mm 14mm; }}
html, body {{ margin:0; padding:0; }}
body {{ font-family: -apple-system, 'Helvetica Neue', Arial, sans-serif; color:#1c1730; font-size:10.2px; line-height:1.34; }}
h1 {{ font-size:19px; color:#4D148C; margin:0 0 3px; }}
h1 + p {{ color:#5c5670; font-size:9.2px; margin:0 0 8px; }}
h2 {{ font-size:12.2px; color:#4D148C; margin:9px 0 3px; border-bottom:1.2px solid #FF6600; padding-bottom:1px; }}
h3 {{ font-size:10.8px; color:#4D148C; margin:6px 0 2px; }}
p {{ margin:3px 0; }}
ul, ol {{ margin:3px 0 4px 15px; padding:0; }}
li {{ margin:1.5px 0; }}
code {{ font-family: 'SF Mono', Menlo, monospace; font-size:8.6px; background:#f4f1fa; padding:0 2px; border-radius:2px; }}
pre {{ font-family: 'SF Mono', Menlo, monospace; font-size:8.2px; line-height:1.3; background:#f4f1fa; border-left:2px solid #4D148C; padding:6px 8px; margin:5px 0; white-space:pre-wrap; }}
table {{ border-collapse:collapse; width:100%; margin:4px 0 5px; font-size:8.9px; line-height:1.3; }}
th {{ background:#4D148C; color:#fff; text-align:left; padding:3px 5px; }}
td {{ border:1px solid #d9cdea; padding:3px 5px; vertical-align:top; }}
strong {{ color:#241a3a; }}
</style></head><body>{body}</body></html>"""
    work = Path(tempfile.mkdtemp(prefix="design_pdf_"))
    html_path = work / "design.html"
    html_path.write_text(doc, encoding="utf-8")
    subprocess.run(
        [
            CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
            f"--print-to-pdf={PDF}", html_path.as_uri(),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print(f"Wrote {PDF} ({PDF.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
