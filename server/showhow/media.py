"""ffmpeg work: checking uploads, normalising, finding moments, frames and the captioned video."""
import json
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import ImageFont

from . import pointer
from .light import relit

FONTS = Path(__file__).parent / "assets" / "fonts"
SAFE = ["-protocol_whitelist", "file,pipe"]


class MediaError(Exception):
    """A problem worth showing to the person who uploaded the file."""


def container_format(path: Path) -> str:
    """Accept only real WebM/Matroska and MP4/MOV files.

    ffmpeg also understands playlists that can point at other local files, so the
    container is pinned from its magic bytes and never guessed.
    """
    with open(path, "rb") as f:
        head = f.read(12)
    if head[:4] == b"\x1aE\xdf\xa3":
        return "matroska"
    if head[4:8] == b"ftyp":
        return "mov"
    raise MediaError("That file isn't a WebM, MP4 or MOV video.")


def _run(cmd: list[str], timeout: int = 6 * 3600) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: " + p.stderr.decode("utf-8", "replace")[-600:])
    return p


def probe(path: Path, fmt: str) -> dict:
    try:
        out = _run(["ffprobe", "-v", "error", *SAFE, "-f", fmt, "-show_streams", "-show_format", "-of", "json",
                    str(path)], 120)
    except RuntimeError as exc:
        raise MediaError("The video file is damaged or incomplete.") from exc
    data = json.loads(out.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if not video:
        raise MediaError("There's no video in that file.")
    return {"width": int(video["width"]), "height": int(video["height"]),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"]),
            "duration": float(data["format"].get("duration") or 0)}


def _ffmpeg_progress(cmd: list[str], total: float, on_progress, cwd: Path | None = None) -> None:
    # stderr goes to a file so a chatty ffmpeg can't fill a pipe nobody is reading
    with tempfile.TemporaryFile("w+", errors="replace") as err:
        p = subprocess.Popen([cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]], cwd=cwd,
                             stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, text=True)
        try:
            for line in p.stdout:
                value = line.partition("=")[2].strip()
                if line.startswith("out_time_us=") and total > 0 and value.lstrip("-").isdigit():
                    on_progress(min(1.0, max(0.0, int(value) / 1e6 / total)))
        except BaseException:
            p.kill()
            raise
        finally:
            code = p.wait()
        if code != 0:
            err.seek(0)
            raise RuntimeError("ffmpeg failed: " + err.read()[-600:])


def normalise(src: Path, dst: Path, crop: dict | None, length: float | None, on_progress) -> dict:
    """Constant-rate H.264 MP4 that plays and seeks everywhere, cropped to the chosen area.

    `length` is how long the recorder says it ran. Screen capture sends no frames while nothing
    moves, so a file can end early; the last picture is held until the real end.
    """
    fmt = container_format(src)
    info = probe(src, fmt)
    filters = []
    if crop:
        # floor to even pixels and keep the rectangle inside the frame
        w = max(16, int(info["width"] * crop["w"]) // 2 * 2)
        h = max(16, int(info["height"] * crop["h"]) // 2 * 2)
        x = min(int(info["width"] * crop["x"]), info["width"] - w)
        y = min(int(info["height"] * crop["y"]), info["height"] - h)
        filters.append(f"crop={w}:{h}:{max(0, x)}:{max(0, y)}")
    filters += ["scale='trunc(iw*min(1,min(1920/iw,1200/ih))/2)*2':'trunc(ih*min(1,min(1920/iw,1200/ih))/2)*2'"
                ":flags=lanczos", "fps=30", "format=yuv420p"]
    length = max(length, info["duration"]) if length else None
    if length:
        filters.append(f"tpad=stop=-1:stop_mode=clone,trim=duration={length:.3f}")
    cmd = ["ffmpeg", "-y", "-v", "error", *SAFE, "-f", fmt, "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", ",".join(filters), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "60",
           "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-af", "aresample=async=1:first_pts=0", "-map_metadata", "-1",
           "-movflags", "+faststart", str(dst)]
    if not info["audio"]:
        i = cmd.index("-af")
        del cmd[i:i + 2]
    try:
        _ffmpeg_progress(cmd, info["duration"] or length or 0, on_progress)
    except RuntimeError as exc:
        raise MediaError("The video couldn't be converted. It may be damaged or incomplete.") from exc
    out = probe(dst, "mov")
    if out["duration"] < 0.5:
        raise MediaError("The recording is too short to turn into a guide.")
    return out


def extract_audio(video: Path, wav: Path) -> bool:
    """Write 16 kHz mono speech audio. False when the track is effectively silent."""
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vn", "-ar", "16000", "-ac", "1", str(wav)])
    peak = 0
    with open(wav, "rb") as f:
        f.seek(44)
        while block := f.read(1 << 20):
            block = block[:len(block) // 2 * 2]
            if block:
                peak = max(peak, int(np.abs(np.frombuffer(block, "<i2").astype(np.int32)).max()))
    return peak > 500


def split_speech(wav: Path, minutes: float = 8) -> list[tuple[float, float]]:
    """Cut long narration at quiet spots, as (start, end), so no single piece is too much to transcribe."""
    rate, size = 16000, wav.stat().st_size
    total = max(0.0, (size - 44) / 2 / rate)
    cuts, look = [0.0], 45
    while total - cuts[-1] > minutes * 90:
        at = cuts[-1] + minutes * 60 - look
        with open(wav, "rb") as f:
            f.seek(44 + int(at * rate) * 2)
            raw = np.frombuffer(f.read(look * rate * 2), "<i2").astype(np.float32)
        step = rate // 4
        loud = np.abs(raw[:len(raw) // step * step]).reshape(-1, step).mean(1)
        calm = np.convolve(loud, np.ones(3), "same")
        cuts.append(at + (int(calm[1:-1].argmin()) + 1.5) / 4)
    return list(zip(cuts, [*cuts[1:], total], strict=True))


def cut_audio(wav: Path, start: float, end: float, dst: Path) -> Path:
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(wav), "-c", "copy",
          str(dst)])
    return dst


def frame(video: Path, t: float, dst: Path, width: int | None = None) -> Path:
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", str(video), "-frames:v", "1"]
    if width:
        cmd += ["-vf", f"scale='min({width},iw)':-2"]
    _run([*cmd, "-q:v", "2", str(dst)], 120)
    if not dst.exists():
        raise RuntimeError(f"no frame at {t:.2f}s")
    return dst


def frames(video: Path, start: float, end: float, most: int, folder: Path) -> list[Path]:
    """Evenly spaced pictures between two times, with exactly the first and the last moment."""
    step = max(0.5, (end - start) / most)
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.jpg"):
        old.unlink()
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, start):.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
          "-vf", f"fps={1 / step:.4f},scale='min(2560,iw)':-2", "-q:v", "2", str(folder / "%03d.jpg")], 300)
    between = sorted(folder.glob("*.jpg"))
    return [frame(video, start, folder / "first.jpg", 2560), *between, frame(video, end, folder / "last.jpg", 2560)]


def grey(video: Path, start: float, end: float, rate: int, width: int = 1440) -> list[np.ndarray]:
    """Every picture between two times, in grey. For a closer look at a few seconds."""
    info = probe(video, "mov")
    height = round(width * info["height"] / info["width"] / 2) * 2
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, start):.3f}", "-t", f"{end - start:.3f}", "-i", str(video),
                          "-vf", f"fps={rate},scale={width}:{height},format=gray", "-f", "rawvideo", "pipe:1"],
                         capture_output=True, stdin=subprocess.DEVNULL, timeout=300).stdout
    return list(np.frombuffer(raw[:len(raw) // (width * height) * width * height], np.uint8).reshape(-1, height, width))


# -------------------------------------------------------------- finding moments
@dataclass
class Moment:
    t: float                       # when the person acted
    end: float                     # when the screen settled
    kind: str                      # click | typing | shortcut | change
    x: float | None = None         # pointer position, 0..1
    y: float | None = None
    box: list | None = None        # changed region x, y, w, h, 0..1
    weight: float = 0.0            # how much of the screen changed
    keys: str = ""
    before: float = 0.0
    after: float = 0.0
    extra: dict = field(default_factory=dict)


FPS, W, H = 8, 480, 270
CHANGED = 0.0003   # share of the picture that must differ from the last settled frame
STILL = 0.00006    # below this, neighbouring frames count as identical
POINTER_MAX = 420  # pixels a moving pointer can disturb between two small frames


def _grow(mask: np.ndarray, r: int) -> np.ndarray:
    out = mask.copy()
    for axis in (0, 1):
        base = out.copy()
        for k in range(1, r + 1):
            for d in (k, -k):
                moved = np.roll(base, d, axis)
                edge = [slice(None), slice(None)]
                edge[axis] = slice(0, k) if d > 0 else slice(-k, None)
                moved[tuple(edge)] = False
                out |= moved
    return out


def _spot(mask: np.ndarray) -> tuple[float, float] | None:
    """Tip of a single compact blob, or None when the change is spread out."""
    ys, xs = np.where(mask)
    if len(xs) < 5 or np.ptp(xs) < 3 or np.ptp(ys) < 3 or np.ptp(xs) > 22 or np.ptp(ys) > 24:
        return None
    return (float(xs.min()) + 1.5) / W, (float(ys.min()) + 1.5) / H


def _around(pointer: tuple[float, float]) -> tuple[slice, slice]:
    x, y = int(pointer[0] * W), int(pointer[1] * H)
    return slice(max(0, y - 4), y + 14), slice(max(0, x - 4), x + 12)


def _peaks(jumps: list[tuple[int, int]]) -> list[int]:
    """Frames where the screen changed abruptly, as it does when a click lands. Usually just one."""
    top = max(n for _, n in jumps)
    out: list[tuple[int, int]] = []
    for i, n in sorted(jumps, key=lambda j: -j[1]):
        if n >= max(top * 0.05, 0.0015 * W * H) and all(abs(i - k) >= FPS // 2 for k, _ in out):
            out.append((i, n))
    return sorted(i for i, _ in out) or [max(jumps, key=lambda j: j[1])[0]]


def _last_key(jumps: list[tuple[int, int]]) -> float | None:
    """The time just before a final key such as Enter put the typed text away, if the burst ended that way."""
    seen = [(i, n) for i, n in jumps if n >= 12]
    if len(seen) < 2 or seen[-1][1] < 60:
        return None
    # It comes after a short pause, or changes much more than a letter does.
    paused = seen[-1][0] - seen[-2][0] >= 3
    if not paused and (len(seen) < 4 or seen[-1][1] < 2 * float(np.median([n for _, n in seen[:-1]]))):
        return None
    return seen[-1][0] / FPS - 0.15


def _typed(busy: np.ndarray, ys: int = 9, xs: int = 16) -> list[float] | None:
    """Where letters kept appearing during a burst of change. Panels and pages change once, typing changes again and again."""
    blocks = busy >= 3
    blocks[-2:] = False  # counters in a status bar follow the cursor
    if not blocks.any():
        return None
    count = {b: int(busy[b[1]:b[3], b[0]:b[2]].sum()) for b in pointer.blobs(blocks, 2)}
    x0, y0, x1, y1 = max(count, key=count.get)
    x0, x1 = max(0, x0 - 1), min(busy.shape[1], x1 + 1)
    box = [x0 * xs / W, y0 * ys / H, (x1 - x0) * xs / W, (y1 - y0) * ys / H]
    return box if box[2] * box[3] < 0.2 and box[3] < 0.35 else None


def screen_changes(video: Path, duration: float, on_progress, moves: list | None = None) -> list[Moment]:
    """Group visual change into settled bursts, and follow the mouse pointer between them.

    Each frame is compared with the last settled one, so slow changes such as typing add up instead
    of being lost as noise. While only the pointer moves, two small blobs differ between neighbouring
    frames: where it was and where it is. Removing the blob seen in the previous pair leaves its new
    position, which tells us what was clicked when no input was captured.
    """
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
                          f"fps={FPS},scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "pipe:1"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    ref = prev = last_mask = None
    found: list[Moment] = []
    start, quiet, i = None, 0, 0
    jumps: list[tuple[int, int]] = []
    trips: set[int] = set()  # frames in which only the pointer moved
    busy, touched = np.zeros((H // 9, W // 16), np.int32), np.zeros((H // 9, W // 16), bool)
    pos, moved, at_start = None, -9.0, None
    try:
        while len(raw := p.stdout.read(W * H)) == W * H:
            cur = np.frombuffer(raw, np.uint8).reshape(H, W).astype(np.int16)
            t = i / FPS
            i += 1
            if ref is None:
                ref = prev = cur
                continue
            now = np.abs(cur - prev) > 16
            n = int(now.sum())
            fading = n > 0.02 * now.size and (lit := relit(prev, cur)) is not prev
            if fading:
                now = np.abs(cur - lit) > 16
                n = int(now.sum())
            quiet = quiet + 1 if n / now.size < STILL else 0
            travelling = False
            if 5 <= n <= POINTER_MAX:
                ys, xs = np.where(now)
                # Letters being typed also change a few pixels, but in one place.
                apart = np.ptp(xs) > 8 or np.ptp(ys) > 8
                spots = pointer.blobs(now) if apart else []
                if len(spots) == 2 and all(b[2] - b[0] <= 22 and b[3] - b[1] <= 24 for b in spots):
                    travelling = True
                    if moves is not None and not fading:  # the pointer looks different in another light
                        moves.append((i - 1, [(b[0] / W, b[1] / H, b[2] / W, b[3] / H) for b in spots]))
                fresh = now & ~_grow(last_mask, 3) if last_mask is not None else now.copy()
                left = bool(pos) and bool(now[_around(pos)].any())
                if pos:
                    fresh[_around(pos)] = False
                spot = _spot(fresh)
                # A move always disturbs the old position. Carets and typed letters don't, so if track was
                # lost, only a clear jump that continues the last motion counts.
                trail = last_mask is not None and bool((now & last_mask).any())
                far = spot and (not pos or max(abs(spot[0] - pos[0]) * W, abs(spot[1] - pos[1]) * H) > 14)
                if spot and (left or (trail and far)):
                    pos, moved = spot, t
            mask = np.abs(cur - ref) > 16
            if mask.mean() > 0.02:
                mask = np.abs(cur - relit(ref, cur)) > 16
            if pos:  # the pointer itself is not a change to the screen
                mask[_around(pos)] = False
            total = float(mask.mean())
            if total > CHANGED and start is None:
                start, at_start = t, (pos, moved)
                jumps, trips = [], set()
                busy[:], touched[:] = 0, False
            elif total <= CHANGED:
                start = None
            if start is not None:
                jumps.append((i - 1, n))
                if travelling:
                    trips.add(i - 1)
                if 1 <= n < 2500 and not travelling:
                    cells = now.reshape(H // 9, 9, W // 16, 16).any((1, 3))
                    touched |= cells
                    # Each new letter lands beside the last one, so a cell counts what happens next to it too.
                    busy += np.any([np.roll(cells, k, 1) for k in range(-2, 3)], axis=0)
            # A blinking caret can keep the screen from settling, but setting off with the pointer ends an action.
            if start is not None and (quiet >= 4 or t - start > 12 or (travelling and t - start >= 0.75)):
                ys, xs = np.where(mask)
                x0, x1 = np.percentile(xs, [2, 98])
                y0, y1 = np.percentile(ys, [2, 98])
                m = Moment(start, t, "change", weight=total,
                           box=[x0 / W, y0 / H, (x1 - x0 + 1) / W, (y1 - y0 + 1) / H])
                m.extra["jumps"] = _peaks(jumps)
                m.extra["during"] = _last_key([j for j in jumps if j[0] not in trips])
                m.extra["typed"] = _typed(np.where(touched, busy, 0)) if m.weight < 0.06 else None  # more than letters
                if at_start[0] and start - at_start[1] < 2.0:
                    m.x, m.y = at_start[0]
                found.append(m)
                ref, start = cur, None
            elif quiet >= 4 and start is None:
                ref = cur  # settled with only the pointer moved
            last_mask, prev = (now if n >= 5 else None), cur
            if i % 80 == 0 and duration:
                on_progress(min(1.0, t / duration))
    finally:
        p.stdout.close()
        p.wait()
    return found


def find_moments(video: Path, duration: float, events: list[dict], limit: int, on_progress=lambda p: None) -> list[Moment]:
    moves: list = []
    share = 1 if events else 0.5  # without input tracking the video is read again to find the pointer
    changes = screen_changes(video, duration, lambda p: on_progress(p * share), moves)
    if not events:
        changes = _find_pointers(video, duration, changes, moves, lambda p: on_progress(0.7 + p * 0.3))
    acts: list[Moment] = []
    alone: list[Moment] = []
    for e in sorted(events, key=lambda e: e["t"]):
        t = e["t"]
        if t >= duration:
            continue
        if e["type"] == "click":
            if acts and acts[-1].kind == "click" and t - acts[-1].t < 0.6 and "x2" not in e and "to" not in acts[-1].extra:
                acts[-1].extra["double"] = True
                continue
            acts.append(Moment(t, t, "click", x=e["x"], y=e["y"], extra={"button": e.get("button", "left")}))
            if "x2" in e and e.get("end", 0) > t:
                acts[-1].end = min(duration, e["end"])
                acts[-1].extra["to"] = (e["x2"], e["y2"])
        elif e["type"] in ("typing", "shortcut"):
            acts.append(Moment(t, min(duration, e.get("end", t)), e["type"], keys=e.get("keys", "")))
    # Changes nobody acted for: page loads, or recordings made without input tracking.
    for c in changes:
        cause = [a for a in acts if c.t - 3.0 <= a.t <= c.end + 0.3]
        if cause:
            cause[-1].weight = max(cause[-1].weight, c.weight)
            cause[-1].box = cause[-1].box or c.box
            cause[-1].end = max(cause[-1].end, min(c.end, max(cause[-1].end, cause[-1].t) + 4))
        else:
            alone.append(c)
    if sum(e["type"] == "click" for e in events) >= 3:
        # The recorder clearly sees the clicks and keys, so what else changed did so by itself: a slideshow, a video, a message.
        alone = []
        acts = [a for a in acts if not _to_front(a)]
    acts = sorted(acts + alone, key=lambda a: a.t)
    acts = _condense(acts, min(limit, 60 + round(duration / 60 * 9)))
    for i, a in enumerate(acts):
        nxt = acts[i + 1].t if i + 1 < len(acts) else duration
        last = max(0.0, duration - 0.15)
        a.before = max(0.0, a.t - (0.12 if a.kind == "click" else a.extra.get("rest", 0.35)))
        settled = a.end + (0.9 if "to" in a.extra else 0.25) if a.kind != "click" or "to" in a.extra else max(a.end, a.t + 0.9)
        a.after = min(last, max(a.t + 0.2, min(settled, nxt - 0.1)))
    return acts


def _to_front(m: Moment) -> bool:
    """A click on an empty title bar only brings a window to the front. Browser tabs up there change the whole page."""
    return m.kind == "click" and m.y is not None and m.y < 0.018 and m.weight < 0.03 and "to" not in m.extra and \
        m.extra.get("button") == "left"


def typed_spans(m: Moment) -> list[tuple[float, float]]:
    """When recorded typing took place, also inside a click it was joined to."""
    return m.extra.get("keys") or ([(m.t, m.end)] if m.kind == "typing" else [])


def _condense(acts: list[Moment], budget: int) -> list[Moment]:
    """Join closely related moments, so an hour of work becomes a guide someone can follow. Nothing is dropped."""
    def around(p: list[float], q: list[float]) -> list[float]:
        x, y = min(p[0], q[0]), min(p[1], q[1])
        return [x, y, max(p[0] + p[2], q[0] + q[2]) - x, max(p[1] + p[3], q[1] + q[3]) - y]

    def join(a: Moment, b: Moment) -> Moment:
        box = b.box or a.box
        if a.box and b.box:
            box = around(a.box, b.box)
        out = replace(a, end=max(a.end, b.end), weight=max(a.weight, b.weight), box=box, extra=dict(a.extra))
        p, q = a.extra.get("typed"), b.extra.get("typed")
        if p and q:
            out.extra["typed"] = around(p, q)
        else:
            out.extra["typed"] = p or q
        out.extra["during"] = b.extra.get("during")  # only how the last part ended matters
        if "to" in b.extra:
            out.extra["to"] = b.extra["to"]
        if typed_spans(a) or typed_spans(b):
            out.extra["keys"] = typed_spans(a) + typed_spans(b)
            if a.kind == "click":
                out.extra["fill"] = True
        if keyed(b) and a.kind == "change" and not keyed(a):
            out.end = max(b.end, a.t + 1.3)  # a click, then typing: the finished text is what matters
        return out

    def keyed(m: Moment) -> bool:
        return m.kind == "typing" or bool(m.extra.get("keyboard"))

    def same_field(a: Moment, b: Moment) -> bool:
        p, q = a.extra.get("typed"), b.extra.get("typed")
        if a.kind == b.kind == "typing" or not q:
            return True
        return bool(p) and all(p[i] - gap < q[i] + q[i + 2] and q[i] < p[i] + p[i + 2] + gap
                               for i, gap in ((0, 0.2), (1, 0.07)))

    def beside(a: Moment, b: Moment) -> bool:
        box = b.extra.get("typed") or b.box
        return not box or all(box[i] - 0.12 < at < box[i] + box[i + 2] + 0.12 for i, at in ((0, a.x), (1, a.y)))

    # One stretch of typing is one action, however often the typist paused.
    out: list[Moment] = []
    for m in acts:
        last = out[-1] if out else None
        if last and keyed(m) and keyed(last) and same_field(last, m) and m.weight < 0.05 and m.t - last.end < 2.5 \
                and m.end - last.t < 40:
            out[-1] = join(last, m)
        else:
            out.append(m)

    # A menu that lights up an instant before the click on it is part of that click.
    out = [m for m, then in zip(out, [*out[1:], None], strict=True)
           if not (then and m.kind == then.kind == "change" and m.extra.get("keyboard") and not m.extra.get("typed")
                   and m.end - m.t < 0.35 and then.t - m.end < 0.5 and then.x is not None and not keyed(then))]

    # Clicking into a field and filling it in is one action too, and the text only stands out against the empty field.
    pairs, out = out, []
    for m in pairs:
        last = out[-1] if out else None
        clicked = last and last.x is not None and not keyed(last) and last.kind != "shortcut" and last.weight < 0.03
        follows = keyed(m) or m.kind == "change" and m.x is None and m.weight < 0.01
        if clicked and follows and m.weight < 0.05 and m.t - last.end < 3 and beside(last, m) and "fill" not in last.extra:
            whole = join(last, m)
            whole.extra["fill"] = True
            out[-1] = whole
        elif m.x is not None and not keyed(m) and m.kind == "change" and m.weight < 0.08 and m.extra.get("during") \
                and m.extra["during"] - m.t > 0.5 and m.end - m.t > 1:
            m.extra["fill"] = True  # a quick click and typing that never paused in between
            out.append(m)
        else:
            out.append(m)

    def cost(a: Moment, b: Moment) -> float:
        apart = a.x is not None and b.x is not None and abs(a.x - b.x) + abs(a.y - b.y) > 0.03
        return (b.t - a.end) + (b.end - a.t) / 6 + 6 * apart + 40 * min(b.weight, 0.5) + 12 * (b.kind in ("click", "shortcut"))

    while len(out) > budget:
        # Join the cheapest neighbours, several at a time, never the same moment twice in one round.
        order = sorted(range(len(out) - 1), key=lambda i: cost(out[i], out[i + 1]))
        chosen: set[int] = set()
        for i in order[:max(1, len(out) // 8)]:
            if len(out) - len(chosen) > budget and not {i - 1, i + 1} & chosen:
                chosen.add(i)
        merged, i = [], 0
        while i < len(out):
            if i in chosen:
                merged.append(join(out[i], out[i + 1]))
                i += 2
            else:
                merged.append(out[i])
                i += 1
        out = merged
    return out


def _find_pointers(video: Path, duration: float, changes: list[Moment], moves: list, on_progress) -> list[Moment]:
    """Work out what was clicked for changes seen without input tracking.

    A menu lights up while the pointer is still travelling, so a burst of change can begin well before the
    click. What counts is where the pointer was just before each abrupt jump. When it rested in two places
    for two jumps, two things were clicked, and the burst is split.
    """
    if not changes or len(moves) < 2:
        return changes
    info = probe(video, "mov")
    size = pointer.working_size(info["width"], info["height"])
    sprites = pointer.learn(video, FPS, moves[::max(1, len(moves) // 60)], size)
    if not sprites:
        return changes
    wanted = {max(0, i - k) for c in changes for i in c.extra["jumps"] for k in range(-1, 6)}
    find = pointer.Finder(sprites)
    spots = {}
    on_progress(0)
    for n, (i, frame) in enumerate(pointer.frames(video, FPS, list(wanted), size)):
        spots[i] = find(frame)
        if n % 50 == 0:
            on_progress(min(1.0, i / FPS / duration))

    def near(a, b, by: float) -> bool:
        return bool(a and b) and b[0] is not None and abs(a[0] - b[0]) < by and abs(a[1] - b[1]) < by

    # Letters appearing can look like one jump of the pointer. Real travel lasts several frames.
    seen_at = {i for i, _ in moves}
    travels = [i for i in seen_at if i + 1 in seen_at]
    out: list[Moment] = []
    for c in changes:
        # The pointer can change shape or vanish for an instant as it clicks, so look back a little.
        seen = {i: next((k for k in range(1, 5) if spots.get(i - k)), 1) for i in c.extra["jumps"]}
        at, arrived = {i: spots.get(max(0, i - k)) for i, k in seen.items()}, set()
        for i, spot in at.items():
            # Quick hands click the instant they arrive. If it was on its way just before, where it stopped is what counts.
            here = spots.get(i)
            moving = spot and not near(spot, spots.get(max(0, i - seen[i] - 1)), 0.004)
            if moving and here and near(here, spots.get(i + 1), 0.004):
                at[i], arrived = here, arrived | {i}
            elif moving and seen[i] > 1:
                at[i] = None  # lost from sight on its way to somewhere else
        # Things light up as the pointer passes over them. A click lands while it is still.
        still = [i for i in at if not at[i] or i in arrived or near(at[i], spots.get(max(0, i - seen[i] - 1)), 0.004)]
        jumps = still if any(at[i] for i in still) else list(at)[-1:]
        parts: list[tuple[int, tuple | None]] = []
        for i in jumps:
            spot = at[i]
            last = parts[-1][1] if parts else None
            if parts and (not spot or near(spot, last, 0.012)):
                continue
            if parts and not last:
                parts[-1] = (i, spot)
            else:
                parts.append((i, spot))
        for k, (i, spot) in enumerate(parts):
            t = i / FPS
            end = c.end if k == len(parts) - 1 else max(t, parts[k + 1][0] / FPS - 0.3)
            m = Moment(t if spot or k else c.t, max(end, t), "change", weight=c.weight, box=c.box,
                       extra={v: c.extra.get(v) if k == len(parts) - 1 else None for v in ("typed", "during")})
            if spot:
                m.x, m.y = spot
                # A menu closes the instant it is clicked. Go back as far as the pointer was already resting there.
                k = next((k for k in range(1, 5) if spots.get(i - k)), 1)
                while k < 4 and near(spots.get(i - k - 1), spot, 0.006):
                    k += 1
                m.extra["rest"] = k / FPS
            if out:
                # Nothing was clicked elsewhere, so the keyboard did it: typing, Enter, Tab, a shortcut.
                rested = not any(out[-1].t * FPS < j < i for j in travels)
                m.extra["keyboard"] = near(spot, (out[-1].x, out[-1].y), 0.004) if spot and out[-1].x is not None else rested
                if m.extra["keyboard"] and not spot:
                    m.x, m.y = out[-1].x, out[-1].y
            out.append(m)
    return out


# --------------------------------------------------------------------- captions
def _stamp(t: float, sep: str) -> str:
    ms = int(round(max(0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def cues(doc: dict, duration: float) -> list[dict]:
    """One caption per step, on screen from just before the action until the next one."""
    steps = sorted((s for s in doc["steps"] if s.get("caption") and s.get("start") is not None),
                   key=lambda s: s["start"])
    out = []
    for i, s in enumerate(steps):
        start = 0.0 if i == 0 and s["start"] < 4 else max(0.0, s["start"] - 0.6)
        end = max(0.0, steps[i + 1]["start"] - 0.65) if i + 1 < len(steps) else duration
        read = max(3.0, len(s["caption"]) / 13 + 1.5)
        end = min(end, max(s.get("end") or 0, s["start"]) + read)
        if out and start < out[-1]["end"]:
            start = out[-1]["end"]
        if end - start < 0.4:
            end = start + 0.4
        end = min(end, duration)
        if end > start:
            out.append({"start": round(start, 3), "end": round(end, 3), "text": " ".join(s["caption"].split()),
                        "n": doc["steps"].index(s) + 1})
    return out


def write_subtitles(doc: dict, duration: float, folder: Path) -> list[dict]:
    items = cues(doc, duration)
    vtt = ["WEBVTT", ""]
    srt = []
    for i, c in enumerate(items, 1):
        text = c["text"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        vtt += [f"{_stamp(c['start'], '.')} --> {_stamp(c['end'], '.')}", text, ""]
        srt += [str(i), f"{_stamp(c['start'], ',')} --> {_stamp(c['end'], ',')}", c["text"], ""]
    (folder / "captions.vtt").write_text("\n".join(vtt), "utf-8")
    (folder / "captions.srt").write_text("\n".join(srt), "utf-8")
    return items


def _ass_time(t: float) -> str:
    cs = int(round(max(0, t) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: float) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and font.getlength(trial) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line]


def _circle(r: float) -> str:
    k = 0.5523 * r
    return (f"m {r:.0f} 0 b {r + k:.0f} 0 {2 * r:.0f} {r - k:.0f} {2 * r:.0f} {r:.0f} "
            f"b {2 * r:.0f} {r + k:.0f} {r + k:.0f} {2 * r:.0f} {r:.0f} {2 * r:.0f} "
            f"b {r - k:.0f} {2 * r:.0f} 0 {r + k:.0f} 0 {r:.0f} b 0 {r - k:.0f} {r - k:.0f} 0 {r:.0f} 0")


INK, SIGNAL = "&H1F1712&", "&H1F4BFF&"  # ASS colours are BGR


def captioned_video(src: Path, dst: Path, doc: dict, events: list[dict], info: dict, on_progress) -> None:
    """Add a caption bar under the picture (nothing on screen gets covered) and ring each click."""
    w, h = info["width"], info["height"]
    bar = max(64, round(max(h * 0.12, w * 0.055) / 2) * 2)
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h + bar}", "WrapStyle: 2",
             "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
             "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,"
             "Alignment,MarginL,MarginR,MarginV,Encoding",
             "Style: Base,Onest,20,&H00FFFFFF,&H00000000,&H00000000,0,1,0,0,7,0,0,0,1", "", "[Events]",
             "Format: Layer,Start,End,Style,Text"]
    r = bar * 0.26
    pad = bar * 0.3
    text_x = pad + r * 2 + bar * 0.24
    for c in cues(doc, info["duration"]):
        span = f"{_ass_time(c['start'])},{_ass_time(c['end'])},Base"
        size = bar * 0.34
        while True:
            font = ImageFont.truetype(str(FONTS / "Onest-Medium.ttf"), max(8, int(size)))
            wrapped = _wrap(c["text"], font, w - text_x - pad)
            if len(wrapped) <= 2 or size < bar * 0.18:
                break
            size *= 0.92
        # libass reads braces and backslashes as markup
        text = r"\N".join(x.replace("\\", "/").replace("{", "(").replace("}", ")") for x in wrapped[:3])
        cy = h + bar / 2
        lines += [f"Dialogue: 1,{span},{{\\fad(120,0)\\pos({pad:.0f},{cy - r:.0f})\\1c{SIGNAL}\\p1}}{_circle(r)}",
                  f"Dialogue: 2,{span},{{\\fad(120,0)\\an5\\pos({pad + r:.0f},{cy:.0f})\\fnOnest Bold\\b1"
                  f"\\fs{r * (1.15 if c['n'] < 10 else 0.95):.0f}}}{c['n']}",
                  f"Dialogue: 2,{span},{{\\fad(120,0)\\an4\\pos({text_x:.0f},{cy:.0f})\\fnOnest Medium"
                  f"\\fs{size * 1.27:.0f}}}{text}"]
    ring = max(16, h * 0.03)
    for e in events:
        if e["type"] == "click" and e["t"] < info["duration"]:
            x, y = e["x"] * w, e["y"] * h
            lines.append(f"Dialogue: 3,{_ass_time(e['t'] - 0.05)},{_ass_time(e['t'] + 0.6)},Base,"
                         f"{{\\an5\\pos({x:.0f},{y:.0f})\\1a&HFF&\\bord{max(2, h / 270):.1f}\\3c{SIGNAL}"
                         f"\\fscx45\\fscy45\\t(0,450,0.6,\\fscx100\\fscy100)\\fad(0,250)\\p1}}{_circle(ring)}")
    folder = dst.parent
    (folder / "captions.ass").write_text("\n".join(lines), "utf-8")
    # Filter arguments use ':' and '\\' as syntax; running in the folder keeps the path plain.
    fonts = str(FONTS).replace("\\", "/").replace(":", "\\:")
    tmp = folder / "captioned.tmp.mp4"
    vf = (f"pad={w}:{h + bar}:0:0:color=0x12171F,ass=captions.ass:fontsdir='{fonts}',format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "21", "-c:a", "copy", "-movflags", "+faststart", str(tmp)]
    _ffmpeg_progress(cmd, info["duration"], on_progress, cwd=folder)
    tmp.replace(dst)

