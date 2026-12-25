"""Recordings, guides, exports and share links."""
import json
import re
import secrets
import shutil
import sqlite3
import time
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import ai, db, drive, media, pipeline, render, storage, youtube
from .auth import admin_user, current_user
from .config import config

router = APIRouter(prefix="/api")
CHUNK_LIMIT = 32 * 1024 * 1024
NO_ROOM = "The server is almost out of disk space. Delete guides you no longer need, or try again later."
Unit = Field(ge=0, le=1)


def owned(rec_id: str, user: dict) -> dict:
    rec = db.one("SELECT * FROM recordings WHERE id=? AND user_id=?", rec_id, user["id"])
    if not rec:
        raise HTTPException(404, "That recording doesn't exist, or it belongs to someone else.")
    return rec


def summary(r: dict) -> dict:
    doc = json.loads(r["doc"]) if r["doc"] else None
    return {"id": r["id"], "title": r["title"], "status": r["status"], "stage": r["stage"], "progress": r["progress"],
            "error": r["error"], "source": r["source"], "eta": r["eta"] if r["status"] == "processing" else None,
            "duration": r["duration"], "created": r["created"],
            "updated": r["updated"], "steps": len(doc["steps"]) if doc else None, "shared": bool(r["share_token"]),
            "origin": json.loads(r["origin"]) if r["origin"] else None,
            "poster": (pipeline.folder(r["id"]) / "poster.jpg").exists()}


def full(r: dict) -> dict:
    doc = json.loads(r["doc"]) if r["doc"] else None
    return {**summary(r), "doc": doc, "rev": r["rev"], "video_rev": r["video_rev"], "share_token": r["share_token"],
            "width": r["width"], "height": r["height"],
            "cues": media.cues(doc, r["duration"]) if doc and r["duration"] else [],
            "transcript": json.loads(r["transcript"] or "[]")}


# --------------------------------------------------------------------- upload
class Crop(BaseModel):
    x: float = Unit
    y: float = Unit
    w: float = Field(gt=0.01, le=1)
    h: float = Field(gt=0.01, le=1)


class NewRecording(BaseModel):
    title: str = Field(default="", max_length=120)
    source: Literal["web", "desktop", "upload"] = "upload"


@router.get("/recordings")
def list_recordings(user: dict = Depends(current_user)):
    return [summary(r) for r in
            db.rows("SELECT * FROM recordings WHERE user_id=? AND status<>'uploading' ORDER BY created DESC", user["id"])]


@router.post("/recordings")
def create_recording(body: NewRecording, user: dict = Depends(current_user)):
    if not storage.accepting():
        raise HTTPException(507, NO_ROOM)
    rec_id, now = secrets.token_hex(8), time.time()
    title = body.title.strip()
    pipeline.folder(rec_id).mkdir(parents=True)
    db.run("INSERT INTO recordings(id,user_id,title,status,source,created,updated) VALUES(?,?,?,?,?,?,?)", rec_id,
           user["id"], title or "Untitled recording", "uploading", body.source, now, now)
    if title:
        db.set_setting(f"named:{rec_id}", True)
    return {"id": rec_id, "offset": 0}


class Link(BaseModel):
    url: str = Field(min_length=5, max_length=500)


@router.post("/recordings/link")
def create_from_link(body: Link, user: dict = Depends(current_user)):
    if not config.youtube:
        raise HTTPException(403, "Links are turned off on this server.")
    vid = youtube.video_id(body.url)
    if not vid:
        raise HTTPException(422, "That doesn't look like a link to a YouTube video.")
    if not storage.accepting():
        raise HTTPException(507, NO_ROOM)
    waiting = db.one("SELECT COUNT(*) AS n FROM recordings WHERE user_id=? AND source='youtube' "
                     "AND status IN ('queued','processing')", user["id"])["n"]
    if waiting >= 20:
        raise HTTPException(429, "You already have 20 videos waiting. Add more when some are done.")
    rec_id, now = secrets.token_hex(8), time.time()
    pipeline.folder(rec_id).mkdir(parents=True)
    db.run("INSERT INTO recordings(id,user_id,title,status,source,origin,created,updated) VALUES(?,?,?,'queued','youtube',?,?,?)",
           rec_id, user["id"], "YouTube video", json.dumps({"id": vid, "url": youtube.address(vid), "title": "", "channel": ""}),
           now, now)
    pipeline.enqueue(rec_id)
    return full(owned(rec_id, user))


@router.get("/recordings/{rec_id}/upload")
def upload_offset(rec_id: str, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    raw = pipeline.folder(rec_id) / "raw.bin"
    return {"offset": raw.stat().st_size if raw.exists() else 0, "status": rec["status"]}


@router.put("/recordings/{rec_id}/upload")
async def upload_chunk(rec_id: str, offset: int, request: Request):
    """Append one chunk. The offset must match what the server has, so a retry can never corrupt the file."""
    user = await run_in_threadpool(current_user, request)
    rec = await run_in_threadpool(owned, rec_id, user)
    if rec["status"] != "uploading":
        raise HTTPException(409, "This upload has already finished.")
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > CHUNK_LIMIT:
            raise HTTPException(413, "That chunk is too large.")

    def append() -> int:
        raw = pipeline.folder(rec_id) / "raw.bin"
        size = raw.stat().st_size if raw.exists() else 0
        if offset != size:
            raise HTTPException(409, {"message": "Upload position doesn't match.", "offset": size})
        if size + len(body) > config.max_upload_mb << 20:
            raise HTTPException(413, f"Recordings can be up to {config.max_upload_mb} MB.")
        if not storage.accepting():
            raise HTTPException(507, "The server is almost out of disk space. The upload continues once there is room.")
        with open(raw, "ab") as f:
            f.write(body)
        db.update(rec_id)
        return size + len(body)

    return {"offset": await run_in_threadpool(append)}


class Event(BaseModel):
    type: Literal["click", "typing", "shortcut"]
    t: float = Field(ge=0, le=86400)
    end: float | None = Field(default=None, ge=0, le=86400)
    x: float | None = None
    y: float | None = None
    x2: float | None = None  # where a drag ended
    y2: float | None = None
    button: Literal["left", "right", "middle"] = "left"
    keys: str = Field(default="", max_length=40)


class Finish(BaseModel):
    crop: Crop | None = None
    duration: float | None = Field(default=None, gt=0, le=86400)  # as timed by the recorder
    events: list[Event] = Field(default=[], max_length=500000)


@router.post("/recordings/{rec_id}/finish")
def finish_upload(rec_id: str, body: Finish, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if rec["status"] != "uploading":
        return full(rec)
    raw = pipeline.folder(rec_id) / "raw.bin"
    if not raw.exists() or raw.stat().st_size < 1000:
        raise HTTPException(400, "The recording is empty.")
    try:
        media.container_format(raw)
    except media.MediaError as exc:
        shutil.rmtree(pipeline.folder(rec_id), ignore_errors=True)
        db.run("DELETE FROM recordings WHERE id=?", rec_id)
        raise HTTPException(415, str(exc)) from None
    c, events = body.crop, []
    for e in sorted(body.events, key=lambda e: e.t):
        item = e.model_dump(exclude_none=True)
        if e.type == "click":
            if e.x is None or e.y is None:
                continue
            # Clicks arrive relative to the whole screen; keep those inside the recorded area.
            x, y = ((e.x - c.x) / c.w, (e.y - c.y) / c.h) if c else (e.x, e.y)
            if not (0 <= x <= 1 and 0 <= y <= 1):
                continue
            item.update(x=round(x, 5), y=round(y, 5))
            if e.x2 is not None and e.y2 is not None and e.end is not None:
                x, y = ((e.x2 - c.x) / c.w, (e.y2 - c.y) / c.h) if c else (e.x2, e.y2)
                item.update(x2=round(min(1.0, max(0.0, x)), 5), y2=round(min(1.0, max(0.0, y)), 5))
            else:
                item = {k: v for k, v in item.items() if k not in ("x2", "y2")}
        events.append(item)
    db.update(rec_id, crop=c.model_dump() if c else None, events=events, duration=body.duration)
    pipeline.enqueue(rec_id)
    return full(owned(rec_id, user))


# --------------------------------------------------------------------- guides
@router.get("/recordings/{rec_id}")
def get_recording(rec_id: str, user: dict = Depends(current_user)):
    return full(owned(rec_id, user))


@router.delete("/recordings/{rec_id}")
def delete_recording(rec_id: str, user: dict = Depends(current_user)):
    owned(rec_id, user)
    db.run("DELETE FROM recordings WHERE id=?", rec_id)
    db.run("DELETE FROM settings WHERE key=?", f"named:{rec_id}")
    db.run("DELETE FROM notifications WHERE recording_id=?", rec_id)
    shutil.rmtree(pipeline.folder(rec_id), ignore_errors=True)
    storage.wake()
    return {"ok": True}


@router.post("/recordings/{rec_id}/retry")
def retry(rec_id: str, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if rec["status"] not in ("failed", "ready") or rec["stage"] == "rendering":
        raise HTTPException(409, "This recording is already being worked on.")
    pipeline.enqueue(rec_id)
    return full(owned(rec_id, user))


class Step(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{8}$")
    section: str = Field(default="", max_length=120)  # heading of the part of the guide that starts here
    title: str = Field(min_length=1, max_length=200)
    instruction: str = Field(default="", max_length=4000)
    result: str = Field(default="", max_length=1000)
    tip: str = Field(default="", max_length=1000)
    caption: str = Field(default="", max_length=240)
    start: float | None = Field(default=None, ge=0)
    end: float | None = Field(default=None, ge=0)
    shot: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}-\d{1,9}\.jpg$")
    shot_t: float | None = Field(default=None, ge=0)
    marker: list[float] | None = Field(default=None, min_length=2, max_length=2)
    box: list[float] | None = Field(default=None, min_length=4, max_length=4)


class Doc(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=3000)
    purpose: str = Field(default="", max_length=2000)
    outcome: str = Field(default="", max_length=2000)
    prerequisites: list[str] = Field(default=[], max_length=30)
    apps: list[str] = Field(default=[], max_length=20)
    steps: list[Step] = Field(max_length=5000)


class DocUpdate(BaseModel):
    rev: int
    doc: Doc


@router.put("/recordings/{rec_id}/doc")
def save_doc(rec_id: str, body: DocUpdate, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if rec["status"] != "ready":
        raise HTTPException(409, "This guide isn't ready to edit yet.")
    doc = body.doc.model_dump()
    if len({s["id"] for s in doc["steps"]}) != len(doc["steps"]):
        raise HTTPException(422, "Two steps share the same id.")
    done = db.run("UPDATE recordings SET doc=?, title=?, rev=rev+1, updated=? WHERE id=? AND rev=?", json.dumps(doc),
                  doc["title"], time.time(), rec_id, body.rev)
    if done.rowcount != 1:
        raise HTTPException(409, "This guide was changed somewhere else. Reload to see the latest version.")
    db.set_setting(f"named:{rec_id}", True)
    # Captions follow edits straight away. The burned-in video only goes stale if they really changed.
    if media.cues(json.loads(rec["doc"]), rec["duration"]) == media.write_subtitles(doc, rec["duration"],
                                                                                 pipeline.folder(rec_id)) \
            and rec["video_rev"] == rec["rev"]:
        db.run("UPDATE recordings SET video_rev=rev WHERE id=?", rec_id)
    return full(owned(rec_id, user))


class ShotRequest(BaseModel):
    step_id: str = Field(pattern=r"^[0-9a-f]{8}$")
    t: float = Field(ge=0)


@router.post("/recordings/{rec_id}/shots")
def new_shot(rec_id: str, body: ShotRequest, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if not rec["duration"]:
        raise HTTPException(409, "The video isn't ready yet.")
    t = min(body.t, max(0.0, rec["duration"] - 0.1))
    return {"shot": pipeline.take_shot(rec_id, body.step_id, t), "shot_t": round(t, 3)}


@router.post("/recordings/{rec_id}/render")
def render_video(rec_id: str, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if rec["status"] != "ready":
        raise HTTPException(409, "This guide isn't ready yet.")
    if rec["stage"] != "rendering" and rec["video_rev"] != rec["rev"]:
        pipeline.rerender(rec_id)
    return full(owned(rec_id, user))


@router.post("/recordings/{rec_id}/share")
def share(rec_id: str, user: dict = Depends(current_user)):
    rec = owned(rec_id, user)
    if rec["status"] != "ready":
        raise HTTPException(409, "This guide isn't ready to share yet.")
    if not rec["share_token"]:
        db.run("UPDATE recordings SET share_token=? WHERE id=? AND share_token IS NULL", secrets.token_urlsafe(18), rec_id)
    return full(owned(rec_id, user))


@router.delete("/recordings/{rec_id}/share")
def unshare(rec_id: str, user: dict = Depends(current_user)):
    owned(rec_id, user)
    db.run("UPDATE recordings SET share_token=NULL WHERE id=?", rec_id)
    return full(owned(rec_id, user))


# ---------------------------------------------------------------------- files
MEDIA = {"video.mp4": "video/mp4", "captioned.mp4": "video/mp4", "poster.jpg": "image/jpeg",
         "captions.vtt": "text/vtt", "captions.srt": "application/x-subrip"}


def _file(rec: dict, name: str, download: bool, span: str = "") -> Response:
    base = pipeline.folder(rec["id"])
    if re.fullmatch(r"[0-9a-f]{8}-\d{1,9}\.jpg", name):
        path, kind = base / "shots" / name, "image/jpeg"
    elif name in MEDIA:
        path, kind = base / name, MEDIA[name]
    else:
        raise HTTPException(404, "No such file.")
    headers = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
    label = {"captioned.mp4": " (captioned)"}.get(name, "")
    label = render.file_name(rec["title"]) + label + path.suffix
    if not path.exists():
        kept = storage.away(rec["id"], name)
        if not kept:
            raise HTTPException(404, "That file isn't ready yet.")
        if download:
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(label)}"
        status, more, pieces = drive.stream(kept["drive_id"], span if re.fullmatch(r"bytes=\d*-\d*", span) else "")
        return StreamingResponse(pieces, status, {**headers, **more}, kind)
    if download:
        return FileResponse(path, media_type=kind, headers=headers, filename=label)
    return FileResponse(path, media_type=kind, headers=headers)


def _export(rec: dict, kind: str, check: bool) -> Response | dict:
    """`check` answers within seconds whether the file is ready, because proxies cut off requests that stay silent for long."""
    if kind not in ("pdf", "markdown"):
        raise HTTPException(404, "No such export.")
    if not rec["doc"]:
        raise HTTPException(409, "This guide isn't ready yet.")
    doc, name = json.loads(rec["doc"]), render.file_name(rec["title"])
    author = db.one("SELECT name FROM users WHERE id=?", rec["user_id"])["name"]
    job = render.prepare(rec, doc, author, kind)
    if check:
        try:
            job.result(20)
        except TimeoutError:
            return {"ready": False}
        return {"ready": True}
    path = job.result()
    return FileResponse(path, media_type="application/pdf" if kind == "pdf" else "application/zip", filename=name + path.suffix)


@router.get("/recordings/{rec_id}/files/{name}")
def recording_file(rec_id: str, name: str, request: Request, download: bool = False, user: dict = Depends(current_user)):
    return _file(owned(rec_id, user), name, download, request.headers.get("range", ""))


@router.get("/recordings/{rec_id}/export/{kind}")
def recording_export(rec_id: str, kind: str, check: bool = False, user: dict = Depends(current_user)):
    return _export(owned(rec_id, user), kind, check)


def _shared(token: str) -> dict:
    rec = db.one("SELECT * FROM recordings WHERE share_token=? AND status='ready'", token)
    if not rec:
        raise HTTPException(404, "This link has been turned off or never existed.")
    return rec


@router.get("/share/{token}")
def shared_guide(token: str):
    rec = _shared(token)
    doc = json.loads(rec["doc"])
    return {"title": rec["title"], "doc": doc, "duration": rec["duration"], "created": rec["created"],
            "updated": rec["updated"], "width": rec["width"], "height": rec["height"], "rev": rec["rev"],
            "cues": media.cues(doc, rec["duration"]),
            "origin": json.loads(rec["origin"]) if rec["origin"] else None,
            "author": db.one("SELECT name FROM users WHERE id=?", rec["user_id"])["name"]}


@router.get("/share/{token}/files/{name}")
def shared_file(token: str, name: str, request: Request, download: bool = False):
    rec = _shared(token)
    # Only screenshots the guide still uses; removed ones may have been removed for a reason.
    if name not in MEDIA and name not in {s["shot"] for s in json.loads(rec["doc"])["steps"]}:
        raise HTTPException(404, "No such file.")
    return _file(rec, name, download, request.headers.get("range", ""))


@router.get("/share/{token}/export/{kind}")
def shared_export(token: str, kind: str, check: bool = False):
    return _export(_shared(token), kind, check)


# ----------------------------------------------------------------- desktop apps
INSTALLERS = (("windows", re.compile(r"Showhow-([\d.]+)-win-(x64|arm64)\.exe")),
              ("mac", re.compile(r"Showhow-([\d.]+)-mac-(arm64|x64)\.dmg")))


@router.get("/downloads")
def downloads():
    """Desktop installers kept on this server, newest version of each."""
    found: dict[tuple, dict] = {}
    base = config.data_dir / "downloads"
    for path in sorted(base.iterdir()) if base.is_dir() else []:
        for system, pattern in INSTALLERS:
            if m := pattern.fullmatch(path.name):
                item = {"system": system, "arch": m[2], "version": m[1], "name": path.name, "size": path.stat().st_size}
                old = found.get((system, m[2]))
                if not old or _version(old["version"]) < _version(m[1]):
                    found[system, m[2]] = item
    return {"files": list(found.values()), "releases": config.downloads_url}


def _version(v: str) -> tuple:
    return tuple(int(x) for x in v.split(".") if x)


@router.get("/downloads/{name}")
def download(name: str):
    path = config.data_dir / "downloads" / name
    if not any(p.fullmatch(name) for _, p in INSTALLERS) or not path.is_file():
        raise HTTPException(404, "That download isn't available.")
    return FileResponse(path, media_type="application/octet-stream", filename=name)


@router.get("/admin/health")
def admin_health(_: dict = Depends(admin_user)):
    disk = shutil.disk_usage(config.data_dir)
    return {**ai.health(), "disk_free": disk.free, "disk_total": disk.total,
            "queue": db.one("SELECT COUNT(*) n FROM recordings WHERE status IN ('queued','processing')")["n"]}


@router.get("/health")
def health():
    try:
        db.one("SELECT 1")
    except sqlite3.Error:
        raise HTTPException(503, "Database unavailable.") from None
    return {"ok": True}
