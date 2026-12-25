"""Recognise typing by how it looks. Letters are added one after another at the end of a line, and they stay.

A page, a menu or a preview shows all its text at once, and a mouse pointer that moves along a line leaves nothing behind.
This works where the text itself can't be read, such as in a small field with a coloured outline.
"""
import difflib
import re

import numpy as np

from .pointer import blobs

CELL = 4
RATE = 12  # pictures a second that `typed_areas` needs


def _apart(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """How much two grey pictures differ, without the wrap-around of small numbers."""
    return np.maximum(a, b) - np.minimum(a, b)


def _is_text(part: np.ndarray) -> bool:
    """Letters go from light to dark and back many times. A progress bar or a highlight doesn't."""
    if part.shape[0] < 5 or part.shape[1] < 5 or np.ptp(part) < 50:
        return False
    dark = part > (int(part.min()) + int(part.max())) / 2
    turns = np.abs(np.diff(dark.astype(np.int8), axis=1)).sum(1).max()
    return bool(turns >= 2)


def _shown(final: np.ndarray, earlier: np.ndarray) -> float:
    """Which part of the letters was visible before. It compares outlines, so a row that lights up makes no difference."""
    now = np.abs(np.diff(final.astype(np.int16), axis=1)) > 30
    then = np.abs(np.diff(earlier.astype(np.int16), axis=1)) > 12
    return float(then[now].mean()) if now.sum() >= 12 else 0.0


def _in_order(ims: list[np.ndarray], chain: dict) -> bool:
    """Typed letters weren't there before, and the ones to the right are still missing while someone types.

    A tooltip, a fading page or a label that the pointer passes shows its text at once, or had it all along.
    """
    x0, y0, x1, y1 = chain["box"]
    final = chain["now"][y0:y1]
    if _shown(final[:, x0:x1], chain["was"][y0:y1, x0:x1]) > 0.6:
        return False
    if chain["pushed"] > chain["steps"] / 2:
        return True  # other text made room for it, letter by letter
    ahead = [_shown(final[:, edge + 6:x1], ims[n][y0:y1, edge + 6:x1]) for n, edge in chain["path"] if x1 - edge > 24]
    return not ahead or float(np.median(ahead)) < 0.5


def _pushed(now: np.ndarray, before: np.ndarray) -> int:
    """How far the text at the end of a changed area moved to the right, because someone typed in front of it. 0 if it didn't."""
    height, width = now.shape
    shortest = max(24, height)
    best, least = 0, 0.6
    for step in range(3, min(width - shortest, 6 * height) + 1):
        tail = before[:, :width - step]
        still = (_apart(now[:, :width - step], tail) > 60).mean()
        moved = (_apart(now[:, step:], tail) > 60).mean()
        # It can move by half a pixel, so it doesn't have to be exactly the same.
        if still > 0.05 and moved < least * still and _is_text(tail):
            best, least = step, moved / still
    return best


def typed_areas(shots: list[np.ndarray]) -> list[tuple[tuple[int, int, int, int], int]]:
    """Where text grew letter by letter, as (x0, y0, x1, y1), and in which picture it was complete.

    The pictures are grey and follow each other closely.
    """
    if len(shots) < 3:
        return []
    h, w = (n // CELL * CELL for n in shots[0].shape)
    ims = [s[:h, :w] for s in shots]
    tall = max(28, h // 14)
    chains: list[dict] = []
    for n in range(1, len(ims)):
        diff = _apart(ims[n], ims[n - 1]) > 30
        cells = diff.reshape(h // CELL, CELL, w // CELL, CELL).sum((1, 3)) >= 2
        if not cells.any() or cells.mean() > 0.04:
            continue  # nothing, or a page, a menu or a video
        for b in blobs(cells, 3):
            x0, y0, x1, y1 = (v * CELL for v in b)
            if y1 - y0 > tall:
                continue
            push = _pushed(ims[n][y0:y1, x0:x1], ims[n - 1][y0:y1, x0:x1])
            x1 = x0 + push if push else x1  # only the new letters, not the text that made room for them
            if x1 - x0 > w // 4:
                continue
            for c in chains:
                a = c["box"]
                same_line = min(y1, a[3]) - max(y0, a[1]) > 0.5 * min(y1 - y0, a[3] - a[1])
                if not same_line or c["n"] == n or not 2 < x1 - a[2] < w // 5 or x0 > a[2] + 16 or x0 < a[2] - 48:
                    continue
                left = ims[n][a[1]:a[3], a[0]:max(a[0] + 4, a[2] - 12)]
                was = c["now"][a[1]:a[3], a[0]:max(a[0] + 4, a[2] - 12)]
                if (_apart(left, was) > 40).mean() > 0.06:
                    continue  # what was there is gone again: a pointer
                c.update(box=(min(x0, a[0]), min(y0, a[1]), x1, max(y1, a[3])), n=n, now=ims[n], steps=c["steps"] + 1,
                         pushed=c["pushed"] + bool(push))
                c["path"].append((n, x1))
                c["rows"].append((y0, y1))
                break
            else:
                chains.append({"box": (x0, y0, x1, y1), "n": n, "now": ims[n], "was": ims[n - 1], "steps": 1,
                               "path": [(n, x1)], "rows": [(y0, y1)], "pushed": int(bool(push))})
    out = []
    for c in chains:
        x0, y0, x1, y1 = c["box"]
        new, old = c["now"][y0:y1, x0:x1], c["was"][y0:y1, x0:x1]
        if c["steps"] >= 3 and x1 - x0 >= 2 * (y1 - y0) and _is_text(new) and (_apart(new, old) > 30).any(0).mean() > 0.4 and \
                _in_order(ims, c):
            pushed = c["pushed"] > c["steps"] / 2
            if pushed:  # every change shows a whole line, so one that is taller has something else in it
                y0, y1 = (int(v) for v in np.median(c["rows"], axis=0))
            out.append(_whole(ims, (x0, y0, x1, y1), c["n"], pushed))
    return out


def _whole(ims: list[np.ndarray], box: tuple[int, int, int, int], n: int, pushed: bool) -> \
        tuple[tuple[int, int, int, int], int]:
    """The first letter can blend in with the caret, and the last ones can come together. Take the line up to its ends.

    With `pushed`, text that was there before comes right behind the caret, so only the first word is completed.
    """
    x0, y0, x1, y1 = box
    for k in range(n + 1, min(n + RATE // 2, len(ims))):
        if (_apart(ims[k][y0:y1, x0:max(x0 + 4, x1 - 12)], ims[n][y0:y1, x0:max(x0 + 4, x1 - 12)]) > 40).mean() > 0.02:
            break  # sent off, or put away
        n = k
    row = ims[n][y0:y1]
    ink = np.abs(row - np.median(row[:, x0:x1])) > 35
    drawn = ink.any(0) & (ink.mean(0) < 0.9)  # the border of a field runs from top to bottom
    border = ink.mean(0) >= 0.9
    space = 3 if pushed else max(6, round(0.45 * (y1 - y0)))

    def reach(x: int, step: int) -> int:
        end, gap = x, 0
        while 0 <= x < row.shape[1] and gap <= space and not (border[x] and abs(x - end) > 3):
            gap = 0 if drawn[x] else gap + 1
            end = x if drawn[x] else end
            x += step
        return end

    if pushed:
        return (min(x0, reach(x0 + 2, -1)), y0, x1 - 4, y1), n
    return (min(x0, reach(x0 + 2, -1)), y0, max(x1, reach(x1 - 3, 1) + 1), y1), n


def differs(a: np.ndarray, b: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """Whether more than a caret changed in that part of the screen."""
    x0, y0, x1, y1 = box
    return bool((_apart(a[y0:y1, x0:x1], b[y0:y1, x0:x1]) > 40).any(0).sum() > 4)


def uncovered(shot: np.ndarray, later: np.ndarray, box: tuple[int, int, int, int]) -> bool:
    """Whether the same line is still there, and only something small such as the pointer has left it."""
    x0, y0, x1, y1 = box
    changed = np.flatnonzero((_apart(shot[y0:y1, x0:x1], later[y0:y1, x0:x1]) > 40).any(0))
    return 4 < len(changed) and np.ptp(changed) < 1.5 * (y1 - y0) and np.ptp(changed) < 0.4 * (x1 - x0)


def around(line: str, text: str) -> bool:
    """Whether the text is that line with other words before it or in the middle. Typing only adds words at the end."""
    a, b = ([re.sub(r"\W", "", w.lower()) for w in t.split()] for t in (line, text))
    rest = iter(b)
    return len(a) > 1 and len(b) > len(a) and b[:len(a)] != a and all(w in rest for w in a)


def join(old: str, new: str) -> str | None:
    """One text from two looks at the same typing, or None when they are different texts."""
    a, b = old.split(), new.split()
    p, q = ([re.sub(r"\W", "", w.lower()) for w in words] for words in (a, b))
    if "".join(p) in "".join(q):
        return new
    if "".join(q) in "".join(p):
        return old
    if len(a) == len(b) and re.findall(r"\d+", old) == re.findall(r"\d+", new) and \
            difflib.SequenceMatcher(None, "".join(p), "".join(q)).ratio() > 0.9:
        return new  # one letter read differently
    # The last word was perhaps half typed. What comes before it is the start of the second look.
    for cut in (0, 1):
        for n in range(min(len(p) - cut, len(q)), 1, -1):
            if p[len(p) - cut - n:len(p) - cut] == q[:n]:
                return " ".join(a[:len(a) - cut - n] + b)
    return None
