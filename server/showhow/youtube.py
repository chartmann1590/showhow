"""Fetch a YouTube video, so it can be turned into a guide like any recording."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .config import config
from .media import MediaError

HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "www.youtube-nocookie.com"}
LONGEST = 12 * 3600
PROBLEMS = (
    ("private video", "That video is private. Showhow can only use videos anyone can watch."),
    ("members-only", "That video is for channel members only. Showhow can only use videos anyone can watch."),
    ("confirm your age", "That video has an age limit, so Showhow can't fetch it."),
    ("not a bot", "YouTube wants a person to confirm this request, so Showhow can't fetch the video. Try again later, "
                  "or upload the video yourself."),
    ("not available", "That video isn't available. It may have been removed or blocked where this server is."),
    ("unavailable", "That video isn't available. It may have been removed or blocked where this server is."),
    ("does not pass filter", "That video is live or longer than 12 hours, so it can't be turned into a guide."),
    ("larger than max-filesize", "That video is too large for this server."),
)


def video_id(text: str) -> str | None:
    """The id in any usual kind of YouTube link. Only this id is used, never the address someone typed."""
    text = text.strip()
    try:
        url = urlsplit(text if "://" in text else f"https://{text}")
    except ValueError:
        return None
    host, parts = (url.hostname or "").lower(), [p for p in url.path.split("/") if p]
    found = ""
    if url.scheme not in ("http", "https"):
        return None
    if host == "youtu.be" and parts:
        found = parts[0]
    elif host in HOSTS and parts:
        if parts[0] == "watch":
            found = parse_qs(url.query).get("v", [""])[0]
        elif parts[0] in ("shorts", "embed", "live", "v") and len(parts) > 1:
            found = parts[1]
    return found if re.fullmatch(r"[\w-]{11}", found, re.ASCII) else None


def address(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


def _explain(log: str) -> str:
    low = log.lower().replace("’", "'")
    return next((say for sign, say in PROBLEMS if sign in low),
                "Showhow couldn't fetch that video from YouTube. Try again later, or upload the video yourself.")


def fetch(vid: str, folder: Path, on_progress=lambda p: None, quiet: float = 600) -> dict:
    """Save the video as raw.bin in `folder` and return its title and channel."""
    work = folder.resolve() / "fetch"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    # The finished guide needs about three times the size of the video.
    room = min(config.max_upload_mb, max(50, shutil.disk_usage(work).free // 3 >> 20))
    # Its own small environment: this program has no business with the server's settings.
    env = {"PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")]), "HOME": str(work),
           "DENO_DIR": str(work / "deno"), "TMPDIR": str(work), "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1"}
    env |= {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "SSL_CERT_FILE", "HTTPS_PROXY", "https_proxy")}
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cache-dir", "--no-playlist",
           "--use-extractors", "youtube", "--socket-timeout", "30", "--retries", "5", "--fragment-retries", "20",
           "-f", "bv*[height<=1080]+ba/bv*+ba/b", "-S", "res:1080,vcodec:h264", "--merge-output-format", "mp4/mkv",
           "--match-filters", f"!is_live & duration<=?{LONGEST}", "--max-filesize", f"{room}M",
           "--print", "before_dl:INFO %(.{title,channel,duration})j", "--no-simulate", "--no-quiet", "--newline",
           "--progress-template", "download:PART %(progress._percent_str)s",
           "-o", str(work / "video.%(ext)s"), "--", address(vid)]
    p = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    timer = None

    def rearm() -> None:
        nonlocal timer
        if timer:
            timer.cancel()
        timer = threading.Timer(quiet, p.kill)  # stuck, not just slow
        timer.daemon = True
        timer.start()

    info, log, best = {}, [], 0.0
    try:
        rearm()
        for line in p.stdout:
            rearm()
            if line.startswith("INFO "):
                info = json.loads(line[5:])
            elif m := re.match(r"PART\s+([\d.]+)%", line):
                best = max(best, float(m[1]) / 100)  # sound follows the picture and starts from nothing again
                on_progress(min(best, 0.99))
            else:
                log.append(line)
        p.wait()
        files = [f for f in work.glob("video.*") if f.suffix in (".mp4", ".mkv", ".webm")]
        if p.returncode or not files:
            text = "".join(log[-30:])
            print(f"youtube: {vid} failed ({p.returncode}): {text[-600:]}", flush=True)
            raise MediaError(_explain(text))
        max(files, key=lambda f: f.stat().st_size).replace(folder / "raw.bin")
        return {"title": str(info.get("title") or "YouTube video")[:200], "channel": str(info.get("channel") or "")[:120]}
    finally:
        timer.cancel()
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
        shutil.rmtree(work, ignore_errors=True)
