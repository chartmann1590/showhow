"""Exact text from the screen, read by Tesseract. The vision model understands pictures but overlooks small text."""
import csv
import difflib
import io
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .light import relit

available = shutil.which("tesseract") is not None
MOST_FRAMES = 16


@dataclass
class Word:
    text: str
    sure: float
    x: float  # all in pixels of the whole frame
    y: float
    w: float
    h: float
    first: int = 0   # when it appeared, as a frame number


def words(im: Image.Image, box: tuple[int, int, int, int]) -> list[Word]:
    """Words inside a region (left, top, right, bottom) of the picture."""
    part = ImageOps.grayscale(im.crop(box))
    if np.asarray(part).mean() < 110:
        part = ImageOps.invert(part)  # it reads dark on light best
    k = 3 if part.width < 900 else 2
    part = part.resize((part.width * k, part.height * k), Image.LANCZOS)
    png = io.BytesIO()
    part.save(png, "PNG", compress_level=1)
    try:
        out = subprocess.run(["tesseract", "-", "-", "--psm", "11", "tsv"], input=png.getvalue(), capture_output=True,
                             timeout=60, env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/local/bin:/usr/bin:/bin"}).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    found = []
    for r in csv.DictReader(io.StringIO(out.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (r.get("text") or "").strip().strip("|‘’'`~_")
        if text[:1].isdigit():
            text = text.rstrip("])}|")  # the edge of a cell
        if text and any(c.isalnum() for c in text) and float(r["conf"]) >= 35:
            found.append(Word(text, float(r["conf"]), box[0] + int(r["left"]) / k, box[1] + int(r["top"]) / k,
                              int(r["width"]) / k, int(r["height"]) / k))
    return found


def _same_place(a: Word, b: Word) -> bool:
    across = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    return across > 0.3 * min(a.w, b.w) and abs(a.y + a.h / 2 - b.y - b.h / 2) < 0.6 * max(a.h, b.h)


def _alike(a: str, b: str) -> bool:
    return a.lower() == b.lower() or difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() > 0.72


def _touches(w: Word, areas: list[tuple[float, float, float, float]]) -> bool:
    return any(w.x < a[2] and a[0] < w.x + w.w and w.y < a[3] and a[1] < w.y + w.h for a in areas)


def _calm(size: list[float]) -> int:
    """The first frame after the last large change."""
    return next((i + 1 for i in range(len(size) - 1, -1, -1) if size[i] >= 0.05), 0)


def _fresh(before: Image.Image, after: Image.Image, parts: list) -> list[Word]:
    """Words that are in the second picture where the first one was blank, held a shorter word, or read differently."""
    w, h = after.size
    areas = [(p[0] * w - 3, p[1] * h - 3, (p[0] + p[2]) * w + 3, (p[1] + p[3]) * h + 3) for p in parts if p[1] < 0.94]
    if not areas:
        return []
    box = (max(0, int(min(a[0] for a in areas)) - 70), max(0, int(min(a[1] for a in areas)) - 24),
           min(w, int(max(a[2] for a in areas)) + 70), min(h, int(max(a[3] for a in areas)) + 24))
    new = [k for k in words(after, box) if _touches(k, areas)]
    if not new:
        return []
    grey, now = (np.asarray(im.convert("L"), np.float32) for im in (before, after))
    lit = relit(grey, now)
    old, out = words(Image.fromarray(lit.clip(0, 255).astype(np.uint8)).convert("RGB") if lit is not grey else before, box), []
    grey = lit
    for k in new:
        there = next((o for o in old if _same_place(o, k)), None)
        if there is None:
            # Something was there that couldn't be read, such as a heading that is now highlighted.
            spot = grey[max(0, int(k.y) + 1):int(k.y + k.h), max(0, int(k.x) + 1):int(k.x + k.w)]
            if spot.size and np.ptp(spot) > 60:
                continue
        elif not (len(k.text) > len(there.text) and k.text.startswith(there.text)) and \
                (_alike(there.text, k.text) or len(k.text) < 4):
            continue
        out.append(k)
    # Small words are easily taken for something that was there. Between two new ones on a line, they are new as well.
    for k in new:
        if k not in out:
            beside = [o for o in out if abs(o.y + o.h / 2 - k.y - k.h / 2) < 0.6 * max(o.h, k.h)]
            if any(o.x < k.x for o in beside) and any(o.x > k.x for o in beside):
                out.append(k)
    return out


def _complete(kept: list[Word], start: Image.Image, later: Image.Image, changed) -> list[Word]:
    """Read typed lines once more when the pointer has moved on, for the letters and words it was covering."""
    if later.size != start.size or not kept:
        return kept
    w, h = later.size
    box = (max(0, int(min(k.x for k in kept) - 0.4 * w)), max(0, int(min(k.y for k in kept)) - 90),
           min(w, int(max(k.x + k.w for k in kept) + 0.4 * w)), min(h, int(max(k.y + k.h for k in kept)) + 160))
    now, areas = words(later, box), [(p[0] * w - 3, p[1] * h - 3, (p[0] + p[2]) * w + 3, (p[1] + p[3]) * h + 3)
                                     for p in changed(start, later)]
    for k in kept:
        whole = next((o for o in now if _same_place(o, k) and k.text.lower() in o.text.lower()), None) or \
            next((o for o in now if _same_place(o, k) and o.sure > 85 and _alike(o.text, k.text)
                  and len(o.text) >= len(k.text)), None)
        if whole:
            k.text, k.sure, k.x, k.w = whole.text, max(whole.sure, k.sure), whole.x, whole.w
    kept = [k for i, k in enumerate(kept) if not any(o.x == k.x and o.text == k.text and _same_place(o, k) for o in kept[:i])]
    old, extra = words(start, box), []
    for o in now:
        line = next((k for k in kept if abs(k.y + k.h / 2 - o.y - o.h / 2) < 0.6 * max(k.h, o.h)), None)
        if line and o.sure > 75 and len(o.text) > 2 and _touches(o, areas) and not any(_same_place(o, k) for k in kept) \
                and not any(_same_place(o, b) and _alike(o.text, b.text) for b in old):
            o.first = line.first
            extra.append(o)
    return kept + extra


def typed(frames: list[Path], changed, later: Path | None = None, pace: float = 0.5,
          earlier: Path | None = None) -> list[list[Word]]:
    """The text that was typed while these frames were recorded, as lines of words in the order they appeared.

    `changed(a, b)` lists the parts of the screen that differ, as fractions. A large change is a page, a menu or a
    dialog. It ends one stretch of typing, and the text that comes with it doesn't count. `later` is a picture from
    just before the next action. There are `pace` seconds between the frames.
    `earlier` is a picture from the action before.
    """
    if not available or len(frames) < 2:
        return []
    ims = [Image.open(f).convert("RGB") for f in frames]
    size = [sum(p[2] * p[3] for p in changed(a, b, True)) for a, b in zip(ims, ims[1:], strict=False)]
    kept: list[Word] = []

    def add(k: Word, n: int) -> None:
        k.first = n
        if not k.text.startswith("=") and any(o.text.startswith("=") and _same_place(o, k) for o in kept):
            return  # the result of a formula
        twin = next((o for o in kept if _same_place(o, k) and (_alike(o.text, k.text) or k.text.startswith(o.text))), None)
        if twin is None:
            kept.append(k)
        elif len(k.text) > len(twin.text):
            twin.text, twin.x, twin.w = k.text, k.x, k.w

    start = 0
    for n in range(1, len(ims) + 1):
        if n < len(ims) and size[n - 1] < 0.05:
            continue
        end = n - 1
        # Formulas give way to their result, and search boxes empty themselves, so look at the moments in between too.
        for k in range(start + 1, end + 1):
            if k == end or size[k - 1] > 0.0002:
                for word in _fresh(ims[start], ims[k], changed(ims[start], ims[k])):
                    if k == end or word.text.startswith("="):
                        add(word, k)
        start = n
    if later:
        after = Image.open(later).convert("RGB")
        if after.size == ims[-1].size and sum(p[2] * p[3] for p in changed(ims[-1], after)) < 0.05:
            kept = _complete(kept, ims[_calm(size)], after, changed)
    if earlier and kept:
        # A menu that closes uncovers what was behind it.
        past = Image.open(earlier).convert("RGB")
        if past.size == ims[-1].size:
            w, h = past.size
            old = words(past, (max(0, int(min(k.x for k in kept)) - 40), max(0, int(min(k.y for k in kept)) - 30),
                               min(w, int(max(k.x + k.w for k in kept)) + 40), min(h, int(max(k.y + k.h for k in kept)) + 30)))
            kept = [k for k in kept if not any(_same_place(o, k) and _alike(o.text, k.text) for o in old)]
    # A formula bar shows what is typed in the cell below it.
    kept = [k for k in kept if not any(o is not k and o.y > k.y + k.h and _alike(o.text, k.text) for o in kept)]
    active = [n for n, share in enumerate(size) if n >= _calm(size) and share > 0.1 * max(size[_calm(size):])]
    if active and sum(len(k.text) for k in kept) > max(40, 25 * pace * (active[-1] - active[0] + 2)):
        return []  # nobody types that fast: it was opened, chosen or pasted
    lines: list[list[Word]] = []
    for k in sorted(kept, key=lambda k: (k.first, k.y, k.x)):
        line = next((ln for ln in lines if abs(ln[0].y + ln[0].h / 2 - k.y - k.h / 2) < 0.7 * max(ln[0].h, k.h)), None)
        if line is None:
            lines.append([k])
        else:
            line.append(k)
            line.sort(key=lambda k: k.x)
    return lines


def entries(lines: list[list[Word]], sure: float = 0) -> list[list[str]]:
    """Per line, the separate things typed. Words close together belong together, words far apart are other fields."""
    def near(a: Word, b: Word) -> bool:
        return max(a.x, b.x) - min(a.x + a.w, b.x + b.w) < 1.1 * max(a.h, b.h)

    # Specks look like one or two letters. Real short words have others beside them.
    lines = [[k for k in ln if k.sure >= sure and (len(k.text) > 2 or k.text.isdigit() and len(k.text) > 1
                                                   or any(len(o.text) > 2 and near(o, k) for o in ln if o is not k))]
             for ln in lines]
    lines = [ln for ln in lines if ln]
    out = []
    for ln in lines:
        parts, last = [], None
        for k in ln:
            if last and k.x - last.x - last.w < 1.1 * max(k.h, last.h):
                parts[-1] += " " + k.text
            else:
                parts.append(k.text)
            last = k
        out.append(parts)
    return out
