#!/usr/bin/env python3
"""Render a readable PDF companion from the final PPTX (via HTML + Chrome print-to-PDF)."""
from __future__ import annotations

import html
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/private/var/folders/x9/gfz5m2v92nqbm00p8sxw8g840000gn/T/opencode/pptxlib")
from pptx import Presentation

ROOT = Path(__file__).resolve().parent.parent
PPTX = ROOT / "deliverables" / "Team_EiGen_Presentation.pptx"
PDF = ROOT / "deliverables" / "Team_EiGen_Presentation.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

prs = Presentation(PPTX)
slides_html = []
for idx, slide in enumerate(prs.slides, 1):
    chunks = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            txt = "\n".join(p.text for p in shape.text_frame.paragraphs if p.text.strip())
            if txt.strip():
                chunks.append(f"<div class='t'>{html.escape(txt)}</div>")
        elif shape.has_table:
            rows = []
            for r in shape.table.rows:
                rows.append("<tr>" + "".join(f"<td>{html.escape(c.text)}</td>" for c in r.cells) + "</tr>")
            chunks.append("<table>" + "".join(rows) + "</table>")
    body = "".join(chunks)
    slides_html.append(f"<section class='slide'><div class='num'>{idx} / {len(prs.slides)}</div>{body}</section>")

doc = f"""<!doctype html><html><head><meta charset='utf-8'><style>
@page {{ size: 13.333in 7.5in; margin: 0; }}
body {{ margin:0; font-family: -apple-system, 'Helvetica Neue', Arial, sans-serif; color:#1a1a2e; }}
.slide {{ width:13.333in; height:7.5in; box-sizing:border-box; padding:0.55in 0.7in 0.45in;
  page-break-after: always; overflow:hidden; position:relative; border-top:10px solid #FF6600; }}
.slide:last-child {{ page-break-after: auto; }}
.t {{ white-space: pre-wrap; margin:3px 0; font-size:15px; line-height:1.35; }}
.t:first-of-type {{ font-size:26px; font-weight:800; color:#4D148C; margin-bottom:8px; }}
.num {{ position:absolute; bottom:14px; right:22px; font-size:11px; color:#888; }}
table {{ border-collapse:collapse; margin:8px 0; width:100%; font-size:13px; }}
td {{ border:1px solid #c9bfe0; padding:4px 8px; }}
tr:first-child td {{ background:#4D148C; color:#fff; font-weight:700; }}
</style></head><body>{''.join(slides_html)}</body></html>"""

work = Path(tempfile.mkdtemp(prefix="prespdf_"))
f = work / "deck.html"
f.write_text(doc, encoding="utf-8")
import subprocess
subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                f"--print-to-pdf={PDF}", f.as_uri()], check=True, capture_output=True, text=True)
print(f"Wrote {PDF} ({PDF.stat().st_size/1024:.0f} KB)")
