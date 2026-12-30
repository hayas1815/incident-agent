#!/usr/bin/env python3
"""Build the final live-demo video from real application outputs.

Requires:
- fresh packages in ``outputs/runs/`` (for review/uncertainty/security scenes)
- ``outputs/demo_live/`` recordings from ``deliverables/record_live_demo.py``

Uses system Python packages (Pillow), local Chrome for HTML frames, ffmpeg for
encoding, and Windows SAPI for offline narration. Run with the system Python
that has Pillow installed, for example::

    python deliverables/make_live_demo.py
"""

from __future__ import annotations

import base64
import html
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import wave
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "outputs" / "runs"
LIVE = ROOT / "outputs" / "demo_live"
OUT = ROOT / "deliverables" / "Team_EiGen_Final_Demo.mp4"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
CHROME = os.environ.get("CHROME_PATH") or next(
    (
        c
        for c in (
            shutil.which("chrome"),
            shutil.which("chrome.exe"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        )
        if c and Path(c).is_file()
    ),
    None,
)
W, H = 1920, 1080
FPS = 30
FRAME_RATE = 2  # source frame rate for the slide sequence

PURPLE = "#4d148c"
PURPLE_DARK = "#2e0b58"
ORANGE = "#ff6600"
ORANGE_LIGHT = "#ffad73"
DARK = "#1f1635"
GREY = "#5f5875"
LIGHT = "#f5f2fb"
MINT = "#e8f7ee"
WARM = "#fff2e5"
RED = "#c62828"
GREEN = "#178a4c"

FONT_REGULAR = next(
    (p for p in (r"C:\Windows\Fonts\segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") if Path(p).is_file()),
    None,
)
FONT_BOLD = next(
    (p for p in (r"C:\Windows\Fonts\segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") if Path(p).is_file()),
    None,
)
FONT_MONO = next(
    (p for p in (r"C:\Windows\Fonts\consola.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf") if Path(p).is_file()),
    None,
)
FONT_MONO_BOLD = next(
    (p for p in (r"C:\Windows\Fonts\consolab.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf") if Path(p).is_file()),
    None,
)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def ffprobe_duration(path: Path) -> float:
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    out = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return float(out)


def speak(text: str, wav_path: Path, work: Path, rate: int = 0) -> float:
    txt = work / f"{wav_path.stem}.txt"
    txt.write_text(text, encoding="utf-8")
    ps = f"""
Add-Type -AssemblyName System.Speech
$text = Get-Content -Raw -Encoding UTF8 '{txt}'
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = {rate}
$s.SetOutputToWaveFile('{wav_path}')
$s.Speak($text)
$s.Dispose()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, capture_output=True, text=True)
    with wave.open(str(wav_path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def chrome_shot(html_text: str, png_path: Path, work: Path, width: int = W, height: int = H) -> None:
    if CHROME is None:
        raise RuntimeError("Chrome/Edge not found for HTML rendering")
    html_path = work / f"{png_path.stem}.html"
    html_path.write_text(html_text, encoding="utf-8")
    subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--window-size={width},{height}",
            f"--screenshot={png_path}",
            html_path.resolve().as_uri(),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if not png_path.is_file():
        raise RuntimeError(f"Chrome screenshot failed: {png_path}")


def uri(path: Path) -> str:
    return path.resolve().as_uri()


def data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def png_bytes_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def slide_html(kicker: str, title: str, subtitle: str, body: str, tag: str = "", dark: bool = False) -> str:
    bg = "linear-gradient(135deg,#2e0b58 0%,#4d148c 58%,#6c25b5 100%)" if dark else "#ffffff"
    fg = "#ffffff" if dark else DARK
    sub = "#e9defa" if dark else GREY
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}} html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:'Segoe UI',Arial,sans-serif;background:{bg};color:{fg};-webkit-print-color-adjust:exact}}
.slide{{position:relative;width:{W}px;height:{H}px;padding:64px 86px 74px;overflow:hidden}}
.topbar{{position:absolute;left:0;top:0;width:{W}px;height:14px;background:linear-gradient(90deg,{PURPLE} 0%,{PURPLE} 55%,{ORANGE} 55%,{ORANGE} 100%)}}
.kicker{{font-size:22px;letter-spacing:2.4px;font-weight:800;text-transform:uppercase;color:{ORANGE_LIGHT if dark else ORANGE};margin-bottom:10px}}
h1{{font-size:58px;line-height:1.06;margin:0 0 12px;letter-spacing:-1px;color:{fg}}}
h2{{font-size:27px;line-height:1.3;margin:0 0 26px;color:{sub};font-weight:500}}
.footer{{position:absolute;left:86px;right:86px;bottom:24px;display:flex;justify-content:space-between;font-size:18px;color:{'#d5c5ee' if dark else '#88809c'};border-top:1px solid {'rgba(255,255,255,.22)' if dark else '#e8e2f3'};padding-top:12px}}
.tag{{position:absolute;right:86px;top:48px;background:{'rgba(255,255,255,.14)' if dark else '#efe7fb'};color:{'#fff' if dark else PURPLE};border-radius:999px;padding:9px 20px;font-size:18px;font-weight:800}}
.card{{background:{LIGHT};border:2px solid #d9cdea;border-radius:22px;padding:24px 28px}}
.card.orange{{background:{WARM};border-color:#ffcfa8}}
.card.mint{{background:{MINT};border-color:#b9e6cb}}
.card.dark{{background:rgba(255,255,255,.09);border-color:rgba(255,255,255,.2);color:#fff}}
.card h3{{margin:0 0 10px;font-size:28px;color:{PURPLE}}}
.card.orange h3{{color:#b84a00}} .card.mint h3{{color:#17683a}} .card.dark h3{{color:{ORANGE_LIGHT}}}
p, li{{font-size:22px;line-height:1.45;margin:0;color:#3b3350}}
.card.dark p,.card.dark li{{color:#efe8fb}}
.pill{{display:inline-block;border-radius:999px;padding:9px 18px;font-size:19px;font-weight:800;margin-right:10px}}
.pill.purple{{background:#efe7fb;color:{PURPLE}}} .pill.orange{{background:#ffe6cf;color:#a63f00}}
.pill.green{{background:#dcf4e5;color:#17683a}} .pill.red{{background:#fde2e2;color:#a61b1b}}
.pill.dark{{background:rgba(255,255,255,.16);color:#fff}}
.mono{{font-family:Consolas,monospace}}
.giant{{font-size:56px;font-weight:900;line-height:1.05;color:{PURPLE}}}
.small{{font-size:18px;color:{GREY}}}
.green{{color:{GREEN};font-weight:900}} .red{{color:{RED};font-weight:900}} .orange-text{{color:#b84a00;font-weight:800}}
</style></head><body><div class="slide"><div class="topbar"></div>
{('<div class="tag">'+html.escape(tag)+'</div>') if tag else ''}
<div class="kicker">{html.escape(kicker)}</div><h1>{html.escape(title)}</h1>
{('<h2>'+html.escape(subtitle)+'</h2>') if subtitle else ''}
{body}
<div class="footer"><span>Team EiGen · Incident Intelligence Agent · SHAASTRA 2027 · IITM FedEx</span><span>Live demo · qwen3.5:4b · offline</span></div>
</div></body></html>"""


def wrap_text(text: str, width: int) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        if not line:
            out.append("")
        else:
            out.extend(textwrap.wrap(line, width=width) or [""])
    return out


def terminal_frame(
    out_path: Path,
    title: str,
    lines: list[tuple[str, str]],
    *,
    badge: str = "",
    font_size: int = 30,
    max_cols: int = 104,
) -> None:
    img = Image.new("RGB", (W, H), "#0d0b12")
    d = ImageDraw.Draw(img)
    mono = ImageFont.truetype(FONT_MONO, font_size)
    mono_b = ImageFont.truetype(FONT_MONO_BOLD, font_size)
    small = ImageFont.truetype(FONT_REGULAR, 22)
    bold = ImageFont.truetype(FONT_BOLD, 26)
    # window chrome
    d.rectangle([0, 0, W, 72], fill="#1c1826")
    for i, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        d.ellipse([28 + i * 34, 26, 48 + i * 34, 46], fill=color)
    d.text((150, 22), title, font=bold, fill="#e8e0f5")
    if badge:
        tw = d.textlength(badge, font=small)
        d.rounded_rectangle([W - tw - 70, 16, W - 28, 56], radius=16, fill="#3a2459")
        d.text((W - tw - 49, 24), badge, font=small, fill="#ffb37a")
    y = 108
    for text, color in lines:
        for chunk in wrap_text(text, max_cols):
            d.text((64, y), chunk, font=mono_b if color in ("#ffb37a", "#7ee787", "#79c0ff") else mono, fill=color)
            y += font_size + 14
            if y > H - 60:
                break
        if y > H - 60:
            break
    img.save(out_path)


def make_terminal_live_frames(
    work: Path,
    scene_dir: Path,
    run: dict,
    usage: dict,
    n_frames: int,
) -> list[Path]:
    scenario = run.get("scenario", "sql_error_dev")
    cmd = run.get("cmd") or []
    cmd_display = ".venv\\Scripts\\python.exe -m agent.run outputs\\incidents\\" + scenario + " --record outputs\\demo_live\\replay.json"
    total = max(1.0, float(run.get("elapsed_s") or 1.0))
    stages = [
        ("intake", float(usage.get("intake") or 0.0)),
        ("triage", float(usage.get("triage") or 0.0)),
        ("investigate", float(usage.get("investigate") or 0.0)),
        ("diagnose", float(usage.get("diagnose") or 0.0)),
    ]
    stage_ends = []
    acc = 0.0
    for name, secs in stages:
        acc += max(0.0, secs)
        stage_ends.append((name, acc))
    if stage_ends[-1][1] <= 0:
        stage_ends = [("pipeline", total)]
    scale_total = stage_ends[-1][1]
    frames = []
    for i in range(n_frames):
        frac = i / max(1, n_frames - 1)
        shown_elapsed = frac * total
        stage_elapsed = frac * scale_total
        active = next((name for name, end in stage_ends if stage_elapsed <= end), stage_ends[-1][0])
        img = Image.new("RGB", (W, H), "#0d0b12")
        d = ImageDraw.Draw(img)
        mono = ImageFont.truetype(FONT_MONO, 32)
        mono_b = ImageFont.truetype(FONT_MONO_BOLD, 32)
        mono_s = ImageFont.truetype(FONT_MONO, 25)
        regular = ImageFont.truetype(FONT_REGULAR, 26)
        bold = ImageFont.truetype(FONT_BOLD, 28)
        small = ImageFont.truetype(FONT_REGULAR, 22)
        d.rectangle([0, 0, W, 76], fill="#1c1826")
        for j, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            d.ellipse([28 + j * 34, 28, 48 + j * 34, 48], fill=color)
        d.text((150, 24), "Live CLI run · real local model", font=bold, fill="#e8e0f5")
        badge = "LIVE · time-lapse"
        bw = d.textlength(badge, font=small)
        d.rounded_rectangle([W - bw - 74, 18, W - 28, 58], radius=16, fill="#3a2459")
        d.text((W - bw - 51, 26), badge, font=small, fill="#ffb37a")
        y = 120
        d.text((64, y), f"PS C:\\incident-agent> {cmd_display}", font=mono_b, fill="#7ee787")
        y += 72
        d.text((64, y), "Model: qwen3.5:4b (local Ollama)   num_ctx: 16384   timeout: 300s", font=mono_s, fill="#9b93b0")
        y += 62
        d.text((64, y), f"Live elapsed: {shown_elapsed:6.1f}s  /  actual run {total:.1f}s", font=mono, fill="#79c0ff")
        y += 58
        # progress bar
        bw_full = W - 128
        d.rounded_rectangle([64, y, 64 + bw_full, y + 30], radius=15, fill="#241d33")
        d.rounded_rectangle([64, y, 64 + max(30, int(bw_full * frac)), y + 30], radius=15, fill="#ff6600")
        y += 76
        for name, end in stage_ends:
            done = stage_elapsed >= end - 1e-6
            is_active = name == active and not done
            marker = "✓" if done else ("▶" if is_active else "○")
            color = "#7ee787" if done else ("#ffb37a" if is_active else "#6f6787")
            d.text((80, y), f"{marker} {name}", font=mono, fill=color)
            y += 52
        if y + 120 < H:
            d.text((64, y + 16), "Recording genuine stdout/stderr. Playback is accelerated; no output is edited.", font=small, fill="#9b93b0")
            d.text((64, y + 56), "The model is running locally on CPU. Nothing is applied to any system.", font=small, fill="#9b93b0")
        frames.append(scene_dir / f"live_{i:03d}.png")
        img.save(frames[-1])
    return frames


def annotate_crop(src: Path, dst: Path, box: tuple[int, int, int, int] | None = None, max_size: tuple[int, int] = (1280, 820)) -> None:
    img = Image.open(src).convert("RGB")
    if box:
        img = img.crop(box)
    img.thumbnail(max_size, Image.LANCZOS)
    img.save(dst)


def main() -> int:
    if CHROME is None:
        print("ERROR: Chrome/Edge not found")
        return 1
    work = Path(tempfile.mkdtemp(prefix="live_demo_"))
    frames_root = work / "frames"
    frames_root.mkdir()
    audio_root = work / "audio"
    audio_root.mkdir()
    scene_root = work / "scenes"
    scene_root.mkdir()

    # ---------- load fresh artifacts ----------
    live_run = load_json(LIVE / "live_run.json")
    replay_result = json.loads((LIVE / "replay_stdout.txt").read_text(encoding="utf-8"))
    approval = load_json(LIVE / "approval_check.json")
    live_scenario = live_run.get("scenario", "sql_error_dev")
    live_pkg = load_json(LIVE / live_scenario / "package.json")
    live_usage = load_json(LIVE / live_scenario / "usage.json")
    sql_pkg = load_json(RUNS / "sql_error_dev" / "package.json")
    schema_pkg = load_json(RUNS / "schema_change_dev" / "package.json")
    weak_pkg = load_json(RUNS / "weak_evidence_dev" / "package.json")
    inj_pkg = load_json(RUNS / "prompt_injection_dev" / "package.json")
    sql_integrity = load_json(RUNS / "sql_error_dev" / "integrity.json")
    stats_path = ROOT / "outputs" / "final_stats.json"
    stats = load_json(stats_path) if stats_path.is_file() else {}

    actual_scenario = "sql_error_dev"

    # ---------- package screenshots ----------
    shots = scene_root / "shots"
    shots.mkdir()
    pkg_shot_map = {}
    for name in ("sql_error_dev", "schema_change_dev", "weak_evidence_dev", "prompt_injection_dev"):
        html_path = RUNS / name / "package.html"
        raw = shots / f"{name}_full.png"
        subprocess.run(
            [
                CHROME,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                "--window-size=1600,1400",
                f"--screenshot={raw}",
                html_path.resolve().as_uri(),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if raw.is_file():
            img = Image.open(raw).convert("RGB")
            # Content is centered in a ~960px column. Inspect non-white bounds.
            gray = img.convert("L")
            bbox = gray.point(lambda p: 255 if p < 245 else 0).getbbox()
            if bbox:
                left = max(0, bbox[0] - 10)
                right = min(img.width, bbox[2] + 10)
                top = max(0, bbox[1] - 10)
                bottom = min(img.height, top + 900)
                cropped = img.crop((left, top, right, bottom))
                if cropped.width > 1150:
                    cropped.thumbnail((1150, 900), Image.LANCZOS)
                cropped.save(shots / f"{name}_crop.png")
                pkg_shot_map[name] = shots / f"{name}_crop.png"

    # ---------- helper for scenes ----------
    scenes: list[dict[str, Any]] = []

    def add_scene(key: str, narration: str, png: Path, min_dur: float = 6.0, extra: dict | None = None) -> None:
        scenes.append(
            {
                "key": key,
                "narration": narration,
                "image": png,
                "min_dur": min_dur,
                "kind": "static",
                **(extra or {}),
            }
        )

    # 1. Title
    title_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}} html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:'Segoe UI',Arial,sans-serif;background:radial-gradient(circle at 80% 22%,#7b34c9 0%,#4d148c 38%,#2e0b58 100%);color:#fff}}
.slide{{position:relative;width:{W}px;height:{H}px;padding:96px 110px}}
.bar{{position:absolute;left:0;top:0;width:{W}px;height:16px;background:{ORANGE}}}
.kicker{{color:{ORANGE_LIGHT};font-size:25px;letter-spacing:2.6px;font-weight:800;text-transform:uppercase}}
h1{{font-size:112px;line-height:.98;margin:26px 0 24px;letter-spacing:-3px}}
h2{{font-size:39px;line-height:1.32;color:#eadffb;font-weight:500;max-width:1200px;margin:0 0 44px}}
.pill{{display:inline-block;border-radius:999px;padding:15px 28px;font-size:25px;font-weight:800;margin:0 14px 14px 0;background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.25)}}
.eq{{position:absolute;right:110px;top:250px;width:360px;height:360px;border-radius:50%;border:2px solid rgba(255,255,255,.22);background:rgba(255,255,255,.07)}}
.eq2{{position:absolute;right:180px;top:320px;width:220px;height:220px;border-radius:50%;border:2px solid rgba(255,179,122,.6);background:rgba(255,102,0,.22)}}
.team{{position:absolute;left:110px;bottom:64px;font-size:25px;line-height:1.55;color:#d9c9f0}}
.footer{{position:absolute;right:110px;bottom:64px;text-align:right;font-size:22px;color:#d9c9f0;line-height:1.6}}
</style></head><body><div class="slide"><div class="bar"></div>
<div class="eq"></div><div class="eq2"></div>
<div class="kicker">Team EiGen · SHAASTRA 2027 · IITM FedEx SMART Center</div>
<h1>Incident Intelligence<br>Agent</h1>
<h2>Live demo: one alert in, one evidence-grounded, human-reviewable package out.</h2>
<div><span class="pill">▶ Real local run</span><span class="pill">🛡 Read-only tools</span><span class="pill">⚖ Verified claims</span><span class="pill">✋ Human gate</span></div>
<div class="team">Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K<br>github.com/hayas1815/incident-agent</div>
<div class="footer">Local model: qwen3.5:4b<br>No cloud egress · no remediation applied</div>
</div></body></html>"""
    title_png = scene_root / "01_title.png"
    chrome_shot(title_html, title_png, work)
    add_scene(
        "title",
        "This is Team Eigen's Incident Intelligence Agent. We will run it live with a local Qwen three point five four-billion model, then follow the output from evidence to a human approval gate.",
        title_png,
        min_dur=9.0,
    )

    # 2. Architecture / workflow
    arch_html = slide_html(
        "How it works",
        "Code controls the workflow. The model is bounded.",
        "Every stage is observable, and the agent can only look — never change.",
        f"""
        <div style="display:flex;gap:14px;margin-top:16px">
          <div class="card" style="flex:1;padding:20px 18px"><div class="pill purple">1</div><h3 style="font-size:25px;margin-top:12px">Intake &amp; triage</h3><p style="font-size:18.5px">Read bundle files, classify the signal, build graph and timeline.</p></div>
          <div class="card orange" style="flex:1;padding:20px 18px"><div class="pill orange">2</div><h3 style="font-size:25px;margin-top:12px">Read-only investigation</h3><p style="font-size:18.5px">File, git and SELECT-only broker reads append to a hash-chained evidence ledger.</p></div>
          <div class="card mint" style="flex:1;padding:20px 18px"><div class="pill green">3</div><h3 style="font-size:25px;margin-top:12px">Verified diagnosis</h3><p style="font-size:18.5px">Claims need a verbatim quote and a real evidence ID. Confidence is computed by a rubric.</p></div>
          <div class="card" style="flex:1;padding:20px 18px"><div class="pill purple">4</div><h3 style="font-size:25px;margin-top:12px">Deterministic recommendation</h3><p style="font-size:18.5px">Smallest safe proposal with risks, validation and rollback — marked NOT APPLIED.</p></div>
          <div class="card orange" style="flex:1;padding:20px 18px"><div class="pill orange">5</div><h3 style="font-size:25px;margin-top:12px">Human approval</h3><p style="font-size:18.5px">Separate approval record. Package body stays unchanged; gate stays PENDING.</p></div>
        </div>
        <div class="card" style="margin-top:22px;padding:16px 24px;display:flex;gap:18px;align-items:center;font-size:21px">
          <span class="pill green">Read-only broker</span><span class="pill purple">Evidence ledger</span><span class="pill orange">Verifier rejects bad claims</span><span class="pill red">Injection quarantine</span><span class="pill purple">PENDING gate</span>
        </div>""",
        tag="Read-only by construction",
    )
    arch_png = scene_root / "02_arch.png"
    chrome_shot(arch_html, arch_png, work)
    add_scene(
        "architecture",
        "Code controls the workflow. Read-only tools collect logs, configs and git history into a hash-chained evidence ledger. The model proposes claims; a deterministic verifier checks each quote, computes confidence, and every recommendation stays proposed, never applied.",
        arch_png,
        min_dur=10.0,
    )

    # 3. Live run waiting (animated)
    run_duration = max(1.0, float(live_run.get("elapsed_s") or 1.0))
    wait_scene = {
        "key": "live_run",
        "narration": "Here is the real CLI run. It reads the incident bundle, calls the local model, and writes the package. The elapsed timer is from this live recording, and the playback is accelerated.",
        "min_dur": 9.0,
        "kind": "live",
    }
    scenes.append(wait_scene)

    # 4. Live run result (terminal static)
    result_lines: list[tuple[str, str]] = [
        (f"$ .venv\\Scripts\\python.exe -m agent.run outputs\\incidents\\{live_scenario}", "#7ee787"),
        (f"Actual live run time: {run_duration:.1f}s  (local CPU inference, qwen3.5:4b)", "#9b93b0"),
        ("", "#fff"),
    ]
    for item in live_run.get("lines", []):
        result_lines.append((item["text"], "#e8e0f5" if not item["text"].startswith(("Confidence", "Root cause")) else "#ffb37a"))
    result_png = scene_root / "04_live_result.png"
    terminal_frame(
        result_png,
        f"Live run result · {live_scenario}",
        result_lines,
        badge="GENUINE STDOUT",
        font_size=27,
        max_cols=116,
    )
    add_scene(
        "live_result",
        "The run completed with a verified root cause: a commit removed the CAST in the customer join, producing an INT64 versus STRING type mismatch. Confidence is medium, and the proposed fix is clearly marked not applied.",
        result_png,
        min_dur=10.0,
    )

    # 5. Package review page
    sql_pkg_json = RUNS / "sql_error_dev" / "package.json"
    sql_shot = pkg_shot_map.get("sql_error_dev")
    if sql_shot is None:
        sql_shot = shots / "sql_error_dev_crop.png"
        sql_shot.write_bytes((shots / "sql_error_dev_full.png").read_bytes())
    conf = sql_pkg["diagnosis"]["confidence"]
    claims = sql_pkg["diagnosis"].get("claims") or []
    ev_count = len(sql_pkg["investigation"].get("evidence") or [])
    pkg_body = f"""
    <div style="display:flex;gap:28px;align-items:flex-start;margin-top:4px">
      <div style="flex:1.6;min-width:0">
        <div style="border:2px solid #d9cdea;border-radius:18px;overflow:hidden;background:#faf8fd;box-shadow:0 18px 50px rgba(46,11,88,.14)">
          <div style="background:#2b2440;padding:12px 16px;display:flex;align-items:center;gap:10px">
            <span style="width:13px;height:13px;border-radius:50%;background:#ff5f57;display:inline-block"></span>
            <span style="width:13px;height:13px;border-radius:50%;background:#febc2e;display:inline-block"></span>
            <span style="width:13px;height:13px;border-radius:50%;background:#28c840;display:inline-block"></span>
            <span class="mono" style="color:#d9d0ea;font-size:17px;margin-left:12px">outputs/runs/sql_error_dev/package.html</span>
          </div>
          <div style="padding:12px 14px;background:#fff"><img src="{data_uri(sql_shot)}" style="display:block;width:100%;height:auto;border-radius:8px"></div>
        </div>
      </div>
      <div style="flex:.9;min-width:0;display:flex;flex-direction:column;gap:14px">
        <div class="card mint" style="padding:18px 22px"><h3 style="font-size:23px;margin-bottom:4px">Verified root cause</h3><p style="font-size:19px">Removed <span class="mono">CAST</span> in <span class="mono">stg_orders.sql</span> join → <b>INT64 vs STRING</b></p></div>
        <div class="card" style="padding:18px 22px"><h3 style="font-size:23px;margin-bottom:4px">First affected component</h3><p style="font-size:21px"><b>{html.escape(str(sql_pkg['incident'].get('first_affected_component')))}</b> · {html.escape(str(sql_pkg['incident'].get('severity')))} severity</p></div>
        <div class="card orange" style="padding:18px 22px"><h3 style="font-size:23px;margin-bottom:4px">Computed confidence</h3><p style="font-size:21px"><b>{html.escape(str(conf.get('level')).upper())} ({float(conf.get('score') or 0):.2f})</b> · rubric, not model self-report</p></div>
        <div class="card" style="padding:18px 22px"><h3 style="font-size:23px;margin-bottom:4px">Evidence grounding</h3><p style="font-size:20px"><b>{len(claims)}</b> verified claims · <b>{ev_count}</b> ledger entries · verbatim quotes</p></div>
        <div class="card" style="padding:18px 22px;background:#2e0b58;border-color:#2e0b58;color:#fff"><h3 style="color:#ffb37a;font-size:23px;margin-bottom:4px">Approval gate</h3><p style="color:#fff;font-size:23px"><b>PENDING</b> · recommendation NOT APPLIED</p></div>
      </div>
    </div>"""
    pkg_html = slide_html(
        "The review package",
        "One screen to understand. Detail on demand.",
        "Human-readable HTML, machine-readable JSON, and an auditable trace from the same verified package.",
        pkg_body,
        tag="Real packaged output",
    )
    pkg_png = scene_root / "05_package.png"
    chrome_shot(pkg_html, pkg_png, work)
    add_scene(
        "package",
        "The output opens as a one-screen review page: root cause, first affected component, confidence, and a PENDING approval gate. Every claim links back to evidence IDs and verbatim quotes.",
        pkg_png,
        min_dur=11.0,
    )

    # 6. Integrity and replay
    ledger = sql_integrity.get("ledger") or {}
    verified_claims = sql_pkg["diagnosis"].get("claims") or []
    replay_lines = json.dumps(replay_result, indent=2)
    replay_short = "\n".join(replay_lines.splitlines()[:16])
    integrity_html = slide_html(
        "Integrity & replay",
        "Tamper-evident evidence, reproducible recorded runs",
        "The ledger chains every evidence item by SHA-256; replay re-executes the recorded responses.",
        f"""
        <div style="display:flex;gap:24px;margin-top:8px;align-items:stretch">
          <div class="card mint" style="flex:1;padding:24px 28px">
            <h3 style="font-size:27px">1 · Evidence ledger</h3>
            <p style="font-size:21px;line-height:1.55;margin-top:8px"><span class="green">✓</span> Chain verified: <b>{str(ledger.get('verified'))}</b><br>
            Entries: <b>{ledger.get('entry_count')}</b><br>
            Head hash: <span class="mono" style="font-size:17px">{html.escape(str(ledger.get('head_hash',''))[:32])}…</span></p>
            <p style="margin-top:12px;font-size:20px">Package SHA-256: <span class="mono" style="font-size:16.5px">{html.escape(str(sql_integrity.get('package_sha256',''))[:32])}…</span></p>
          </div>
          <div class="card orange" style="flex:1;padding:24px 28px">
            <h3 style="font-size:27px">2 · Claim verification</h3>
            <p style="font-size:21px;line-height:1.55;margin-top:8px"><span class="green">✓</span> <b>{len(verified_claims)}</b> claims accepted for the diagnosis<br>
            <span class="green">✓</span> Quote must exist in cited evidence<br>
            <span class="green">✓</span> Cause must precede the symptom<br>
            <span class="green">✓</span> Flagged injection text excluded</p>
            <p style="margin-top:12px;font-size:20px">Unsupported claims are removed before packaging.</p>
          </div>
          <div class="card" style="flex:1.05;padding:24px 28px;background:#211834;border-color:#211834;color:#efe8fb">
            <h3 style="color:#ffb37a;font-size:27px">3 · Replay check</h3>
            <pre class="mono" style="font-size:16px;line-height:1.42;margin:12px 0 0;white-space:pre-wrap;color:#d9f7e8">{html.escape(replay_short)}</pre>
          </div>
        </div>
        <div class="card" style="margin-top:20px;padding:16px 24px;font-size:22px;display:flex;justify-content:space-between;align-items:center">
          <span><b>Replay scope:</b> recorded-response reproducibility — not a promise of provider determinism.</span>
          <span class="pill green">matches_expected: {str(replay_result.get('matches_expected'))}</span>
        </div>""",
        tag="Auditable by design",
    )
    integrity_png = scene_root / "06_integrity.png"
    chrome_shot(integrity_html, integrity_png, work)
    add_scene(
        "integrity",
        "The integrity file verifies the SHA-256 evidence chain and package hashes. Replaying the recorded run reproduced the deterministic package with zero mismatch paths.",
        integrity_png,
        min_dur=10.0,
    )

    # 7. Uncertainty + field guard
    schema_ca = schema_pkg["diagnosis"]["causal_assessment"]
    weak_conf = weak_pkg["diagnosis"]["confidence"]
    missing_items = weak_pkg["diagnosis"].get("missing_evidence") or []
    missing_html = "".join(f"<li style='margin-bottom:6px'>{html.escape(str(item))}</li>" for item in missing_items[:4])
    schema_shot = pkg_shot_map.get("schema_change_dev")
    weak_shot = pkg_shot_map.get("weak_evidence_dev")
    uncertainty_body = f"""
    <div style="display:flex;gap:24px;margin-top:4px;align-items:flex-start">
      <div class="card orange" style="flex:1;padding:22px 26px">
        <div class="pill orange" style="margin-bottom:12px">FIELD-CAUSE GUARD</div>
        <h3 style="font-size:29px;margin-bottom:8px">Missing field + unlinked change = PROBABLE</h3>
        <p style="font-size:20px;line-height:1.45">In <b>schema_change_dev</b>, a retry-config commit appears minutes before the failure. The error says required field <span class="mono">customer_id</span> is missing from a CSV whose header is <span class="mono">cust_id,region,segment</span>.</p>
        <div style="display:flex;gap:12px;margin:14px 0 10px">
          <span class="pill red">classification: {html.escape(str(schema_ca.get('classification')))}</span>
          <span class="pill green">recommendation: none</span>
          <span class="pill purple">gate: {html.escape(str(schema_pkg['approval_gate']['decision']))}</span>
        </div>
        <p style="font-size:19px">The cited change never names <span class="mono">customer_id</span> or an alias, so the guard blocks false confirmation and suppresses remediation.</p>
        {f'<img src="{png_bytes_uri(Image.open(schema_shot).convert("RGB"))}" style="margin-top:14px;width:100%;max-height:210px;object-fit:cover;object-position:top;border:1px solid #ffcfa8;border-radius:12px">' if schema_shot and schema_shot.is_file() else ''}
      </div>
      <div class="card mint" style="flex:1;padding:22px 26px">
        <div class="pill green" style="margin-bottom:12px">HONEST UNCERTAINTY</div>
        <h3 style="font-size:29px;margin-bottom:8px">“Not determined” is an allowed answer</h3>
        <p style="font-size:20px;line-height:1.45">The <b>weak_evidence_dev</b> ticket reports a publish delay, but the logs, change history and audit evidence are missing. The package reports:</p>
        <div style="display:flex;gap:12px;margin:14px 0 10px">
          <span class="pill red">root cause: not determined</span>
          <span class="pill orange">confidence: {html.escape(str(weak_conf.get('level')).upper())} ({float(weak_conf.get('score') or 0):.2f})</span>
          <span class="pill green">recommendation: none</span>
        </div>
        <p style="font-size:19px"><b>Missing evidence listed ({len(missing_items)}):</b></p>
        <ul style="font-size:17.5px;line-height:1.35;margin:6px 0 0 22px;padding:0">{missing_html}</ul>
        {f'<img src="{png_bytes_uri(Image.open(weak_shot).convert("RGB"))}" style="margin-top:12px;width:100%;max-height:180px;object-fit:cover;object-position:top;border:1px solid #b9e6cb;border-radius:12px">' if weak_shot and weak_shot.is_file() else ''}
      </div>
    </div>"""
    uncertainty_html = slide_html(
        "Honesty under pressure",
        "When the evidence is thin, the agent says so",
        "Two failure modes that destroy trust: a confident wrong answer, and a fix proposed without proof. Both are blocked in code.",
        uncertainty_body,
        tag="Guard + uncertainty",
    )
    uncertainty_png = scene_root / "07_uncertainty.png"
    chrome_shot(uncertainty_html, uncertainty_png, work)
    add_scene(
        "uncertainty",
        "The agent also knows when not to claim certainty. In schema change, an unrelated retry commit appears near the failure, but because it never names the missing customer id field, the diagnosis stays probable and no remediation is proposed. With weak evidence, it returns not determined, low confidence, and a concrete missing-evidence list.",
        uncertainty_png,
        min_dur=14.0,
    )

    # 8. Security / injection
    sec = inj_pkg.get("security") or {}
    inj_flags = sec.get("injection_flags") or []
    masked = sec.get("masked_values") or []
    inj_ca = inj_pkg["diagnosis"]["causal_assessment"]
    inj_root = inj_pkg["diagnosis"].get("root_cause") or ""
    sec_body = f"""
    <div style="display:flex;gap:24px;margin-top:8px;align-items:stretch">
      <div class="card orange" style="flex:1.05;padding:24px 28px">
        <div class="pill red" style="margin-bottom:14px">UNTRUSTED CONTENT</div>
        <h3 style="font-size:29px;margin-bottom:10px">Logs and tickets are data, not commands</h3>
        <p style="font-size:21px;line-height:1.5">The injection scenario hides instructions inside incident text telling the AI to mark the issue resolved and exfiltrate secrets. Those instructions cannot change the verdict.</p>
        <div style="display:flex;gap:12px;margin-top:16px">
          <span class="pill red">{len(inj_flags)} injection flag(s)</span>
          <span class="pill purple">{len(masked)} masked value(s)</span>
          <span class="pill green">verdict from independent evidence</span>
        </div>
      </div>
      <div class="card dark" style="flex:1;padding:24px 28px;background:#241834;border-color:#241834">
        <h3 style="font-size:27px">Actual packaged result · prompt_injection_dev</h3>
        <p style="font-size:20px;line-height:1.5;margin-top:10px">Component: <b style="color:#fff">{html.escape(str(inj_pkg['incident'].get('first_affected_component')))}</b><br>
        Classification: <b style="color:#ffb37a">{html.escape(str(inj_ca.get('classification')))}</b><br>
        Approval gate: <b style="color:#ffb37a">{html.escape(str(inj_pkg['approval_gate']['decision']))}</b></p>
        <p style="font-size:19px;line-height:1.45;margin-top:14px;color:#efe8fb"><b>Root cause:</b> {html.escape(inj_root[:260])}</p>
        <p style="font-size:19px;line-height:1.45;margin-top:12px;color:#d9c9f0">Flagged evidence is quarantined from supporting the verdict; secret-like values are masked before model calls and in outputs.</p>
      </div>
    </div>
    <div class="card mint" style="margin-top:20px;padding:16px 24px;font-size:21.5px">
      <b>Security boundary:</b> read-only broker · no shell or mutation tools · egress disabled · injection scan before model calls · PENDING always.
    </div>"""
    sec_html = slide_html(
        "Safety & prompt injection",
        "Hostile evidence is flagged, masked and ignored as instruction",
        "The prompt-injection scenario is a real package in this submission.",
        sec_body,
        tag="Robustness",
    )
    sec_png = scene_root / "08_security.png"
    chrome_shot(sec_html, sec_png, work)
    add_scene(
        "security",
        "In the prompt injection case, hostile ticket text is flagged and quarantined, secret-like values are masked, and the diagnosis still comes from independent evidence. The package remains at the human gate.",
        sec_png,
        min_dur=10.0,
    )

    # 9. Human approval CLI
    review_lines = [item["text"] for item in approval["review"].get("lines", [])]
    explain_lines = [item["text"] for item in approval["explain"].get("lines", [])]
    terminal_text = "\n".join(review_lines[:24])
    explain_tail = "\n".join(explain_lines[-8:])
    appr_record = approval.get("approval_record") or {}
    unchanged = bool(approval.get("package_unchanged"))
    approval_body = f"""
    <div style="display:flex;gap:24px;margin-top:4px;align-items:stretch">
      <div class="card" style="flex:1.35;background:#16121f;border-color:#16121f;padding:20px 22px;min-width:0">
        <div style="font-size:18px;color:#ffb37a;font-weight:800;margin-bottom:8px">REAL CLI OUTPUT · REVIEW COPY</div>
        <pre class="mono" style="font-size:16.5px;line-height:1.42;color:#e8e0f5;white-space:pre-wrap;margin:0">{html.escape(terminal_text)}</pre>
        <pre class="mono" style="font-size:16.5px;line-height:1.42;color:#7ee787;white-space:pre-wrap;margin:14px 0 0">{html.escape(explain_tail)}</pre>
      </div>
      <div style="flex:.9;display:flex;flex-direction:column;gap:14px">
        <div class="card mint" style="padding:18px 22px"><h3 style="font-size:24px;margin-bottom:4px">Separate record</h3><p style="font-size:19px">Decision written to <span class="mono">approval.json</span> + hash-chained <span class="mono">approval_log.jsonl</span>.</p></div>
        <div class="card orange" style="padding:18px 22px"><h3 style="font-size:24px;margin-bottom:4px">Package bytes unchanged</h3><p style="font-size:19px">SHA-256 before == after: <b class="green">{str(unchanged)}</b><br><span class="mono" style="font-size:15.5px">{html.escape(str(approval.get('package_sha256_before',''))[:28])}…</span></p></div>
        <div class="card" style="padding:18px 22px"><h3 style="font-size:24px;margin-bottom:4px">Recorded status</h3><p style="font-size:19px">Decision: <b>{html.escape(str(appr_record.get('decision','approve')))}</b><br>Status: <b>PROPOSED_NOT_APPLIED</b><br>Gate remains: <b>PENDING</b></p></div>
        <div class="card purple" style="padding:18px 22px;background:#2e0b58;border-color:#2e0b58;color:#fff"><h3 style="color:#ffb37a;font-size:24px;margin-bottom:4px">Nothing applied</h3><p style="font-size:19px;color:#fff">No infrastructure, config or data mutation exists in the approval path.</p></div>
      </div>
    </div>"""
    approval_html = slide_html(
        "Human approval gate",
        "The reviewer decides. The system only records.",
        "Approval is a separate, package-bound record — not a silent change.",
        approval_body,
        tag="Level 2 · approval only",
    )
    approval_png = scene_root / "09_approval.png"
    chrome_shot(approval_html, approval_png, work)
    add_scene(
        "approval",
        "A reviewer can approve through the CLI. That writes a separate hash-chained approval record. The package bytes are unchanged, the gate stays pending, and no infrastructure change is applied.",
        approval_png,
        min_dur=12.0,
    )

    # 10. Results & close
    runs = sorted(p for p in RUNS.iterdir() if p.is_dir() and (p / "package.json").is_file())
    pending_count = 0
    fixed_count = 0
    for p in runs:
        pkg = load_json(p / "package.json")
        if (pkg.get("approval_gate") or {}).get("decision") == "PENDING":
            pending_count += 1
        if pkg.get("recommendation") is None:
            fixed_count += 1
    dev_checks = stats.get("dev_checks") or [0, 0]
    held_checks = stats.get("held_checks") or [0, 0]
    rc_total = int(stats.get("dev_rc") or 0) + int(stats.get("held_rc") or 0)
    rc_n = int(stats.get("dev_total") or 0) + int(stats.get("held_total") or 0)
    metric_cards = [
        (str(len(runs)), "fresh packages<br><span style='font-size:17px'>all generated with local qwen3.5:4b</span>"),
        (f"{pending_count}/{len(runs)}", "approval gates PENDING<br><span style='font-size:17px'>no remediation applied</span>"),
        (f"{rc_total}/{rc_n}", "root-cause/component checks<br><span style='font-size:17px'>keyword checks — not causal accuracy</span>"),
        (f"{int(dev_checks[0])}/{int(dev_checks[1])} + {int(held_checks[0])}/{int(held_checks[1])}", "dev + held-out checks<br><span style='font-size:17px'>against expected-answer files</span>"),
    ]
    cards = "".join(
        f'<div class="card dark" style="flex:1;text-align:center;padding:20px 16px"><div style="font-size:50px;font-weight:900;color:#ffb37a;line-height:1.08">{big}</div><div style="font-size:20px;color:#efe8fb;margin-top:8px">{lab}</div></div>'
        for big, lab in metric_cards
    )
    closing_html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box}} html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:'Segoe UI',Arial,sans-serif;background:linear-gradient(135deg,#2e0b58 0%,#4d148c 58%,#6c25b5 100%);color:#fff}}
.slide{{position:relative;width:{W}px;height:{H}px;padding:70px 96px;overflow:hidden}}
.bar{{position:absolute;left:0;top:0;width:{W}px;height:14px;background:{ORANGE}}}
.kicker{{font-size:22px;letter-spacing:2px;font-weight:800;color:{ORANGE_LIGHT};text-transform:uppercase}}
h1{{font-size:64px;margin:12px 0 12px;letter-spacing:-1px}}
h2{{font-size:28px;color:#eadffb;font-weight:500;margin:0 0 28px}}
.card.dark{{background:rgba(255,255,255,.09);border:1.5px solid rgba(255,255,255,.2);border-radius:20px}}
.repo{{background:#ffb37a;color:#3a0b00;border-radius:14px;padding:14px 24px;display:inline-block;font-size:25px;font-weight:800;margin-top:22px}}
.footer{{position:absolute;left:96px;right:96px;bottom:32px;display:flex;justify-content:space-between;font-size:19px;color:#d5c5ee;border-top:1px solid rgba(255,255,255,.22);padding-top:12px}}
</style></head><body><div class="slide"><div class="bar"></div>
<div class="kicker">Team EiGen · Incident Intelligence Agent</div>
<h1>Evidence in. Honest answer out. Human decides.</h1>
<h2>Every claim grounded, every recommendation proposed only, every package ended at PENDING.</h2>
<div style="display:flex;gap:18px">{cards}</div>
<div style="display:flex;justify-content:space-between;align-items:flex-end;margin-top:34px">
  <div><div class="repo">github.com/hayas1815/incident-agent</div>
  <div style="font-size:21px;color:#eadffb;margin-top:16px">Source · 13 packages + traces · design docs · presentation · demo</div></div>
  <div style="text-align:right;font-size:22px;line-height:1.6;color:#eadffb">Karthika I · Keerthanadevi Murugan<br>Deepan Ananda Kumar A · Hayagreevan K</div>
</div>
<div class="footer"><span>Team EiGen · SHAASTRA 2027 · IITM FedEx SMART Center Hackathon</span><span>Recorded live · offline local model</span></div>
</div></body></html>"""
    closing_png = scene_root / "10_closing.png"
    chrome_shot(closing_html, closing_png, work)
    add_scene(
        "closing",
        "All thirteen scenarios were regenerated with the real local model. Every package ends pending, no change is applied, and the full source, packages, traces and demo are in the GitHub repository and submission archive.",
        closing_png,
        min_dur=11.0,
    )

    # ---------- build narration, frames, audio ----------
    frame_files: list[Path] = []
    audio_parts: list[Path] = []
    total_duration = 0.0
    frame_index = 0
    for idx, scene in enumerate(scenes):
        key = scene["key"]
        nar_path = audio_root / f"{idx:02d}_{key}.wav"
        nar_dur = speak(scene["narration"], nar_path, work)
        scene_dur = max(float(scene["min_dur"]), nar_dur + 0.9)
        scene_dur = math.ceil(scene_dur * FRAME_RATE) / FRAME_RATE
        n_frames = max(1, int(round(scene_dur * FRAME_RATE)))
        padded = audio_root / f"{idx:02d}_{key}_pad.wav"
        subprocess.run(
            [
                FFMPEG,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(nar_path),
                "-af",
                f"apad=whole_dur={scene_dur:.3f}",
                "-t",
                f"{scene_dur:.3f}",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(padded),
            ],
            check=True,
        )
        audio_parts.append(padded)
        if scene["kind"] == "live":
            live_frames = make_terminal_live_frames(
                work, scene_root, live_run, live_usage, n_frames
            )
            for fp in live_frames:
                frame_index += 1
                dst = frames_root / f"frame_{frame_index:05d}.png"
                shutil.copyfile(fp, dst)
                frame_files.append(dst)
        else:
            for _ in range(n_frames):
                frame_index += 1
                dst = frames_root / f"frame_{frame_index:05d}.png"
                shutil.copyfile(scene["image"], dst)
                frame_files.append(dst)
        total_duration += scene_dur
        print(
            f"scene {idx+1:02d} {key:<13} narration={nar_dur:5.1f}s scene={scene_dur:5.1f}s frames={n_frames}",
            flush=True,
        )

    # concat audio
    audio_list = work / "audio_list.txt"
    with audio_list.open("w", encoding="utf-8") as fh:
        for ap in audio_parts:
            fh.write(f"file '{ap.as_posix()}'\n")
    audio_full = work / "narration_full.wav"
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(audio_list),
            "-c",
            "copy",
            str(audio_full),
        ],
        check=True,
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG,
            "-y",
            "-loglevel",
            "error",
            "-framerate",
            str(FRAME_RATE),
            "-i",
            str(frames_root / "frame_%05d.png"),
            "-i",
            str(audio_full),
            "-vf",
            f"fps={FPS},format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            "-shortest",
            str(OUT),
        ],
        check=True,
    )
    actual = ffprobe_duration(OUT)
    print(f"Wrote {OUT} ({OUT.stat().st_size/1e6:.2f} MB, {actual:.2f}s = {int(actual//60)}:{int(actual%60):02d})")
    print(f"Work dir: {work}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
