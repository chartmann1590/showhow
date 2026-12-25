"""Exact text from the screen, read by Tesseract. The vision model understands pictures but overlooks small text."""
import csv
import difflib
import io
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .light import relit

available = shutil.which("tesseract") is not None
MOST_FRAMES = 16
CANCEL_ACCEPT = re.compile("[xX\u00d7\u2715\u2717][v\u221a\u2713]")  # a cross and a tick, read as letters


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


def label(im: Image.Image, x: float, y: float) -> str:
    """The words right at a point, such as the name on a button. Empty when nothing there can be read for certain."""
    w, h = im.size
    near = [k for k in words(im, (max(0, int(x) - 260), max(0, int(y) - 40), min(w, int(x) + 260), min(h, int(y) + 40)))
            if abs(k.y + k.h / 2 - y) < max(12, 0.8 * k.h)]
    at = next((k for k in near if k.x - 4 <= x <= k.x + k.w + 4), None)
    if not at:
        return ""
    row = sorted((k for k in near if abs(k.y + k.h / 2 - at.y - at.h / 2) < 0.6 * max(k.h, at.h)), key=lambda k: k.x)
    i = j = row.index(at)
    while i and row[i].x - row[i - 1].x - row[i - 1].w < 0.7 * at.h:
        i -= 1
    while j + 1 < len(row) and row[j + 1].x - row[j].x - row[j].w < 0.7 * at.h:
        j += 1
    found = row[i:j + 1]
    text = " ".join(k.text for k in found)
    return text if min(k.sure for k in found) > 80 and 2 < len(text) <= 40 else ""


def _same_place(a: Word, b: Word) -> bool:
    across = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    return across > 0.3 * min(a.w, b.w) and abs(a.y + a.h / 2 - b.y - b.h / 2) < 0.6 * max(a.h, b.h)


def _alike(a: str, b: str) -> bool:
    return a.lower() == b.lower() or difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() > 0.72


def _within(k: Word, old: Word) -> bool:
    """Whether `k` is a piece of a longer old word. The gap in "View history" isn't always seen."""
    if len(k.text) < 3 or len(old.text) <= len(k.text):
        return False
    letter = old.w / len(old.text)
    first = max(0, round((k.x - old.x) / letter))
    return _alike(old.text[first:first + len(k.text)], k.text)


def _touches(w: Word, areas: list[tuple[float, float, float, float]]) -> bool:
    return any(w.x < a[2] and a[0] < w.x + w.w and w.y < a[3] and a[1] < w.y + w.h for a in areas)


def _ends(w: Word, areas: list[tuple[float, float, float, float]]) -> bool:
    """Whether the end of a word changed. When only its middle did, the pointer was on it."""
    end = w.x + w.w - 0.3 * w.h
    return any(a[0] <= end <= a[2] and w.y < a[3] and a[1] < w.y + w.h for a in areas)


def _share(w: Word, areas: list[tuple[float, float, float, float]]) -> float:
    """How much of a word's width lies in the changed areas."""
    spans = [(max(w.x, a[0]), min(w.x + w.w, a[2])) for a in areas if w.y < a[3] and a[1] < w.y + w.h]
    return sum(1 for i in range(20) if any(a <= w.x + w.w * (i + 0.5) / 20 <= b for a, b in spans)) / 20


def _calm(size: list[float]) -> int:
    """The first frame after the last large change."""
    return next((i + 1 for i in range(len(size) - 1, -1, -1) if size[i] >= 0.05), 0)


def _fresh(before: Image.Image, after: Image.Image, parts: list) -> list[Word]:
    """Words that are in the second picture where the first one was blank, held a shorter word, or read differently."""
    w, h = after.size
    areas = [(p[0] * w - 3, p[1] * h - 3, (p[0] + p[2]) * w + 3, (p[1] + p[3]) * h + 3) for p in parts if p[1] < 0.94]
    if not areas:
        return []
    # Wide enough for the whole word when only its end is new, such as the last part of a web address.
    box = (max(0, int(min(a[0] for a in areas)) - 300), max(0, int(min(a[1] for a in areas)) - 24),
           min(w, int(max(a[2] for a in areas)) + 70), min(h, int(max(a[3] for a in areas)) + 24))
    # Window titles change by themselves.
    new = [k for k in words(after, box) if _touches(k, areas) and k.y + k.h / 2 > 0.02 * h]
    if not new:
        return []
    grey, now = (np.asarray(im.convert("L"), np.float32) for im in (before, after))
    lit = relit(grey, now)
    old, out = words(Image.fromarray(lit.clip(0, 255).astype(np.uint8)).convert("RGB") if lit is not grey else before, box), []
    grey = lit
    for k in new:
        there = next((o for o in old if _same_place(o, k)), None)
        longer = there and len(k.text) > len(there.text) and k.text.startswith(there.text) and _ends(k, areas)
        if not longer and _share(k, areas) < 0.6:
            continue  # the pointer moved off a word that was there
        if there is None:
            # Something was there that couldn't be read, such as a heading that is now highlighted.
            spot = grey[max(0, int(k.y) + 1):int(k.y + k.h), max(0, int(k.x) + 1):int(k.x + k.w)]
            if spot.size and np.ptp(spot) > 60:
                continue
        elif not longer and (_alike(there.text, k.text) or len(k.text) < 4 or _within(k, there)):
            continue
        out.append(k)
    # Small words are easily taken for something that was there. Between two new ones on a line, they are new as well.
    for k in new:
        if k not in out:
            beside = [o for o in out if abs(o.y + o.h / 2 - k.y - k.h / 2) < 0.6 * max(o.h, k.h)]
            if any(o.x < k.x for o in beside) and any(o.x > k.x for o in beside):
                out.append(k)
    return out


def _submitted(kept: list[Word], start: list[Word], now: list[Word]) -> None:
    """A box that is empty again, with what was in it now in a list, was sent. The list shows all of it."""
    def line(of: Word, among: list[Word]) -> list[Word]:
        near = sorted((o for o in among if abs(o.y + o.h / 2 - of.y - of.h / 2) < 0.6 * max(o.h, of.h)), key=lambda o: o.x)
        out = [of]
        for o in near:
            if o.x > of.x and o.x - out[-1].x - out[-1].w < 1.1 * max(o.h, out[-1].h):
                out.append(o)
        return out

    for k in list(kept):
        whole = line(k, kept)
        said = " ".join(o.text for o in whole).lower()
        if len(whole) < 2 or any(_same_place(o, p) and _alike(o.text, p.text) for o in now for p in whole):
            continue
        for o in now:
            full = line(o, now)
            text = " ".join(p.text for p in full)
            longer = 0 < len(text) - len(said) <= 30 and text.lower().startswith(said)
            better = len(full) == len(whole) and text.lower() != said and _alike(text, said)  # the pointer hid a letter
            if o.text.lower() == k.text.lower() and (longer or better) \
                    and min(p.sure for p in full) > 75 and not any(_same_place(o, p) and _alike(o.text, p.text) for p in start):
                for p, q in zip(whole, full, strict=False):
                    p.text, p.sure = q.text, q.sure
                for p in full[len(whole):]:
                    kept.append(Word(p.text, p.sure, k.x + p.x - o.x, k.y, p.w, k.h, k.first))
                break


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

    pushed: list[Word] = []
    start = 0
    for n in range(1, len(ims) + 1):
        if n < len(ims) and size[n - 1] < 0.05:
            continue
        end = n - 1
        # Formulas give way to their result, and search boxes empty themselves, so look at the moments in between too.
        seen: list[Word] = []
        for k in range(start + 1, end + 1):
            if k == end or size[k - 1] > 0.0002:
                fresh = _fresh(ims[start], ims[k], changed(ims[start], ims[k]))
                for word in fresh:
                    # A suggestion after the text moves along while someone types.
                    if any(o.text == word.text and abs(o.y - word.y) < 0.6 * word.h and word.x - o.x > word.h for o in seen):
                        pushed.append(word)
                    elif k == end or word.text.startswith("="):
                        add(word, k)
                seen += fresh
        start = n
    if kept:
        w, h = ims[-1].size
        box = (max(0, int(min(k.x for k in kept)) - 60), max(0, int(min(k.y for k in kept)) - 90),
               min(w, int(max(k.x + k.w for k in kept)) + 260), min(h, int(max(k.y + k.h for k in kept)) + 260))
        _submitted(kept, words(ims[0], box), words(ims[-1], box))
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
        if kept and past.size == ims[-1].size:
            # Not every word can be read every time. Where the picture is as it was, nothing was typed.
            was, now = (np.asarray(im.convert("L"), np.float32) for im in (past, ims[-1]))
            def spot(k: Word) -> tuple:
                return slice(int(k.y), int(k.y + k.h) + 1), slice(int(k.x), int(k.x + k.w) + 1)
            kept = [k for k in kept if not (np.ptp(now[spot(k)]) > 60 and np.abs(was[spot(k)] - now[spot(k)]).mean() < 6)]
    kept = [k for k in kept if not any(_same_place(o, k) and o.text == k.text for o in pushed)]
    # While someone types in a cell, buttons to cancel and accept it appear next to the formula bar.
    kept = [k for k in kept if not CANCEL_ACCEPT.fullmatch(k.text)]
    # A formula bar shows what is typed in the cell below it.
    kept = [k for k in kept if not any(o is not k and o.y > k.y + k.h and _alike(o.text, k.text) for o in kept)]
    active = [n for n, share in enumerate(size) if n >= _calm(size) and share > 0.1 * max(size[_calm(size):])]
    if active and sum(len(k.text) for k in kept) > max(40, 25 * pace * (active[-1] - active[0] + 2)):
        return []  # nobody types that fast: it was opened, chosen or pasted
    lines: list[list[Word]] = []
    for k in sorted(kept, key=lambda k: (k.first, k.y, k.x)):
        line = next((ln for ln in lines if ln[0].first == k.first
                     and abs(ln[0].y + ln[0].h / 2 - k.y - k.h / 2) < 0.7 * max(ln[0].h, k.h)), None)
        if line is None:
            lines.append([k])
        else:
            line.append(k)
            line.sort(key=lambda k: k.x)
    # A box that empties itself is used again and again. Only what goes on beside the earlier words is the same line.
    out: list[list[Word]] = []
    for ln in lines:
        same = next((o for o in out if abs(o[0].y + o[0].h / 2 - ln[0].y - ln[0].h / 2) < 0.7 * max(o[0].h, ln[0].h)
                     and not any(a.x < b.x + b.w and b.x < a.x + a.w for a in o for b in ln)), None)
        if same is None:
            out.append(ln)
        else:
            same.extend(ln)
            same.sort(key=lambda k: k.x)
    return out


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


def line(im: Image.Image, box: tuple[int, int, int, int]) -> tuple[str, float]:
    """The one line of text in a small part of the picture and how sure it is, or nothing when it can't be read well.

    Fields have borders and a blinking caret, which look like letters at the edges.
    """
    if not available:
        return "", 0.0
    box = (max(0, box[0]), max(0, box[1]), min(im.width, box[2]), min(im.height, box[3]))
    part = ImageOps.grayscale(im.crop(box))
    if np.median(np.asarray(part)) < 110:
        part = ImageOps.invert(part)
    part = ImageOps.autocontrast(part)
    part = part.resize((part.width * 3, part.height * 3), Image.LANCZOS)
    part = ImageOps.expand(part, 30, int(np.median(np.asarray(part))))
    png = io.BytesIO()
    part.save(png, "PNG")
    try:
        out = subprocess.run(["tesseract", "-", "-", "--psm", "7", "tsv"], input=png.getvalue(), capture_output=True,
                             timeout=60, env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/local/bin:/usr/bin:/bin"}).stdout
    except (subprocess.SubprocessError, OSError):
        return "", 0.0
    found = []
    for row in csv.DictReader(io.StringIO(out.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip().strip("|[]{}_")
        if text and float(row["conf"]) > 0:
            found.append((text, float(row["conf"])))
    # An arrow or a bullet beside the field, and the caret after the text.
    while found and not any(c.isalnum() for c in found[0][0]):
        found.pop(0)
    if len(found) > 1 and found[0][0] in "vy" and found[1][0][0].isupper():
        found.pop(0)  # the arrow that folds a group open and shut
    while len(found) > 1 and (found[-1][0] in "Il1|" or not any(c.isalnum() for c in found[-1][0])) and found[-1][1] < 90:
        found.pop()
    if not found or sum(c for _, c in found) / len(found) < 60:
        return "", 0.0
    return " ".join(t for t, _ in found), sum(c for _, c in found) / len(found)


def around(im: Image.Image, box: tuple[int, int, int, int]) -> tuple[str, float]:
    """The same line, read together with what is around it. That goes better when a pointer or a caret touches it.

    A word that goes on far behind the end is typed text together with what comes after it.
    """
    x0, y0, x1, y1 = box
    end = x1 + (y1 - y0) / 2
    found = [k for k in words(im, (max(0, x0 - 40), max(0, y0 - 30), min(im.width, x1 + 40), min(im.height, y1 + 30)))
             if x0 < k.x + k.w / 2 < x1 and k.x + k.w < end and y0 < k.y + k.h / 2 < y1 and any(c.isalnum() for c in k.text)]
    if not found:
        return "", 0.0
    found.sort(key=lambda k: k.x)
    return " ".join(k.text for k in found), sum(k.sure for k in found) / len(found)


def clearest(looks: list[tuple[str, float]]) -> str:
    """The best of several readings of one line. A reading that lacks a word, or the last letters, is out."""
    most = max((len(t.split()) for t, _ in looks), default=0)
    looks = [k for k in looks if k[0] and len(k[0].split()) == most]
    longest = max((len(t) for t, _ in looks), default=0)
    return max((k for k in looks if len(k[0]) >= longest - 1), key=lambda k: k[1], default=("", 0.0))[0]
