"""PDF and Markdown exports."""
import html
import json
import os
import re
import threading
import time
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from PIL import Image, ImageDraw

from . import pipeline

ASSETS = Path(__file__).parent / "assets"
SIGNAL = (255, 75, 31)
_env = Environment(loader=FileSystemLoader(ASSETS), autoescape=True)
_pool = ThreadPoolExecutor(1, "export")  # rendering is memory hungry, so one at a time
_jobs: dict[tuple, Future] = {}
_lock = threading.Lock()


def file_name(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title)).strip(" .")[:100] or "Guide"


def rich(text: str) -> Markup:
    """Escape everything, then allow only **bold**."""
    return Markup(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(text)).replace("\n", "<br>"))


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


_env.filters.update(rich=rich, clock=clock)


def _atomic(dst: Path, write) -> Path:
    tmp = dst.with_name(f".{threading.get_ident()}-{dst.name}")
    try:
        write(tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return dst


def prepare(rec: dict, doc: dict, author: str, kind: str) -> Future:
    """Make an export in the background. Asking again for the same version joins the work already under way."""
    key = (rec["id"], rec["rev"], kind)
    with _lock:
        job = _jobs.get(key)
        if job is None:
            job = _pool.submit(pdf, rec, doc, author) if kind == "pdf" else _pool.submit(markdown_zip, rec, doc)
            _jobs[key] = job
            fresh = True
        else:
            fresh = False
    if fresh:
        job.add_done_callback(lambda _: _jobs.pop(key, None))  # outside the lock: it may run at once
    return job


def _tidy(dst: Path) -> None:
    for old in dst.parent.glob(f"guide*{dst.suffix}"):
        if old != dst:
            old.unlink(missing_ok=True)


def pdf(rec: dict, doc: dict, author: str) -> Path:
    base = pipeline.folder(rec["id"])
    dst = base / f"guide-{rec['rev']}.pdf"
    if dst.exists():
        return dst
    from weasyprint import HTML
    steps = []
    for s in doc["steps"]:
        shot = base / "shots" / s["shot"] if s.get("shot") else None
        ratio = None
        if shot and shot.exists():
            with Image.open(shot) as im:
                ratio = im.width / im.height
        steps.append({**s, "src": shot.as_uri() if ratio else None, "ratio": ratio})
    page = _env.get_template("sop.html").render(
        doc=doc, steps=steps, author=author, duration=rec["duration"], ref=rec["id"][:8].upper(),
        origin=json.loads(rec["origin"]) if rec.get("origin") else None,
        rev=rec["rev"], date=time.strftime("%B %-d, %Y", time.localtime(rec["updated"])))
    _atomic(dst, lambda p: HTML(string=page, base_url=str(ASSETS)).write_pdf(
        p, optimize_images=True, jpeg_quality=88, dpi=200, pdf_variant="pdf/ua-1"))
    _tidy(dst)
    return dst


def annotated(shot: Path, step: dict, dst) -> None:
    im = Image.open(shot).convert("RGB")
    d = ImageDraw.Draw(im)
    if step.get("marker"):
        x, y, r = step["marker"][0] * im.width, step["marker"][1] * im.height, im.height * 0.03
        d.ellipse([x - r, y - r, x + r, y + r], outline=SIGNAL, width=max(3, int(r / 6)))
    elif step.get("box"):
        x, y, w, h = step["box"]
        d.rounded_rectangle([x * im.width - 6, y * im.height - 6, (x + w) * im.width + 6, (y + h) * im.height + 6],
                            radius=10, outline=SIGNAL, width=max(3, im.height // 270))
    im.save(dst, "JPEG", quality=90)


def markdown_zip(rec: dict, doc: dict) -> Path:
    base = pipeline.folder(rec["id"])
    dst = base / f"guide-{rec['rev']}.zip"
    if dst.exists():
        return dst
    out = [f"# {doc['title']}", "", doc["summary"], ""]
    if rec.get("origin"):
        o = json.loads(rec["origin"])
        out += [f"Made from the YouTube video \"{o['title']}\"{' by ' + o['channel'] if o['channel'] else ''}: <{o['url']}>", ""]
    if doc["purpose"]:
        out += ["## Purpose", "", doc["purpose"], ""]
    if doc["prerequisites"]:
        out += ["## Before you start", "", *[f"- {p}" for p in doc["prerequisites"]], ""]
    if not any(s.get("section") for s in doc["steps"]):
        out += ["## Steps", ""]

    def write(tmp: Path) -> None:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for i, s in enumerate(doc["steps"], 1):
                if s.get("section"):
                    out.extend([f"## {s['section']}", ""])
                out.extend([f"### {i}. {s['title']}", "", s["instruction"], ""])
                shot = base / "shots" / s["shot"] if s.get("shot") else None
                if shot and shot.exists():
                    name = f"images/step-{i:02d}.jpg"
                    with z.open(name, "w") as f:
                        annotated(shot, s, f)
                    out.extend([f"![Step {i}]({name})", ""])
                if s["result"]:
                    out.extend([f"**Result:** {s['result']}", ""])
                if s["tip"]:
                    out.extend([f"> **Tip:** {s['tip']}", ""])
            if doc["outcome"]:
                out.extend(["## When you're done", "", doc["outcome"], ""])
            z.writestr("guide.md", "\n".join(out))

    _atomic(dst, write)
    _tidy(dst)
    return dst
