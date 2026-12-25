"""Turns an uploaded recording into a guide. One job at a time, resumable after a restart."""
import collections
import difflib
import json
import re
import secrets
import shutil
import threading
import time
import traceback
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import ai, db, drive, keys, media, notify, ocr, problems, storage, youtube
from .config import config
from .light import relit
from .pointer import blobs

_wake = threading.Event()
_stop = threading.Event()
# Share of the progress bar each stage takes.
STAGES = {"fetching": (0.00, 0.06), "converting": (0.06, 0.15),
          "listening": (0.15, 0.20), "finding": (0.20, 0.27), "watching": (0.27, 0.75),
          "writing": (0.75, 0.90), "captioning": (0.90, 1.00)}


def folder(rec_id: str) -> Path:
    return config.rec_dir / rec_id


def enqueue(rec_id: str) -> None:
    db.update(rec_id, status="queued", stage="", progress=0, eta=None, error=None)
    _wake.set()


def start() -> threading.Thread:
    db.run("UPDATE recordings SET status='queued' WHERE status='processing'")
    _stop.clear()
    t = threading.Thread(target=_loop, name="pipeline", daemon=True)
    t.start()
    return t


def stop() -> None:
    _stop.set()
    _wake.set()


def _loop() -> None:
    while not _stop.is_set():
        job = db.one("SELECT * FROM recordings WHERE status='queued' ORDER BY updated LIMIT 1")
        if not job:
            _sweep()
            _wake.wait(20)
            _wake.clear()
            continue
        try:
            process(job)
        except Deleted:
            shutil.rmtree(folder(job["id"]), ignore_errors=True)
        except Exception as exc:
            traceback.print_exc()
            known = isinstance(exc, (media.MediaError, ai.AIError, drive.DriveError))
            message = str(exc) if known else "Something went wrong while making this guide. Try again."
            db.update(job["id"], status="failed", error=message)
            if not known:
                problems.server_error("Making a guide failed", exc)
            notify.send(job["user_id"], "failed", "Your guide needs attention", f"{job['title']}: {message}", job["id"])


def _sweep() -> None:
    """Drop uploads that were abandoned more than two days ago."""
    for r in db.rows("SELECT id FROM recordings WHERE status='uploading' AND updated<?", time.time() - 2 * 86400):
        shutil.rmtree(folder(r["id"]), ignore_errors=True)
        db.run("DELETE FROM recordings WHERE id=?", r["id"])


class Deleted(Exception):
    pass


class Progress:
    def __init__(self, rec_id: str):
        self.id, self.last, self.stage = rec_id, 0.0, ""

    def __call__(self, stage: str, fraction: float = 0.0) -> None:
        now = time.time()
        if stage == self.stage and now - self.last < 0.7:
            return
        if not db.one("SELECT 1 FROM recordings WHERE id=?", self.id):
            raise Deleted
        self.last, self.stage = now, stage
        a, b = STAGES[stage]
        db.update(self.id, status="processing", stage=stage, progress=round(a + (b - a) * fraction, 4))


MANY = 150  # with more moments than this, typing that was read with certainty isn't looked at as well
QUICK = 60  # guides with more moments than this are written by the faster model
SHEET_W, PANEL_H = 1024, 408


def _changed(b: Image.Image, a: Image.Image, light: bool = False) -> list[list[float]]:
    """The separate parts of the screen that differ between two pictures, as fractions, the largest first.

    Parts that only became darker or lighter don't count, unless `light` is set.
    """
    cell = 8
    w, h = b.width // cell * cell, b.height // cell * cell
    x, y = (np.asarray(im.convert("L").crop((0, 0, w, h)), np.int16) for im in (b, a))
    if not light:
        x = relit(x, y)
    diff = (np.abs(x - y) > 20).reshape(h // cell, cell, w // cell, cell).sum((1, 3)) >= 4
    found = sorted(blobs(diff, 2), key=lambda s: -int(diff[s[1]:s[3], s[0]:s[2]].sum()))
    return [[x0 * cell / b.width, y0 * cell / b.height, (x1 - x0) * cell / b.width, (y1 - y0) * cell / b.height]
            for x0, y0, x1, y1 in found]


def _closeup(im: Image.Image, box: list[float], ring: tuple | None = None, outline: list | tuple = ()) -> Image.Image:
    """Cut a region out at full resolution, with some surroundings, sized for half the sheet."""
    w, h = SHEET_W // 2 - 4, PANEL_H
    cx, cy = (box[0] + box[2] / 2) * im.width, (box[1] + box[3] / 2) * im.height
    scale = max(1.0, box[2] * im.width * 1.15 / w, box[3] * im.height * 1.15 / h)
    scale = min(scale, im.width / w, im.height / h) if min(im.width / w, im.height / h) >= 1 else 1.0
    cw, ch = min(im.width, w * scale), min(im.height, h * scale)
    x, y = min(max(0, cx - cw / 2), im.width - cw), min(max(0, cy - ch / 2), im.height - ch)
    part = im.crop((int(x), int(y), int(x + cw), int(y + ch)))
    for o in outline:
        pad = 5 * scale
        ImageDraw.Draw(part).rectangle(
            [o[0] * im.width - x - pad, o[1] * im.height - y - pad, (o[0] + o[2]) * im.width - x + pad,
             (o[1] + o[3]) * im.height - y + pad], outline=(0, 110, 255), width=max(2, int(2 * scale)))
    if ring:
        d = ImageDraw.Draw(part)
        rx, ry, r = ring[0] * im.width - x, ring[1] * im.height - y, 24 * scale
        d.ellipse([rx - r, ry - r, rx + r, ry + r], outline=(255, 40, 20), width=max(3, int(3 * scale)))
    return part.resize((w, h), Image.LANCZOS) if part.size != (w, h) else part


STRIP_H = 192


def _strip(im: Image.Image, box: list[float], ring: tuple | None = None, outline: list | tuple = ()) -> Image.Image:
    """A wide, enlarged slice, so that small typed text is easy to read."""
    w, h = SHEET_W, STRIP_H
    scale = max(im.width * 0.34 / w, box[2] * im.width * 1.1 / w, (box[3] * im.height + 24) / h)
    cw, ch = min(im.width, w * scale), min(im.height, h * scale)
    x = min(max(0, (box[0] + box[2] / 2) * im.width - cw / 2), im.width - cw)
    y = min(max(0, (box[1] + box[3] / 2) * im.height - ch / 2), im.height - ch)
    part = im.crop((int(x), int(y), int(x + cw), int(y + ch)))
    for o in outline:
        ImageDraw.Draw(part).rectangle(
            [o[0] * im.width - int(x) - 4, o[1] * im.height - int(y) - 4, (o[0] + o[2]) * im.width - int(x) + 4,
             (o[1] + o[3]) * im.height - int(y) + 4], outline=(0, 110, 255), width=2)
    if ring:
        px, py, r = ring[0] * im.width - int(x), ring[1] * im.height - int(y), 14 * max(1, scale)
        ImageDraw.Draw(part).ellipse([px - r, py - r, px + r, py + r], outline=(255, 40, 20), width=2)
    k = min(w / part.width, h / part.height)
    return part.resize((round(part.width * k), round(part.height * k)), Image.LANCZOS)


CLOSE = 10.0  # seconds of video looked at closely for typing, to keep memory use small


def _check_typing(video: Path, m: media.Moment, tmp: Path) -> None:
    """Find text that grew letter by letter, and read it. Without recorded keys, only that counts as typed."""
    spans = [(max(0.0, a - 0.4), b + 0.6) for a, b in media.typed_spans(m)]
    if m.kind == "change" and not spans and (_keyed(m) or m.extra.get("typed")):
        spans = [(m.before, m.after)]
    grew, places, done = [], [], 0.0
    for start, end in spans:
        start = max(start, done)
        while start < end - 0.2:
            shots = media.grey(video, start, min(end, start + CLOSE), keys.RATE)
            for box, n in keys.typed_areas(shots):
                grew.append(_read_line(video, shots, n, box, start, tmp))
                h, w = shots[n].shape
                places.append([box[0] / w, box[1] / h, (box[2] - box[0]) / w, (box[3] - box[1]) / h])
            done = min(end, start + CLOSE)
            start += CLOSE - 1
    if not spans:
        return
    if m.kind == "change":
        m.extra["grew"] = bool(grew or media.typed_spans(m))
    if places:
        x, y, w, h = m.extra["where"] = max(places, key=lambda p: p[2])
        # Someone can click a window to bring it to the front, and then type somewhere else.
        m.extra["apart"] = m.x is not None and not (x - 0.05 < m.x < x + w + 0.08 and y - 0.05 < m.y < y + h + 0.05)
    lines: list[str] = []
    for text in filter(None, grew):
        if any(keys.around(line, text) for line in lines):
            continue  # the same line, read together with what is next to it or shown a second time
        # Someone who pauses and goes on makes the same line longer.
        whole = keys.join(lines[-1], text) if lines else None
        lines = [*lines[:-1], whole] if whole else [*lines, text]
    m.extra["grown"] = list(dict.fromkeys(lines))


def _read_line(video: Path, shots: list[np.ndarray], n: int, box: tuple[int, int, int, int], start: float, tmp: Path) -> str:
    x0, y0, x1, y1 = box[0] - 6, box[1] - 4, box[2] + 6, box[3] + 4
    times = []
    for k in (n, n - keys.RATE // 2):  # half a second apart, so the caret is hidden in one of them
        if k >= 0 and not keys.differs(shots[max(0, k - 1)], shots[n], box):
            times.append(start + max(0, k - 0.5) / keys.RATE)
        elif k == n:
            times.append(start + n / keys.RATE)  # the last letter has only just appeared
    # The pointer often stays on a field while someone types. Look again when it has moved on.
    first, bare = start + n / keys.RATE, False
    for i, shot in enumerate(media.grey(video, first, first + 4, 2)):
        if shot.shape == shots[n].shape and keys.uncovered(shots[n], shot, box):
            times.append(first + (i + 0.4) / 2)
            bare = True
            break
    looks = [(Image.fromarray(shots[n]).convert("RGB"), 1.0)]
    for t in times:
        with Image.open(media.frame(video, t, tmp / "grown.jpg", 2560)) as im:
            looks.append((im.convert("RGB"), im.width / shots[n].shape[1]))
    boxes = [tuple(round(v * big) for v in (x0, y0, x1, y1)) for _, big in looks]
    found = [read(im, b) for (im, _), b in zip(looks, boxes, strict=True) for read in (ocr.line, ocr.around)]
    best = ocr.clearest(found)
    # A pointer can look like a word of its own, so the picture without it wins.
    text, sure = max(found[-2:], key=lambda f: f[1])
    return text if bare and sure > 85 and len(text.split()) >= len(best.split()) - 1 else best


def _guessed(m: media.Moment) -> bool:
    """It looked like typing at first, but nothing shows that it was."""
    return m.extra.get("grew") is False and not m.extra.get("read")


def _typed_area(m: media.Moment, parts: list[list[float]]) -> list[float] | None:
    """The part of the screen to enlarge when the keyboard was used, or None when more than some text changed."""
    if m.extra.get("where") and _by_keyboard(m):
        return m.extra["where"]
    if not _by_keyboard(m) or m.weight > (0.08 if "fill" in m.extra else 0.06):
        return None
    parts = [p for p in parts if p[1] < 0.9 and p[3] < 0.4]  # not the status bar, nor a column that lit up
    if m.extra.get("typed"):
        parts = [m.extra["typed"], *(p for p in parts if abs(p[1] - m.extra["typed"][1]) < 0.12)]
    if not parts:
        return None
    x, y = min(p[0] for p in parts), min(p[1] for p in parts)
    box = [x, y, max(p[0] + p[2] for p in parts) - x, max(p[1] + p[3] for p in parts) - y]
    return box if box[2] < 0.7 and box[3] < 0.3 else parts[0] if parts[0][3] < 0.3 else None


def _read_typing(video: Path, m: media.Moment, tmp: Path, then: media.Moment | None = None,
                 last: media.Moment | None = None) -> None:
    """Read what was typed during a moment. A small vision model notices that something was typed, not all of what."""
    if m.extra.get("grown"):
        m.extra["read"] = [[t] for t in m.extra["grown"]][:12]
        m.extra["certain"] = [t for t in m.extra["grown"] if len(t) <= 80][:16]
        return
    if not (ocr.available and (_keyed(m) or m.after - m.before > 1.5)):
        return
    shots = media.frames(video, m.before, m.after, ocr.MOST_FRAMES, tmp / "typing")
    later = media.frame(video, then.before, tmp / "typing" / "later.jpg", 2560) if then and then.before > m.after else None
    earlier = media.frame(video, last.before, tmp / "typing" / "earlier.jpg", 2560) if last and last.before < m.before else None
    lines = ocr.typed(shots, _changed, later, (m.after - m.before) / max(1, len(shots) - 1), earlier)
    if m.x is not None and len(lines) == 1 and len(lines[0]) == 1:
        # One small word right where the pointer was. It didn't appear, the pointer left it.
        word = lines[0][0]
        with Image.open(shots[0]) as im:
            x, y = m.x * im.width, m.y * im.height
        if word.w < 2.5 * max(word.h, 14) and word.x - 14 < x < word.x + word.w and word.y - 14 < y < word.y + word.h:
            lines = []
    if m.kind == "change" and not m.extra.get("grew"):
        # Numbers in cells are too short to see them grow. Other text that is suddenly there is a tooltip, a list or a preview.
        words = [e for ln in ocr.entries(lines) for e in ln]
        if m.weight > 0.02 or any(not e[:1].isdigit() or len(e) > 12 for e in words):
            lines = []
    m.extra["read"] = ocr.entries(lines)[:12]
    m.extra["certain"] = [e for ln in ocr.entries(lines, 75) for e in ln if len(e) <= 80][:16]


def _was_read(m: media.Moment) -> str:
    if not m.extra.get("read"):
        return ""
    text = "; ".join(", ".join(ln) for ln in m.extra["read"])[:400]
    return (f' Text recognition found this newly typed text, line by line: "{text}". It is reliable, except for letters '
            "hidden by the mouse pointer. Give all of it in the instruction, and say which fields it goes into.")


def _listed(things: list[str]) -> str:
    bold = [f"**{t}**" for t in things]
    return bold[0] if len(bold) == 1 else f"{', '.join(bold[:-1])} and {bold[-1]}"


def _is_plain(m: media.Moment) -> bool:
    return bool(m.extra.get("certain")) and _by_keyboard(m) and "fill" not in m.extra and m.weight < 0.03


def _plain_typing(m: media.Moment, app: str) -> dict:
    """The note for a stretch of typing that needs no picture to understand."""
    things = m.extra["certain"]
    return {"app": app, "control": "", "what_changed": "The text appeared.", "new_text": ", ".join(things), "useful": True,
            "title": f"Type {things[0]}"[:80] + (" and more" if len(things) > 1 else ""),
            "instruction": f"Type {_listed(things)}" + (", one field after another." if len(things) > 1 else ".")}


def _look(sheet: Path, m: media.Moment, previous: str, said: str) -> dict:
    seen = ai.look(sheet, _hint(m) + _was_read(m) + m.extra.get("window", ""), previous, said)
    if m.extra.get("certain") and _by_keyboard(m):
        return {**seen, "useful": True, "new_text": "; ".join(", ".join(ln) for ln in m.extra["read"])}
    if _guessed(m):
        # The model sees words on the screen and says they were typed. They were only shown.
        claim = re.match(r"\W*(type|enter|write|input|fill)\b", seen["title"].lower())
        return {**seen, "new_text": "", "useful": seen["useful"] and not claim, "untrue": bool(claim)}
    if m.extra.get("strip") and not seen.get("new_text", "").strip():
        parts = [sheet.with_name("strip-before.jpg"), sheet.with_name("strip-after.jpg")]
        with Image.open(sheet) as im:
            for i, part in enumerate(parts):
                top = i * (STRIP_H + 24) + 24
                im.crop((0, top, im.width, top + STRIP_H)).save(part, quality=92)
        typed = ai.new_text(*parts)
        if 2 <= len(typed) <= 120:
            seen = {**seen, "new_text": typed, "what_changed": f"The text {typed} appeared.", "useful": True,
                    "title": f"Type {typed}"[:80], "instruction": f"Type **{typed}**."}
    return seen


def _by_keyboard(m: media.Moment) -> bool:
    return _keyed(m) and not _guessed(m)


def _keyed(m: media.Moment) -> bool:
    """The first impression, from where the pointer was and how the screen changed."""
    return m.kind == "typing" or "fill" in m.extra or \
        m.kind == "change" and bool(m.extra.get("keyboard") or m.extra.get("typed") and m.x is None)


def _sheet(before: Path, after: Path, m: media.Moment, dst: Path, during: Path | None = None) -> Path:
    """One picture with everything the vision model needs.

    It rescales whatever it is given to about a megapixel, so two full screens cost twice the time and
    still blur small labels. The sheet holds the whole screen afterwards plus two sharp close-ups.
    """
    b, a = Image.open(before).convert("RGB"), Image.open(after).convert("RGB")
    full_h = min(round(SHEET_W * a.height / a.width), 640)
    full = a.resize((round(full_h * a.width / a.height), full_h), Image.LANCZOS)
    sheet = Image.new("RGB", (SHEET_W, full_h + PANEL_H + 48), "white")
    d = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(media.FONTS / "Onest-SemiBold.ttf"), 17)
    click = m.x is not None
    spot = [m.x - 0.01, m.y - 0.01, 0.02, 0.02] if click else m.box or [0, 0, 1, 1]
    parts = [p for p in (_changed(b, a) if b.size == a.size else []) if p[2] * p[3] < 0.6][:3]
    if m.extra.get("typed") and not _guessed(m) and (m.kind == "typing" or m.extra.get("keyboard") or not click) and \
            not m.extra.get("where"):
        parts = [m.extra["typed"]]  # side panels change too while someone types, and only distract
    changed = next((c for c in (*parts[:1], m.box) if c and c[2] * c[3] < 0.6), spot)
    drop = m.extra.get("to")
    if drop:
        changed = [drop[0] - 0.01, drop[1] - 0.01, 0.02, 0.02]
    # One small change right beside the pointer says more than what happens to be under it.
    m.extra["beside"] = bool(click and parts and parts[0][2] * parts[0][3] < 0.02 and sum(p[2] * p[3] for p in parts) < 0.03
                             and parts[0][1] - 0.02 < m.y < parts[0][1] + parts[0][3] + 0.02)
    area = _typed_area(m, parts)
    m.extra["strip"] = bool(area)
    if area:
        if during:
            # Enter or Tab puts the text away and moves on to the next field, which then looks like the one that was used.
            typed = Image.open(during).convert("RGB")
            if sum(p[2] * p[3] for p in _changed(typed, a)) > 0.002:
                a = typed
                area = _typed_area(m, [p for p in _changed(b, a) if p[2] * p[3] < 0.6][:3]) or area
        return _typing_sheet(b, a, area, m, dst)
    top = PANEL_H + 24
    d.text((6, 1), "BEFORE (close-up)", (190, 20, 0), font)
    d.text((SHEET_W // 2 + 10, 1), "AFTER (close-up)", (0, 90, 160), font)
    sheet.paste(_closeup(b, spot, (m.x, m.y) if click else None), (0, 24))
    sheet.paste(_closeup(a, changed, drop, parts), (SHEET_W // 2 + 4, 24))
    d.text((6, top + 1), "AFTER (whole screen)", (0, 90, 160), font)
    sheet.paste(full, (0, top + 24))
    sheet.save(dst, quality=92)
    return dst


def _overlap(p: list[float], q: list[float]) -> bool:
    return all(p[i] < q[i] + q[i + 2] and q[i] < p[i] + p[i + 2] for i in (0, 1))


def _typing_sheet(b: Image.Image, a: Image.Image, area: list[float], m: media.Moment, dst: Path) -> Path:
    """The same slice of the screen before and after typing, one above the other, so new text stands out."""
    fresh = [p for p in _changed(b, a) if p[2] * p[3] < 0.03 and p[1] < 0.9 and _overlap(p, area)][:3]
    rows = [("BEFORE (close-up)", (190, 20, 0), b), ("AFTER (close-up)", (0, 90, 160), a)]
    full_h = min(round(SHEET_W * a.height / a.width), 640)
    sheet = Image.new("RGB", (SHEET_W, len(rows) * (STRIP_H + 24) + 24 + full_h), "white")
    d, font = ImageDraw.Draw(sheet), ImageFont.truetype(str(media.FONTS / "Onest-SemiBold.ttf"), 17)
    for i, (label, colour, im) in enumerate(rows):
        y = i * (STRIP_H + 24)
        d.text((6, y + 1), label, colour, font)
        ring = (m.x, m.y) if im is b and "fill" in m.extra and not m.extra.get("apart") else None
        sheet.paste(_strip(im, area, ring, fresh if im is a else ()), (0, y + 24))
    y = len(rows) * (STRIP_H + 24)
    d.text((6, y + 1), "AFTER (whole screen)", (0, 90, 160), font)
    sheet.paste(a.resize((round(full_h * a.width / a.height), full_h), Image.LANCZOS), (0, y + 24))
    sheet.save(dst, quality=92)
    return dst


def _beside(m: media.Moment) -> str:
    return (" The only thing that changed is in the blue outline, on the same row. That is the control they used, even if "
            "something else is closer to the circle.") if m.extra.get("beside") else ""


def _read_label(m: media.Moment, pictures: list[Path]) -> None:
    """Read the name of what was clicked. The pointer often covers it, so an earlier picture may show it better."""
    if not ocr.available or m.x is None or _by_keyboard(m):
        return
    for picture in pictures:
        with Image.open(picture) as im:
            if text := ocr.label(im.convert("RGB"), m.x * im.width, m.y * im.height):
                m.extra["label"] = text
                return


def _named(m: media.Moment) -> str:
    return f' Text recognition reads "{m.extra["label"]}" right at that spot.' if m.extra.get("label") else ""


def _edge(m: media.Moment) -> str:
    """Small icons at the edge of the screen say little to the model. What happened next says more."""
    if m.y > 0.955 and m.weight > 0.08:
        return (" That is the very bottom of the screen, so most likely the taskbar or the Dock: the user opened or "
                "switched to the window that is in front in the AFTER pictures. Name its app, and do not mention a menu.")
    if m.y < 0.02 and m.weight < 0.08:
        return " That is the title bar of a window. Clicking an empty part of it only brings the window to the front."
    return ""


def _window(picture: Path) -> str:
    """The title of the window that fills the screen names its app, which small models like to guess."""
    if not ocr.available:
        return ""
    with Image.open(picture) as im:
        w, h = im.size
        title, sure = ocr.line(im.convert("RGB"), (round(w * 0.012), 0, round(w * 0.45), max(20, round(h * 0.024))))
    if sure < 75 or not re.search(r"\w \W \w", title) or len(title) < 6:
        return ""
    return f' The title of the window that fills the screen reads "{title[:100]}". Other windows can be in front of it.'


def _hint(m: media.Moment) -> str:
    if _guessed(m):
        where = ("the mouse pointer was at the red circle in the BEFORE close-up when the screen changed, so that is probably "
                 "what the user clicked." + _named(m) + _beside(m)) if m.x is not None and not m.extra.get("keyboard") else \
            "the screen changed, and the exact input was not captured, so work it out from the pictures."
        return where + " The user did not type anything: text that is new was opened or shown, so never say to type or enter it."
    if "to" in m.extra:
        return ("the user pressed the mouse on what is inside the red circle in the BEFORE close-up, dragged it, and let go "
                "at the red circle in the AFTER close-up. Say what was dragged and where it was dropped. It may be files "
                "dropped into another window, an item moved in a list, a range of text or cells that was selected, a slider, "
                "or a window that was moved."
                + _named(m))
    if m.kind == "click" and not m.extra.get("apart"):
        verb = "double-clicked" if m.extra.get("double") else \
            "right-clicked" if m.extra.get("button") == "right" else "clicked"
        then = " Then they typed." if "fill" in m.extra else ""
        return (f"the user {verb} the control inside the red circle in the BEFORE close-up." +
                _named(m) + _beside(m) + _edge(m) + then)
    if m.extra.get("strip"):
        did = ("the user clicked inside the red circle and then used the keyboard." if "fill" in m.extra
               and not m.extra.get("apart") else
               "the user used the keyboard, so do not say they clicked.")
        return (did + " The close-ups show the same place before and after. What is new is outlined in blue. Text that "
                "is not in the BEFORE close-up was typed: copy it exactly into new_text, and say in the title and instruction "
                "what to type and where. Text that was there before is not new. If no text is new, say what the key press did.")
    if m.kind == "typing":
        return "the user typed on the keyboard. Copy the new text in the blue outline letter by letter."
    if m.kind == "shortcut":
        return f"the user pressed {m.keys}."
    if m.extra.get("typed") and (m.extra.get("keyboard") or m.x is None):
        return ("the user typed on the keyboard, in the blue outline of the AFTER close-up. Copy the new text there letter by "
                "letter and give it in the title and instruction. Ignore toolbars and side panels.")
    if m.extra.get("keyboard"):
        return ("the mouse did not move since the previous step, so the user most likely used the keyboard. If new text "
                "appeared in the blue outline, they typed it: copy it letter by letter. Otherwise they pressed a key "
                "such as Enter, Tab or Escape, or a shortcut. Describe what it did. Do not say they clicked. Toolbars and "
                "side panels often change by themselves, so do not name a button in them.")
    if m.x is not None:
        return ("the mouse pointer was at the red circle in the BEFORE close-up when the screen changed, "
                "so that is most likely the control the user clicked.") + _named(m) + _beside(m)
    b = m.box or [0, 0, 1, 1]
    if b[2] * b[3] > 0.5:
        return "most of the screen changed."
    side = "left" if b[0] + b[2] / 2 < 0.36 else "right" if b[0] + b[2] / 2 > 0.64 else "centre"
    level = "top" if b[1] + b[3] / 2 < 0.36 else "bottom" if b[1] + b[3] / 2 > 0.64 else "middle"
    return f"the screen changed around the {level} {side}. The exact input was not captured, so work it out from the pictures."


def _how(m: media.Moment) -> str:
    if _guessed(m):
        return "input unknown" if m.x is None or m.extra.get("keyboard") else "probably a click"
    if "to" in m.extra:
        return "dragged"
    if m.kind == "click" and "fill" in m.extra:
        return "typed text" if m.extra.get("apart") else "clicked, then typed"
    return {"click": "double-click" if m.extra.get("double") else f"{m.extra.get('button', 'left')} click",
            "typing": "typed text", "shortcut": f"pressed {m.keys}",
            "change": "clicked, then typed" if "fill" in m.extra else "keyboard" if m.extra.get("keyboard") else
            "probably a click" if m.x is not None else "input unknown"}[m.kind]


def _ignorable(m: media.Moment, useful: bool, said: str, typed: str = "") -> bool:
    """The model sometimes calls a real page change unimportant, so it may only drop small, unnarrated ones."""
    if _by_keyboard(m) and typed.strip():
        return False
    if m.extra.get("strip") and m.kind != "click" and not useful and not said:
        return True  # looked at closely, and nothing was typed
    if m.extra.get("keyboard") and not m.extra.get("typed") and m.weight < 0.008:
        # Some key was pressed and little happened: anything written about it would be a guess.
        return m.kind == "change" and not said
    return m.kind == "change" and not useful and not said and m.weight < 0.003


def process(job: dict) -> None:
    rec_id, path = job["id"], folder(job["id"])
    began, step, memory = time.time(), Progress(rec_id), Memory(path)
    events = json.loads(job["events"] or "[]")
    crop = json.loads(job["crop"]) if job["crop"] else None
    raw, video = path / "raw.bin", path / "video.mp4"

    # 0. A video from a link.
    origin = json.loads(job["origin"]) if job.get("origin") else None
    if not raw.exists():
        storage.local(rec_id)
    need = 2 * raw.stat().st_size if raw.exists() else 2 * video.stat().st_size if video.exists() else storage.GB
    if not storage.make_room(need):
        raise media.MediaError("There isn't enough free space on the server for this video. Try again when there is more.")
    if origin and not raw.exists() and not video.exists():
        step("fetching")
        origin |= youtube.fetch(origin["id"], path, lambda p: step("fetching", p))
        db.update(rec_id, origin=origin, title=origin["title"])
        job = {**job, "title": origin["title"]}

    # 1. A clean, seekable video. The upload is deleted once this exists.
    if raw.exists():
        step("converting")
        tmp = path / "video.tmp.mp4"
        media.normalise(raw, tmp, crop, job["duration"], lambda p: step("converting", p))
        tmp.replace(video)
        raw.unlink()
    if not video.exists():
        raise media.MediaError("The recording is missing. Record it again.")
    info = media.probe(video, "mov")
    db.update(rec_id, duration=info["duration"], width=info["width"], height=info["height"])
    media.frame(video, min(1.0, info["duration"] / 2), path / "poster.jpg", 960)

    # 2. Narration, when there is any.
    speech, warning = [], None
    step("listening")
    if info["audio"] and config.whisper_url:
        wav = path / "audio.wav"
        try:
            if media.extract_audio(video, wav):
                parts = media.split_speech(wav)
                for i, (a, b) in enumerate(parts):
                    step("listening", i / len(parts))
                    piece = media.cut_audio(wav, a, b, path / "piece.wav") if len(parts) > 1 else wav
                    speech += [{**s, "start": s["start"] + a, "end": s["end"] + a}
                               for s in memory.ask(f"speech {a:.1f}", lambda piece=piece: ai.transcribe(piece))]
        except Exception as exc:  # a guide without narration is still a good guide
            print(f"pipeline: narration skipped for {rec_id}: {exc}", flush=True)
            warning = "What you said couldn't be transcribed, so this guide only uses what was on screen."
        finally:
            wav.unlink(missing_ok=True)
            (path / "piece.wav").unlink(missing_ok=True)
    db.update(rec_id, transcript=speech)

    # 3. The moments that matter.
    step("finding")
    moments = media.find_moments(video, info["duration"], events, config.max_steps, lambda p: step("finding", p))
    if not moments:
        mid = info["duration"] / 2
        moments = [media.Moment(mid, mid, "change", before=0.0, after=mid)]

    # 4. Look at each one.
    tmpdir = path / "tmp"
    tmpdir.mkdir(exist_ok=True)
    notes, previous, missed = [], "", 0
    try:
        started, fresh = time.time(), len(memory.known)
        for i, m in enumerate(moments):
            step("watching", i / len(moments))
            looked = len(memory.known) - fresh
            if looked >= 3:
                left = len(moments) - i
                pace = (time.time() - started) / looked
                db.update(rec_id, eta=time.time() + left * pace + len(moments) * (3 if len(moments) > QUICK else 9)
                          + info["duration"] * 0.15 + 40)
            before = media.frame(video, m.before, tmpdir / "before.jpg")
            after = media.frame(video, m.after, tmpdir / "after.jpg")
            during = m.extra.get("during")
            if during and _by_keyboard(m) and m.before < during < m.after:
                during = media.frame(video, during, tmpdir / "during.jpg")
            else:
                during = None
            _check_typing(video, m, tmpdir)
            _read_typing(video, m, tmpdir, moments[i + 1] if i + 1 < len(moments) else None,
                         moments[i - 1] if i else None)
            sheet = _sheet(before, after, m, tmpdir / "sheet.jpg", during)
            settled = moments[i - 1].after if i else 0.0
            _read_label(m, [before, media.frame(video, settled, tmpdir / "settled.jpg")] if settled < m.before else [before])
            m.extra["window"] = _window(after)
            nxt = moments[i + 1].t if i + 1 < len(moments) else info["duration"]
            said = " ".join(s["text"] for s in speech if s["end"] > m.t - 2.5 and s["start"] < min(nxt, m.t + 6))
            try:
                seen = memory.ask(f"look {m.t:.3f} {m.end:.3f} {m.kind}",
                                  lambda sheet=sheet, m=m, said=said, last=previous:
                                  _plain_typing(m, notes[-1]["app"]) if len(moments) > MANY and notes and _is_plain(m)
                                  else _look(sheet, m, last, said))
            except ai.BadAnswer:
                missed += 1
                if missed > max(3, len(moments) // 10):
                    raise
                continue  # one unreadable moment must not cost the whole guide
            if not (seen["title"].strip() and seen["instruction"].strip()):
                continue  # nothing to say about it, and an empty note tempts the writer to invent one
            if seen.get("untrue"):
                continue
            if len(moments) > 1 and _ignorable(m, seen["useful"], said, seen.get("new_text", "")):
                continue
            notes.append({**seen, "n": len(notes) + 1, "how": _how(m), "said": said, "m": m})
            previous = seen["title"]
        if not notes:
            raise media.MediaError("Nothing seemed to happen in this recording. Record the task again and try once more.")

        # 5. Write it up.
        step("writing")
        opening = [s for s in speech if s["start"] < min(120, info["duration"] / 4)]
        if len(opening) > 3 and not all(n["useful"] for n in notes[:3]):
            # Tutorials often start with a preview of what is to come. It isn't something to do yet.
            begins = memory.ask("intro", lambda: ai.intro(opening))
            notes = [n for n in notes if n["useful"] or n["m"].end > begins] or notes
        notes = _fold(notes) or notes
        ai.unload(config.vision_model)
        told = " ".join(s["text"] for s in speech)
        about = memory.ask(f"about {len(notes)}", lambda: ai.overview(notes, told))
        steps, size = [], 8
        for i in range(0, len(notes), size):
            step("writing", (i + 1) / (len(notes) + 1))
            batch = notes[i:i + size]
            last = steps[-1]["title"] if steps else ""
            try:
                written = memory.ask(f"write {batch[0]['m'].t:.3f} {batch[-1]['m'].t:.3f} {len(notes)}",
                                     lambda batch=batch, last=last: ai.refine(batch, about["title"], last, len(notes) > QUICK))
            except ai.BadAnswer:
                written = []  # the notes themselves are good enough to stand in
            steps += _assemble(written, batch)
        _add_sections(steps, about["title"])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        ai.unload(config.text_model, config.vision_model)

    shots = path / "shots"
    shutil.rmtree(shots, ignore_errors=True)
    shots.mkdir()
    for s in steps:
        s["shot"] = take_shot(rec_id, s["id"], s["shot_t"])
    doc = {**about, "apps": _apps(notes), "steps": steps}

    # 6. Captions and the finished video.
    step("captioning")
    media.write_subtitles(doc, info["duration"], path)
    media.captioned_video(video, path / "captioned.mp4", doc, events, info, lambda p: step("captioning", p))
    step("captioning", 1)
    title = job["title"] if db.get_setting(f"named:{rec_id}") else about["title"]
    doc["title"] = title
    rev = (db.one("SELECT rev FROM recordings WHERE id=?", rec_id) or {"rev": 0})["rev"] + 1
    db.update(rec_id, title=title, doc=doc, status="ready", stage="", progress=1, eta=None, error=warning, rev=rev, video_rev=rev)
    (path / "progress.jsonl").unlink(missing_ok=True)
    storage.wake()
    print(f"pipeline: {rec_id} ready, {len(steps)} steps from {info['duration']:.0f}s in {time.time() - began:.0f}s", flush=True)
    if len(steps) > 40:  # a long PDF takes a while, so have it waiting
        from . import render
        author = db.one("SELECT name FROM users WHERE id=?", job["user_id"])["name"]
        render.prepare(db.one("SELECT * FROM recordings WHERE id=?", rec_id), doc, author, "pdf")
    notify.send(job["user_id"], "ready", "Your guide is ready", f"{title}, {len(steps)} step{'s' * (len(steps) != 1)}", rec_id)


class Memory:
    """Answers the AI already gave for a recording, so a restart or an outage doesn't cost hours of work."""

    def __init__(self, folder: Path):
        self.path, self.known = folder / "progress.jsonl", {}
        if self.path.exists():
            for line in self.path.read_text("utf-8").splitlines():
                try:
                    key, value = json.loads(line)
                    self.known[key] = value
                except ValueError:
                    pass  # cut off halfway through writing

    def ask(self, key: str, question):
        if key not in self.known:
            self.known[key] = question()
            with open(self.path, "a", encoding="utf-8") as f:
                f.write("\n" + json.dumps([key, self.known[key]]))
        return self.known[key]


def _add_sections(steps: list[dict], goal: str) -> None:
    """Give a long guide headings. Short guides read better without."""
    for s in steps:
        s["section"] = ""
    if len(steps) < 25:
        return
    size, previous, last = 45, "", -9
    for i in range(0, len(steps), size):
        batch = [(n + 1, steps[n]["title"]) for n in range(i, min(len(steps), i + size))]
        try:
            found = ai.sections(batch, goal, previous)
        except ai.BadAnswer:
            continue
        for f in sorted(found, key=lambda f: f["first_step"]):
            n, title = f["first_step"] - 1, f["title"].strip().rstrip(".")
            apart = last < 0 or n - last >= (8 if len(steps) > 100 else 4)
            if i <= n < i + len(batch) and title and title != previous and apart:
                steps[n]["section"], previous, last = title, title, n
    first = next((s for s in steps if s["section"]), None)
    if first and first is not steps[0]:
        steps[0]["section"], first["section"] = first["section"], "" if steps.index(first) < 4 else first["section"]


def take_shot(rec_id: str, step_id: str, t: float) -> str:
    name = f"{step_id}-{int(t * 1000)}.jpg"
    dst = folder(rec_id) / "shots" / name
    dst.parent.mkdir(exist_ok=True)
    if not dst.exists():
        media.frame(storage.local(rec_id), t, dst)
    return name


KINDS = set("""a an the menu submenu button field option options box tab text entry helper drop down dropdown section dialog area
input bar icon list link item cell label to in on of""".split())


def _same_control(a: str, b: str) -> bool:
    """"Song title field" and "Song title" are one thing. "Cell B3" and "cell B4" are not."""
    p, q = (set(re.findall(r"\w+", s.lower())) for s in (a, b))
    p, q = p - KINDS or p, q - KINDS or q
    return bool(p) and p == q


def _fold(notes: list[dict]) -> list[dict]:
    """Put moments about one thing together. People linger, point and explain, so a tutorial shows a button many times.

    Pressing one button twice, or typing two things into one field, stays apart: only what the model called
    unimportant, and typing that continues, joins the note before it.
    """
    out: list[dict] = []
    for n in notes:
        text = n.get("new_text", "").strip()
        if not n["useful"] and not n["control"].strip() and not text and n["said"]:
            continue  # talk over an unchanged screen
        last = out[-1] if out else None
        old = last.get("new_text", "").strip() if last else ""
        gap = n["m"].t - last["parts"][-1]["m"].end if last else 99
        grown = len(old) > 5 and len(text) > len(old) and gap < 3 and old.lower() in text.lower()  # whatever the field is called
        if last and (grown or _same_control(last["control"], n["control"])) and gap < 30:
            if old and text:
                # Correcting or continuing within seconds is still the same typing.
                soon = gap < 8 and not (n["useful"] and last["useful"])
                join = soon or _mentions(text.lower(), old) or _mentions(old.lower(), text)
            elif text:
                join = "open" not in last["title"].lower()  # clicked into a field, then typed
            else:
                join = not n["useful"] or not last["useful"]
            if join:
                best = n if len(text) > len(old) or (not old and n["useful"] and not last["useful"]) else last
                out[-1] = {**best, "parts": [*last["parts"], n], "useful": last["useful"] or n["useful"],
                           "said": last["said"] if n["said"] in last["said"] else f"{last['said']} {n['said']}".strip()}
                continue
        out.append({**n, "parts": [n]})
    return [{**n, "n": i + 1} for i, n in enumerate(out)]


def _assemble(written: list[dict], notes: list[dict]) -> list[dict]:
    """Tie the written steps back to real moments. Every note is used exactly once, whatever the model says."""
    by_n = {n["n"]: n for n in notes}
    used: set[int] = set()
    out = []
    for w in written:
        ids = sorted({i for i in w["from"] if i in by_n and i not in used})
        if not ids:
            continue
        group = [by_n[i] for i in ids]
        if not all(_same_action(_parts(a)[-1]["m"], b["m"]) or _from_menu(a, b) or _aside(a, b)
                   for a, b in zip(group, group[1:], strict=False)):
            continue  # two separate actions squeezed into one step: keep them apart, below
        used.update(ids)
        out.append((w, group))
    for n in notes:
        if n["n"] not in used:
            out.append(({"title": n["title"], "instruction": n["instruction"], "result": "", "tip": "",
                         "caption": n["title"]}, [n]))
    out = [(_whole_sentence(_honest(w, group)), group) for w, group in out]
    return [_step(_with_text(w, group), [p for n in group for p in _parts(n)])
            for w, group in _skip_browsing(_join_twins(_join_menus(sorted(out, key=lambda s: s[1][0]["m"].t))))]


SELECTING = re.compile(r"\W*(select|highlight|pick|hover|point|preview|view|click)\b", re.I)
TYPING = re.compile(r"\W*(type|enter|input|write|fill in|add the (word|text))\b", re.I)


THINGS = re.compile(r"\b(slide|file|folder|image|picture|photo|song|video|document|message|email|thumbnail|item|track)s?\b", re.I)


def _only_selects(w: dict, group: list[dict]) -> bool:
    """Choosing one of many things, with nothing done to it yet."""
    if not SELECTING.match(w["title"]) or \
            re.search(r"\b(multiple|several|all|both|menu|tab|button|box|open)\b", w["title"], re.I):
        return False
    if re.match(r"\W*click\b", w["title"], re.I) and not re.search(r"\bselect|highlight", w["instruction"], re.I):
        return False
    return not any(n["said"] or n.get("new_text", "").strip() or _by_keyboard(p["m"]) or p["m"].weight > 0.3
                   or p["m"].extra.get("double") or "to" in p["m"].extra or p["m"].extra.get("button") == "right"
                   for n in group for p in _parts(n))


def _thing(w: dict) -> str:
    """What was chosen: the last such word, as in "Select the 'Photo ideas' folder"."""
    return ([m.group(1).lower() for m in THINGS.finditer(w["title"])] or [""])[-1]


def _skip_browsing(steps: list[tuple[dict, list[dict]]]) -> list[tuple[dict, list[dict]]]:
    """People click through a list until they find the right one. Only the last choice, the one they go on with, matters."""
    out: list[tuple[dict, list[dict]]] = []
    for w, group in steps:
        if out:
            old, before = out[-1]
            gap = _parts(group[0])[0]["m"].t - _parts(before[-1])[-1]["m"].end
            if gap < 12 and _only_selects(old, before) and \
                    _only_selects(w, group) and _thing(old) == _thing(w) != "":
                out.pop()
        out.append((w, group))
    return out


def _honest(w: dict, group: list[dict]) -> dict:
    """The writer may only say "type" when something was typed, or when the user said so."""
    if not (TYPING.match(w["title"]) or re.search(r"\btype \W*[\w\"'*]", w["instruction"], re.I)):
        return w
    if any(_by_keyboard(p["m"]) or p["m"].kind in ("typing", "shortcut") for n in group for p in _parts(n)) or \
            re.search(r"\b(typ|enter|writ|fill)", " ".join(n["said"] for n in group), re.I):
        return w
    note = group[-1]
    return {**w, "title": note["title"], "instruction": note["instruction"], "caption": note["title"], "tip": ""}


NO_VERB = re.compile(r"\s*\*\*[^*]+\*\*\s+"
                     r"((?:button|option|tab|field|icon|menu|link|box|checkbox|label)\s+)?(to|in|on|at)\b", re.I)


BOLD_VERB = re.compile(r"\s*\*\*(click|double-click|right-click|select|choose|type|press|open|enter|drag)\*\*\s", re.I)


def _whole_sentence(w: dict) -> dict:
    """The writer sometimes starts with the name of the button and forgets to say what to do with it.

    Or it makes the verb bold, and puts the name of the button between quotes.
    """
    if found := BOLD_VERB.match(w["instruction"]):
        rest = w["instruction"][found.end():]
        if "**" not in rest:
            rest = re.sub(r'"([^"*]{1,60})"', r"**\1**", rest, count=1)
        return {**w, "instruction": f"{found[1]} {rest}"}
    found = NO_VERB.match(w["instruction"])
    if not found:
        return w
    return {**w, "instruction": f"Click {'the ' if found[1] else ''}{w['instruction'].strip()}"}


def _parts(note: dict) -> list[dict]:
    return note.get("parts") or [note]


def _mentions(said: str, text: str) -> bool:
    """Whether the text is there already. Letters may differ, because the pointer can hide one from the reader."""
    if text.lower() in said:
        return True
    if any(c.isdigit() for c in text):
        return False
    near = said.replace("'", " ").replace('"', " ").replace(".", " ").replace(",", " ").split()
    return all(difflib.get_close_matches(word, near, 1, 0.75) for word in text.lower().split())


def _nearly(said: str, text: str) -> bool:
    """Whether the writer gave this text already, with a letter or a word read differently."""
    quoted = re.findall(r"[\"“'‘*]{1,3}([^\"”*]{4,200}?)[\"”'’*]{1,3}(?=\W|$)", said)
    return any(difflib.SequenceMatcher(None, q.lower(), text.lower()).ratio() > 0.72 and
               re.findall(r"\d+", q) == re.findall(r"\d+", text) for q in quoted)


def _with_text(w: dict, notes: list[dict]) -> dict:
    """What was typed is the one thing a reader can't guess, so it must survive the rewriting."""
    said = re.sub(r"[*\s]+", " ", f"{w['title']} {w['instruction']}").lower()
    missing = [t for n in notes for t in n["m"].extra.get("certain", []) if _by_keyboard(n["m"]) and not _mentions(said, t)]
    # Reading the same field twice can give the whole and a piece of it.
    read = [t.lower() for n in notes for t in n["m"].extra.get("certain", [])]
    missing = [t for t in missing if not any(t.lower() != o and t.lower() in o for o in read)
               and not _nearly(w["instruction"], t)]
    if missing:
        return {**w, "instruction": f"{w['instruction'].strip()} Type {_listed(list(dict.fromkeys(missing)))}."}
    for n in notes:
        if n["m"].extra.get("certain"):
            continue
        text = n.get("new_text", "").strip()
        if _by_keyboard(n["m"]) and 0 < len(text) <= 120 and re.sub(r"\s+", " ", text).lower() not in said:
            w = {**w, "instruction": f"{w['instruction'].strip()} Type **{' '.join(text.split())}**."}
    return w


def _same_action(a: media.Moment, b: media.Moment) -> bool:
    """Clicking a field then typing, or opening a list then choosing from it, is one step. Clicks far apart are not."""
    p, q = a.extra.get("typed"), b.extra.get("typed")
    if p and q and (q[1] > p[1] + p[3] + 0.05 or p[1] > q[1] + q[3] + 0.05):
        return False  # two different fields
    if a.weight > 0.3 and not b.extra.get("keyboard"):
        return False  # a new page or view is where a step ends
    typed = b.kind in ("typing", "shortcut") or b.extra.get("keyboard") or (b.kind == "change" and b.end - b.t > 1.2)
    return typed or b.t - a.end < 2.0


def _aside(a: dict, b: dict) -> bool:
    """The model saw nothing new here while the person was talking, so the writer may cover it with the step before."""
    return not b.get("useful", True) and bool(b.get("said")) and b["m"].t - _parts(a)[-1]["m"].end < 20


def _from_menu(a: dict, b: dict) -> bool:
    """Opening a menu and choosing from it reads best as one step."""
    opened = re.search(r"\b(re)?open\w*\b.*\b(menu|submenu|drop-?down)\b", f"{a['what_changed']} {a['title']}".lower())
    clicked = b["m"].x is not None and b["m"].kind in ("click", "change") and not b["m"].extra.get("keyboard")
    return bool(opened) and clicked and b["m"].t - a["m"].end < 8


def _join_twins(steps: list[tuple[dict, list[dict]]]) -> list[tuple[dict, list[dict]]]:
    """Two steps in a row with one title are one step, unless each did something of its own."""
    out: list[tuple[dict, list[dict]]] = []
    for w, notes in steps:
        if out:
            first, before = out[-1]
            same = first["title"].strip().lower() == w["title"].strip().lower()
            idle = not all(n.get("useful", True) for n in before + notes)
            if same and idle and notes[0]["m"].t - _parts(before[-1])[-1]["m"].end < 20:
                keep = max(first, w, key=lambda s: len(s["instruction"]))
                out[-1] = ({**keep, "tip": first["tip"] or w["tip"]}, before + notes)
                continue
        out.append((w, notes))
    return out


def _pointed(m: media.Moment) -> bool:
    """Whether the pointer shows where this happened. While someone types, it may be resting anywhere."""
    if m.x is None or m.extra.get("apart"):
        return False
    if m.kind != "change" or not m.extra.get("keyboard"):
        return True
    x, y, w, h = m.extra.get("typed") or m.box or (0, 0, 1, 1)
    return x - 0.03 <= m.x <= x + w + 0.03 and y - 0.03 <= m.y <= y + h + 0.03


def _join_menus(steps: list[tuple[dict, list[dict]]]) -> list[tuple[dict, list[dict]]]:
    """The writer often leaves "open the menu" as a step of its own."""
    out: list[tuple[dict, list[dict]]] = []
    for w, notes in steps:
        if out and _from_menu(out[-1][1][-1], notes[0]):
            first, before = out.pop()
            opening = re.split(r"(?<=[.!])\s", first["instruction"].strip())[0]
            w = {**w, "instruction": f"{opening} {w['instruction'].strip()}", "tip": w["tip"] or first["tip"]}
            notes = before + notes
        out.append((w, notes))
    return out


def _title(text: str, notes: list[dict]) -> str:
    """Sentence case, keeping names that appear on screen. The writer drifts into Title Case on long guides."""
    words = text.strip().rstrip(".").split()
    if len(words) < 3 or any(w[0].islower() and len(w) > 3 for w in words):
        return " ".join(words)
    names = set(re.findall(r"\w+", " ".join(f"{n['control']} {n['app']}" for n in notes)))
    return " ".join(w if i == 0 or not w.istitle() or w.strip(".,:") in names else w.lower() for i, w in enumerate(words))


def _apps(notes: list[dict]) -> list[str]:
    """The programs used, without the names the model came up with once or twice."""
    count = collections.Counter(n["app"].strip() for n in notes if n["app"].strip())
    return [a for a, k in count.most_common(6) if k >= max(2, 0.1 * len(notes))] or [a for a, _ in count.most_common(1)]


def _step(w: dict, notes: list[dict]) -> dict:
    ms = [n["m"] for n in notes]
    clicks = [m for m in ms if _pointed(m)]
    # A click is clearest just before it lands; typing and other changes are clearest once finished.
    lead = clicks[0] if clicks and ms[-1].x is not None else ms[-1]
    if len(notes) > 1 and _from_menu(notes[-2], notes[-1]):
        lead = ms[-1]  # the open menu, with the chosen item marked
    # A small change after a pointer move is usually typing into the field that was clicked.
    typed = lead.extra.get("apart") or lead.kind == "change" and (lead.extra.get("keyboard") or lead.end - lead.t > 1.2)
    click = lead.x is not None and not typed
    # After typing, still point at the field that was clicked.
    at = lead if click else clicks[-1] if clicks else None
    lead.box = lead.extra.get("where") or lead.box
    box = lead.box if not at and lead.box and lead.box[2] * lead.box[3] < 0.35 else None
    return {"id": secrets.token_hex(4), "title": _title(w["title"], notes), "instruction": w["instruction"].strip(),
            "result": w["result"].strip(), "tip": w["tip"].strip(), "caption": (w["caption"] or w["title"]).strip().rstrip("."),
            "start": round(ms[0].t, 2), "end": round(ms[-1].end, 2), "shot_t": round(lead.before if click else lead.after, 2),
            "marker": [round(at.x, 4), round(at.y, 4)] if at else None,
            "box": [round(float(v), 4) for v in box] if box else None}


def rerender(rec_id: str) -> None:
    """Rebuild captions and the captioned video after edits, in the background."""
    def work() -> None:
        rec = db.one("SELECT * FROM recordings WHERE id=?", rec_id)
        try:
            doc, path = json.loads(rec["doc"]), folder(rec_id)
            info = {"width": rec["width"], "height": rec["height"], "duration": rec["duration"]}
            media.captioned_video(storage.local(rec_id), path / "captioned.mp4", doc, json.loads(rec["events"] or "[]"), info,
                                  lambda p: db.run("UPDATE recordings SET progress=? WHERE id=?", p, rec_id))
            db.run("UPDATE recordings SET stage='', progress=1, video_rev=? WHERE id=?", rec["rev"], rec_id)
        except Exception:
            traceback.print_exc()
            db.run("UPDATE recordings SET stage='', progress=1 WHERE id=?", rec_id)

    db.run("UPDATE recordings SET stage='rendering', progress=0 WHERE id=?", rec_id)
    threading.Thread(target=work, daemon=True).start()
