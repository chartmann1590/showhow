"""Find the mouse pointer in a screen recording, whatever it looks like.

Pointers differ between systems, themes and sizes, so their pictures are learned from the recording. When
only the pointer moves, two small spots change: where it was and where it is. The same picture appears in
both, on top of whatever is behind it. Those pictures are then searched for in the moments that matter.
"""
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SIZE = 56  # largest pointer, in pixels of the working frame
MAX_WIDTH = 1600


@dataclass
class Sprite:
    pixels: np.ndarray
    mask: np.ndarray
    votes: int = 1
    spectra: dict = field(default_factory=dict, repr=False)

    @property
    def tip(self) -> tuple[float, float]:
        """Where it points, from its top left corner: the tip of an arrow or hand, the middle of a text cursor."""
        h, w = self.mask.shape
        if h > 2.1 * w:
            return w / 2, h / 2
        top = np.where(self.mask[:max(2, h // 9)].any(0))[0]
        return float(top.mean()) if len(top) else 1.0, 1.0


def blobs(mask: np.ndarray, gap: int = 3) -> list[tuple[int, int, int, int]]:
    """Bounding boxes (x0, y0, x1, y1) of groups of nearby pixels, for masks with few pixels set."""
    todo = {(int(y), int(x)) for y, x in zip(*np.where(mask), strict=True)}
    out = []
    while todo:
        stack = [todo.pop()]
        ys, xs = [], []
        while stack:
            y, x = stack.pop()
            ys.append(y)
            xs.append(x)
            near = [(y + a, x + b) for a in range(-gap, gap + 1) for b in range(-gap, gap + 1) if (y + a, x + b) in todo]
            todo.difference_update(near)
            stack += near
        out.append((min(xs), min(ys), max(xs) + 1, max(ys) + 1))
    return out


def _any_of(wanted: list[int]) -> str:
    """An ffmpeg expression that picks these frames. Nested in pairs, as ffmpeg refuses more than 100 levels."""
    runs: list[list[int]] = []
    for i in wanted:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    terms = [f"between(n\\,{a}\\,{b})" for a, b in runs]
    while len(terms) > 1:
        terms = [f"({'+'.join(terms[i:i + 2])})" for i in range(0, len(terms), 2)]
    return terms[0]


def frames(video: Path, fps: int, wanted: list[int], size: tuple[int, int]):
    """Yield (index, grey frame) for some frames of the video resampled to `fps`, in one pass."""
    wanted = sorted(set(wanted))
    if not wanted:
        return
    w, h = size
    pick = _any_of(wanted)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
                          f"fps={fps},select='{pick}',scale={w}:{h}:flags=area,format=gray", "-fps_mode", "passthrough",
                          "-frames:v", str(len(wanted)), "-f", "rawvideo", "pipe:1"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        for i in wanted:
            raw = p.stdout.read(w * h)
            if len(raw) < w * h:
                return
            yield i, np.frombuffer(raw, np.uint8).reshape(h, w)
    finally:
        p.stdout.close()
        p.wait()


def working_size(width: int, height: int) -> tuple[int, int]:
    k = min(1.0, MAX_WIDTH / width)
    return round(width * k / 2) * 2, round(height * k / 2) * 2


def _cut(a: np.ndarray, b: np.ndarray, box: tuple[int, int, int, int]) -> Sprite | None:
    """The pointer as seen in frame `a`, given frame `b` where it has moved away."""
    x0, y0, x1, y1 = box
    now, bare = a[y0:y1, x0:x1].astype(np.int16), b[y0:y1, x0:x1].astype(np.int16)
    mask = np.abs(now - bare) > 24
    if mask.sum() < 20:
        return None
    ys, xs = np.where(mask)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    if not (8 <= y1 - y0 <= SIZE and 3 <= x1 - x0 <= SIZE):
        return None
    return Sprite(now[y0:y1, x0:x1], mask[y0:y1, x0:x1])


def _same(a: Sprite, b: Sprite) -> bool:
    if abs(a.mask.shape[0] - b.mask.shape[0]) > 4 or abs(a.mask.shape[1] - b.mask.shape[1]) > 4:
        return False
    best = 255.0
    h, w = max(a.mask.shape[0], b.mask.shape[0]) + 6, max(a.mask.shape[1], b.mask.shape[1]) + 6

    def place(s: Sprite, dy: int, dx: int):
        px, mk = np.zeros((h, w), np.int16), np.zeros((h, w), bool)
        sh, sw = s.mask.shape
        px[dy:dy + sh, dx:dx + sw], mk[dy:dy + sh, dx:dx + sw] = s.pixels, s.mask
        return px, mk

    pa, ma = place(a, 3, 3)
    for dy in range(0, h - b.mask.shape[0] + 1):
        for dx in range(0, w - b.mask.shape[1] + 1):
            pb, mb = place(b, dy, dx)
            both = ma & mb
            if both.sum() > 0.7 * max(ma.sum(), mb.sum()):
                best = min(best, float(np.abs(pa - pb)[both].mean()))
    return best < 22


def learn(video: Path, fps: int, moves: list[tuple[int, list[tuple[float, float, float, float]]]],
          size: tuple[int, int]) -> list[Sprite]:
    """`moves` holds (frame index, the two changed boxes as fractions) for steps where only the pointer moved."""
    w, h = size
    by_index = dict(moves)
    found: list[Sprite] = []
    last = (-9, None)
    for i, frame in frames(video, fps, [j for k in by_index for j in (k - 1, k)], size):
        if i in by_index and last[0] == i - 1:
            pad = 5
            boxes = [(max(0, int(b[0] * w) - pad), max(0, int(b[1] * h) - pad),
                      min(w, int(b[2] * w) + pad), min(h, int(b[3] * h) + pad)) for b in by_index[i]]
            for old, new in (boxes, boxes[::-1]):
                a, b = _cut(last[1], frame, old), _cut(frame, last[1], new)
                # Only the pointer looks the same in both places and has some detail of its own.
                if a and b and min(a.pixels[a.mask].std(), b.pixels[b.mask].std()) > 30 and _same(a, b):
                    found += [a, b]
        last = (i, frame)
    kept: list[Sprite] = []
    for s in sorted(found, key=lambda s: -int(s.mask.sum())):
        twin = next((k for k in kept if _same(k, s)), None)
        if twin:
            twin.votes += 1
        else:
            kept.append(s)
    return sorted((k for k in kept if k.votes >= 3), key=lambda k: -k.votes)[:5]


def _fast(n: int) -> int:
    """The next size that a Fourier transform handles quickly."""
    while True:
        m = n
        for f in (2, 3, 5):
            while m % f == 0:
                m //= f
        if m == 1:
            return n
        n += 1


class Finder:
    """Locate the pointer in one frame after another, doing the slow search of the whole picture only when needed."""

    def __init__(self, sprites: list[Sprite]):
        self.sprites, self.last, self.spot = sprites, None, None

    def __call__(self, frame: np.ndarray) -> tuple[float, float] | None:
        moved = None if self.last is None else np.abs(frame.astype(np.int16) - self.last) > 20
        if moved is not None and np.count_nonzero(moved) < 25:
            return self.spot  # nothing moved, not even the pointer
        spot = None
        if self.spot:
            h, w = frame.shape
            x, y, r = int(self.spot[0] * w), int(self.spot[1] * h), 100
            x0, y0 = max(0, x - r), max(0, y - r)
            part = frame[y0:y + r, x0:x + r]
            if min(part.shape) > SIZE * 2:
                near = locate(part, self.sprites)
                if near:
                    spot = (x0 + near[0] * part.shape[1]) / w, (y0 + near[1] * part.shape[0]) / h
        # Something can look like a pointer that isn't one. If the real one shows up where the picture changed, that's it.
        stayed = spot and self.spot and max(abs(spot[0] - self.spot[0]), abs(spot[1] - self.spot[1])) < 0.002
        if moved is not None and (not spot or stayed):
            # It isn't where it was, so it is hidden or somewhere the picture changed. People type for minutes with it hidden.
            rows, cols = np.flatnonzero(moved.any(1)), np.flatnonzero(moved.any(0))
            x0, y0 = max(0, int(cols[0]) - SIZE * 2), max(0, int(rows[0]) - SIZE * 2)
            part = frame[y0:int(rows[-1]) + SIZE * 2, x0:int(cols[-1]) + SIZE * 2]
            near = locate(part, self.sprites)
            if near:
                h, w = frame.shape
                found = (x0 + near[0] * part.shape[1]) / w, (y0 + near[1] * part.shape[0]) / h
                x, y = min(w - 1, int(found[0] * w)), min(h - 1, int(found[1] * h))
                if not spot or moved[y:y + SIZE // 3, max(0, x - 2):x + SIZE // 4].mean() > 0.15:
                    spot = found
        self.spot = spot or (locate(frame, self.sprites) if moved is None else None)
        self.last = frame
        return self.spot


def locate(frame: np.ndarray, sprites: list[Sprite]) -> tuple[float, float] | None:
    """Pointer position as fractions of the frame, or None when it isn't clearly there."""
    h, w = frame.shape
    shape = (_fast(h + SIZE), _fast(w + SIZE))
    img = frame.astype(np.float32)
    f1, f2 = np.fft.rfft2(img, shape), np.fft.rfft2(img * img, shape)
    best = None
    for s in sprites:
        sh, sw = s.mask.shape
        t = s.pixels * s.mask.astype(np.float32)
        area = float(s.mask.sum())
        if shape not in s.spectra:
            while len(s.spectra) >= 3:  # megabytes each, and searched areas come in hundreds of sizes
                del s.spectra[next(iter(s.spectra))]
            s.spectra[shape] = (np.conj(np.fft.rfft2(s.mask.astype(np.float32), shape)), np.conj(np.fft.rfft2(t, shape)))
        fm, ft = s.spectra[shape]
        # Mean squared difference under the mask at every position, through the frequency domain.
        ssd = np.fft.irfft2(f2 * fm - 2 * f1 * ft, shape)
        err = (ssd[:h - sh + 1, :w - sw + 1] + float((t * t).sum())) / area
        y, x = np.unravel_index(int(err.argmin()), err.shape)
        low = float(err[y, x])
        rest = err.copy()
        rest[max(0, y - 4):y + 5, max(0, x - 4):x + 5] = np.inf
        # A plain or repeating match says nothing: it must be good and clearly better than anywhere else.
        spread = float(t[s.mask].var())
        margin = (float(rest.min()) - low) / spread
        if low < min(700.0, 0.16 * spread) and margin > 0.2 and (best is None or margin > best[0]):
            tx, ty = s.tip
            best = (margin, (float(x) + tx) / w, (float(y) + ty) / h)
    return best[1:] if best else None
