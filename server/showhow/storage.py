"""Keeps the disk from filling up, copies guides to Google Drive, and warns admins in time.

Space is freed in this order, and only as much as needed:
  1. leftovers of finished jobs, and exports that can be made again
  2. videos with a checked copy in Google Drive, least recently used first. They still play, straight from Drive.
Nothing that exists only here is ever removed.
"""
import contextlib
import gzip
import json
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import db, drive, notify, problems
from .auth import Limiter, admin_user
from .config import config
from .mail import SCRIPT_URL

router = APIRouter(prefix="/api/admin/storage")
GB = 1 << 30
DAY = 86400
VIDEOS = ("video.mp4", "captioned.mp4")
DATA = "guide.zip"
SMALL = re.compile(r"poster\.jpg|captions\.(vtt|srt|ass)|shots/[0-9a-f]{8}-\d{1,9}\.jpg")
REC_ID = re.compile(r"[0-9a-f]{16}")
KEPT_SNAPSHOTS = 14
# Columns of a recording that a copy brings back.
COLUMNS = ("title", "source", "duration", "width", "height", "crop", "events", "transcript", "doc", "rev", "video_rev",
           "share_token", "created", "updated", "origin")
PRIVATE = ("oidc", "email", "drive", "vapid", "state_key")  # keys and secrets stay out of the copies

_wake = threading.Event()
_stop = threading.Event()
_space = threading.RLock()  # one at a time may remove videos or bring them back
_running = threading.Lock()  # one round at a time
_now: dict = {"doing": ""}
tests = Limiter(20, 600)


# ---------------------------------------------------------------- how full is it
def limits(total: int) -> dict:
    """Below `low` space is freed until `goal` is reached. Below `critical` nothing new is accepted."""
    low = min(max(3 * GB, total * 15 // 100), 50 * GB, total // 3)
    return {"low": low, "goal": low * 5 // 4, "critical": min(max(GB, total * 5 // 100), 10 * GB, total // 6)}


def state() -> dict:
    disk = shutil.disk_usage(config.data_dir)
    lim = limits(disk.total)
    level = "critical" if disk.free < lim["critical"] else "low" if disk.free < lim["low"] else "fine"
    return {"free": disk.free, "total": disk.total, "level": level, **lim}


def accepting() -> bool:
    """Whether there is room for something new. Asks for a clean-up when there isn't much."""
    s = state()
    if s["level"] != "fine":
        _wake.set()
    return s["level"] != "critical"


def _size(path: Path) -> int:
    with contextlib.suppress(OSError):
        return path.stat().st_size
    return 0


def usage() -> dict:
    out = {"videos": 0, "pictures": 0, "exports": 0, "apps": 0}
    if config.rec_dir.is_dir():
        for f in config.rec_dir.rglob("*"):
            kind = "videos" if f.suffix == ".mp4" or f.name == "raw.bin" else \
                "exports" if re.fullmatch(r"guide-\d+\.(pdf|zip)", f.name) else "pictures"
            if f.is_file():
                out[kind] += _size(f)
    out["apps"] = sum(_size(f) for f in (config.data_dir / "downloads").glob("*"))
    return out


# ------------------------------------------------------------------ freeing space
def _idle() -> list[dict]:
    return db.rows("SELECT id,updated FROM recordings WHERE status='ready' AND stage='' ORDER BY updated")


def tidy(everything: bool = False) -> None:
    """Remove what can be made again. Exports that are in use now and then are kept for a week if there is room."""
    now = time.time()
    for r in _idle():
        base = config.rec_dir / r["id"]
        for f in base.glob("guide-*"):
            with contextlib.suppress(OSError):
                old = now - f.stat().st_mtime > (300 if everything else 7 * DAY)
                if old and re.fullmatch(r"guide-\d+\.(pdf|zip)", f.name):
                    f.unlink()
        for f in (base / "tmp", base / "fetch", *base.glob("*.tmp.mp4"), *base.glob("*.part"), *base.glob(".*")):
            with contextlib.suppress(OSError):
                if now - f.stat().st_mtime > 6 * 3600:
                    shutil.rmtree(f) if f.is_dir() else f.unlink()


def _sig(path: Path) -> str:
    s = path.stat()
    return f"{s.st_size}:{s.st_mtime_ns}"


def _offload(enough) -> None:
    """Remove local videos that are safe in Google Drive, until `enough()`."""
    if not drive.enabled() or not (db.get_setting("storage", {}) or {}).get("offload", True):
        return
    with _space:
        for b in db.rows("SELECT b.*, r.updated AS used FROM backups b JOIN recordings r ON r.id=b.recording_id "
                         "WHERE b.away=0 AND b.name IN ('video.mp4','captioned.mp4') AND r.status='ready' AND r.stage='' "
                         "ORDER BY max(r.updated, b.updated)"):
            if enough():
                return
            path = config.rec_dir / b["recording_id"] / b["name"]
            if not path.exists() or _sig(path) != b["sig"]:
                continue  # it changed since, so that copy is out of date
            try:
                there = drive.get(b["drive_id"])
            except drive.Missing:
                _forget(b)
                continue
            if there.get("trashed") or there.get("md5Checksum") != b["md5"] or int(there.get("size", 0)) != b["size"]:
                _forget(b)
                continue
            # Someone may have started working on it while Google answered.
            if db.run("UPDATE backups SET away=1 WHERE recording_id=? AND name=? AND EXISTS(SELECT 1 FROM recordings "
                      "WHERE id=? AND status='ready' AND stage='')", b["recording_id"], b["name"], b["recording_id"]).rowcount:
                path.unlink(missing_ok=True)
                print(f"storage: {b['recording_id']}/{b['name']} now lives in Google Drive", flush=True)


def _forget(b: dict) -> None:
    db.run("DELETE FROM backups WHERE recording_id=? AND name=?", b["recording_id"], b["name"])


def make_room(need: int) -> bool:
    """Try to have `need` bytes free on top of the reserve."""
    def enough() -> bool:
        s = state()
        return s["free"] >= s["critical"] + need
    if not enough():
        tidy(True)
    if not enough():
        with contextlib.suppress(drive.DriveError):
            _offload(enough)
    return enough()


# --------------------------------------------------- videos that live in Google Drive
def away(rec_id: str, name: str) -> dict | None:
    return db.one("SELECT * FROM backups WHERE recording_id=? AND name=? AND away=1", rec_id, name)


def local(rec_id: str, name: str = "video.mp4") -> Path:
    """The path of a video, brought back from Google Drive when it isn't here."""
    path = config.rec_dir / rec_id / name
    if path.exists() or not away(rec_id, name):
        return path
    with _space:
        b = away(rec_id, name)
        if path.exists() or not b:
            return path
        if not make_room(b["size"]):
            raise drive.DriveError("There isn't enough free space on the server to bring the video back from Google Drive.")
        path.parent.mkdir(parents=True, exist_ok=True)
        drive.download(b["drive_id"], path, b["md5"])
        db.run("UPDATE backups SET away=0, sig=?, updated=? WHERE recording_id=? AND name=?",
               _sig(path), time.time(), rec_id, name)
    return path


# ------------------------------------------------------------------------ copies
def _row(rec_id: str, name: str) -> dict | None:
    return db.one("SELECT * FROM backups WHERE recording_id=? AND name=?", rec_id, name)


def _save(rec_id: str, name: str, sent: dict, sig: str) -> None:
    db.run("INSERT OR REPLACE INTO backups(recording_id,name,drive_id,md5,size,sig,away,updated) VALUES(?,?,?,?,?,?,0,?)",
           rec_id, name, sent["id"], sent.get("md5", ""), sent.get("size", 0), sig, time.time())


def _root() -> str:
    row = _row("", "folder")
    if row:
        with contextlib.suppress(drive.Missing):
            if not drive.get(row["drive_id"]).get("trashed"):
                return row["drive_id"]
        # The whole folder is gone, so every copy has to be made again.
        db.run("DELETE FROM backups WHERE away=0")
    old = drive.find("appProperties has { key='showhow' and value='root' }")
    root = old[0]["id"] if old else drive.folder("Showhow backup", None, {"showhow": "root"})
    _save("", "folder", {"id": root}, "")
    return root


def _label(title: str) -> str:
    return " ".join(re.sub(r"[\x00-\x1f]", " ", title).split())[:120] or "Guide"


def _pack(rec: dict, dst: Path) -> None:
    owner = db.one("SELECT email,name FROM users WHERE id=?", rec["user_id"])
    base = config.rec_dir / rec["id"]
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as z:
        z.writestr("guide.json", json.dumps({"format": 1, "id": rec["id"], "owner": owner, **{k: rec[k] for k in COLUMNS},
                                             "named": bool(db.get_setting(f"named:{rec['id']}"))}))
        for f in sorted(base.rglob("*")):
            name = f.relative_to(base).as_posix()
            if SMALL.fullmatch(name):
                z.write(f, name)


def _pending() -> list[dict]:
    """Guides with something that isn't in Google Drive yet, newest first."""
    out = []
    for r in db.rows("SELECT * FROM recordings WHERE status='ready' AND stage='' ORDER BY updated DESC"):
        have = {b["name"]: b for b in db.rows("SELECT * FROM backups WHERE recording_id=?", r["id"])}
        todo = [DATA] if have.get(DATA, {}).get("sig") != _data_sig(r) else []
        for name in VIDEOS:
            path = config.rec_dir / r["id"] / name
            with contextlib.suppress(OSError):
                if path.exists() and have.get(name, {}).get("sig") != _sig(path):
                    todo.append(name)
        if todo:
            out.append({**r, "todo": todo, "have": have})
    return out


def _data_sig(r: dict) -> str:
    return f"{r['rev']}:{r['video_rev']}:{r['share_token'] or ''}"


def _copy(rec: dict, root: str) -> None:
    rec_id, have = rec["id"], rec["have"]
    props, title = {"showhow": "guide", "rec": rec_id}, _label(rec["title"])
    home = have.get("folder")
    if not home:
        _save(rec_id, "folder", {"id": drive.folder(title, root, props)}, title)
    elif home["sig"] != title:
        drive.rename(home["drive_id"], title)
        db.run("UPDATE backups SET sig=? WHERE recording_id=? AND name='folder'", title, rec_id)
    home = _row(rec_id, "folder")
    if not home:
        return
    base = config.rec_dir / rec_id
    for name in rec["todo"]:
        path, sig = base / name, _data_sig(rec)
        if name == DATA:
            path = base / f"{DATA}.part"
            _pack(rec, path)
        elif path.exists():
            sig = _sig(path)
        else:
            continue
        old = have.get(name)
        try:
            args = path, name, home["drive_id"], {"showhow": "file", "rec": rec_id}
            try:
                sent = drive.upload(*args, old["drive_id"] if old else None, _meanwhile)
            except drive.Missing:
                if not old:
                    raise
                sent = drive.upload(*args, between=_meanwhile)
        finally:
            if name == DATA:
                path.unlink(missing_ok=True)
        # Deleted or changed while it was on its way: the next round deals with it.
        _save(rec_id, name, sent, sig)


def _snapshot(root: str) -> None:
    """A copy of the database once a day, without keys, secrets and sign-ins."""
    today = time.strftime("%Y-%m-%d")
    name = f"showhow-{today}.db.gz"
    if _row("", name):
        return
    tmp, packed = config.data_dir / ".snapshot.db", config.data_dir / ".snapshot.db.gz"
    try:
        tmp.unlink(missing_ok=True)
        c = sqlite3.connect(tmp)
        try:
            db.conn().backup(c)
            c.execute("PRAGMA journal_mode=DELETE")
            c.executemany("DELETE FROM settings WHERE key=?", [(k,) for k in PRIVATE])
            for table in ("sessions", "device_codes", "push_subs"):
                c.execute(f"DELETE FROM {table}")
            c.commit()
            c.execute("VACUUM")  # so nothing deleted is left in the file
        finally:
            c.close()
        with open(tmp, "rb") as f, gzip.open(packed, "wb") as z:
            shutil.copyfileobj(f, z)
        _save("", name, drive.upload(packed, name, root, {"showhow": "database"}), "")
    finally:
        tmp.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)
    kept = db.rows("SELECT * FROM backups WHERE recording_id='' AND name LIKE 'showhow-%' ORDER BY name DESC")
    for old in kept[KEPT_SNAPSHOTS:]:
        drive.trash(old["drive_id"])
        _forget(old)


def _follow_deletions() -> None:
    """A guide that was deleted here goes to the trash there."""
    for b in db.rows("SELECT * FROM backups WHERE name='folder' AND recording_id<>'' "
                     "AND recording_id NOT IN (SELECT id FROM recordings)"):
        drive.trash(b["drive_id"])
        db.run("DELETE FROM backups WHERE recording_id=?", b["recording_id"])


def _compare() -> None:
    """Once a day: is everything we count on still in Google Drive?"""
    if time.time() - (db.get_setting("storage_compared") or 0) < DAY:
        return
    there = {f["id"]: f for f in drive.find("appProperties has { key='showhow' and value='file' }")}
    lost = 0
    for b in db.rows("SELECT * FROM backups WHERE name IN ('video.mp4','captioned.mp4','guide.zip')"):
        f = there.get(b["drive_id"])
        if f and f.get("md5Checksum") == b["md5"]:
            continue
        if b["away"]:
            lost += 1  # keep the record: it plays again once someone takes it out of the trash
        else:
            _forget(b)
    homes = {f["id"] for f in drive.find("appProperties has { key='showhow' and value='guide' }")}
    for b in db.rows("SELECT * FROM backups WHERE name='folder' AND recording_id<>''"):
        if b["drive_id"] not in homes:
            _forget(b)
    db.set_setting("storage_compared", time.time())
    if lost:
        alert("lost", "Videos are missing from Google Drive",
              f"{lost} video{'s' * (lost != 1)} that Showhow keeps in Google Drive can't be found there. Look in the trash in "
              "Google Drive and restore them. Google deletes them for good after 30 days.", 1)
    else:
        calm("lost")


def _drive_room() -> dict:
    s = drive.space()
    db.set_setting("drive_space", s)
    left = None if s["total"] is None else s["total"] - s["used"]
    if left is not None and left < max(GB, s["total"] // 20):
        alert("drive-space", "Google Drive is almost full",
              f"{_gb(left)} is left in the Google account that keeps the copies. New guides can't be copied once it is full.", 3)
    else:
        calm("drive-space")
    return s


def back_up() -> None:
    root = _root()
    _drive_room()
    _follow_deletions()
    _compare()
    _snapshot(root)
    todo = _pending()
    for i, rec in enumerate(todo):
        if _stop.is_set():
            return
        _now["doing"] = f"Copying guide {i + 1} of {len(todo)} to Google Drive"
        now = db.one("SELECT * FROM recordings WHERE id=? AND status='ready' AND stage=''", rec["id"])
        if now:
            try:
                _copy({**now, "todo": rec["todo"], "have": rec["have"]}, root)
            except drive.Missing:  # its folder was removed from Google Drive, so it gets a new one next time
                db.run("DELETE FROM backups WHERE recording_id=? AND away=0", rec["id"])
        if state()["level"] != "fine":
            _offload(_reached_goal)
    db.set_setting("backup_ok", time.time())


def _meanwhile() -> None:
    """A long video can take hours on a slow line. Space is looked after between its pieces."""
    if state()["level"] != "fine":
        tidy(True)
        _offload(_reached_goal)
    _watch_space()


def _reached_goal() -> bool:
    s = state()
    return s["free"] >= s["goal"]


# ------------------------------------------------------------------------ alerts
def _gb(n: int) -> str:
    return f"{n / GB:.1f} GB"


def alert(key: str, title: str, body: str, days: float) -> None:
    """Tell every admin, and remind them every so many days while it lasts."""
    sent = db.get_setting("storage_alerts", {}) or {}
    if time.time() - sent.get(key, 0) < days * DAY:
        return
    db.set_setting("storage_alerts", {**sent, key: time.time()})
    print(f"storage: {title}: {body}", flush=True)
    for u in db.rows("SELECT id FROM users WHERE role='admin' AND disabled=0"):
        notify.send(u["id"], "storage", title, body)


def calm(key: str) -> None:
    sent = db.get_setting("storage_alerts", {}) or {}
    if sent.pop(key, None):
        db.set_setting("storage_alerts", sent)


def _watch_space() -> None:
    s = state()
    advice = "Showhow can't free any more by itself. Delete guides you no longer need, or give the server a larger disk."
    if not drive.enabled():
        advice = ("Connect Google Drive under Settings, Storage, and Showhow frees space by itself. "
                  "Or delete guides you no longer need.")
    if s["level"] == "critical":
        alert("critical", "Showhow is out of space",
              f"Only {_gb(s['free'])} of {_gb(s['total'])} is free, so new recordings are paused. {advice}", 1)
    elif s["level"] == "low":
        alert("low", "Showhow is running low on space", f"{_gb(s['free'])} of {_gb(s['total'])} is free. {advice}", 3)
        calm("critical")
    else:
        calm("low")
        calm("critical")


# ----------------------------------------------------------------- the daily work
def round_trip() -> None:
    with _running:
        try:
            _now["doing"] = "Tidying up"
            tidy(state()["level"] != "fine")
            if drive.enabled():
                try:
                    back_up()
                    if state()["level"] != "fine":
                        _offload(_reached_goal)
                    db.set_setting("backup_trouble", None)
                    calm("backup")
                except drive.DriveError as exc:
                    _trouble(str(exc), isinstance(exc, drive.Full))
            _watch_space()
        finally:
            _now["doing"] = ""


def _trouble(message: str, at_once: bool = False) -> None:
    old = db.get_setting("backup_trouble") or {"since": time.time()}
    db.set_setting("backup_trouble", {"since": old["since"], "message": message})
    print(f"storage: {message}", flush=True)
    if at_once or time.time() - old["since"] > 6 * 3600:  # Google being away for a moment is nobody's problem
        alert("backup", "Copies to Google Drive have stopped", message, 2)


def wake() -> None:
    _wake.set()


def start() -> threading.Thread:
    _stop.clear()
    t = threading.Thread(target=_loop, name="storage", daemon=True)
    t.start()
    return t


def stop() -> None:
    _stop.set()
    _wake.set()


def _loop() -> None:
    _stop.wait(15)
    while not _stop.is_set():
        _wake.clear()
        try:
            round_trip()
        except Exception as exc:
            print(f"storage: {type(exc).__name__}: {exc}", flush=True)
            problems.server_error("Looking after storage failed", exc)
        _wake.wait(600)
        _stop.wait(5)  # several things often finish together


# --------------------------------------------------------------------- bringing back
def bring_back(admin_id: int) -> int:
    """Add guides that are in Google Drive but not here. Their videos stay there and play from there."""
    added = 0
    with _running:
        _now["doing"] = "Bringing guides back from Google Drive"
        try:
            _follow_deletions()
            files: dict[str, dict] = {}
            for f in drive.find("appProperties has { key='showhow' and value='file' }"):
                files.setdefault(f.get("appProperties", {}).get("rec", ""), {})[f["name"]] = f
            for home in drive.find("appProperties has { key='showhow' and value='guide' }"):
                rec_id = home.get("appProperties", {}).get("rec", "")
                mine = files.get(rec_id, {})
                if REC_ID.fullmatch(rec_id) and DATA in mine and not db.one("SELECT 1 FROM recordings WHERE id=?", rec_id):
                    added += _unpack(rec_id, home, mine, admin_id)
        finally:
            _now["doing"] = ""
    return added


def _unpack(rec_id: str, home: dict, files: dict, admin_id: int) -> int:
    base = config.rec_dir / rec_id
    base.mkdir(parents=True, exist_ok=True)
    pack = base / DATA
    drive.download(files[DATA]["id"], pack, files[DATA]["md5Checksum"])
    try:
        with zipfile.ZipFile(pack) as z:
            guide = json.loads(z.read("guide.json"))
            if guide.get("format") != 1 or guide.get("id") != rec_id or not guide.get("doc"):
                return 0
            (base / "shots").mkdir(exist_ok=True)
            for name in z.namelist():
                if SMALL.fullmatch(name):
                    (base / name).write_bytes(z.read(name))
    except (zipfile.BadZipFile, KeyError, ValueError):
        print(f"storage: the copy of {rec_id} can't be read", flush=True)
        return 0
    finally:
        pack.unlink(missing_ok=True)
    owner = db.one("SELECT id FROM users WHERE email=?", (guide.get("owner") or {}).get("email", ""))
    row = {k: guide.get(k) for k in COLUMNS}
    if row["share_token"] and db.one("SELECT 1 FROM recordings WHERE share_token=?", row["share_token"]):
        row["share_token"] = None
    db.run(f"INSERT INTO recordings(id,user_id,status,progress,{','.join(row)}) VALUES(?,?,'ready',1,{','.join('?' * len(row))})",
           rec_id, owner["id"] if owner else admin_id, *row.values())
    if guide.get("named"):
        db.set_setting(f"named:{rec_id}", True)
    _save(rec_id, "folder", {"id": home["id"]}, home["name"])
    for name, f in files.items():
        if name == DATA or name in VIDEOS:
            _save(rec_id, name, {"id": f["id"], "md5": f["md5Checksum"], "size": int(f["size"])},
                  _data_sig({**row}) if name == DATA else "")
            if name in VIDEOS and not (base / name).exists():
                db.run("UPDATE backups SET away=1 WHERE recording_id=? AND name=?", rec_id, name)
    return 1


# --------------------------------------------------------------------------- API
class DriveSettings(BaseModel):
    enabled: bool
    url: str = Field(max_length=400)
    offload: bool = True


@router.get("")
def get_storage(_: dict = Depends(admin_user)):
    s, d = state(), drive.settings()
    count = db.one("SELECT COUNT(*) n FROM recordings WHERE status='ready'")["n"]
    trouble = db.get_setting("backup_trouble")
    return {**{k: s[k] for k in ("free", "total", "level", "low")}, "usage": usage(), "guides": count,
            "copied": max(0, count - len(_pending())) if drive.connected() else 0,
            "away": db.one("SELECT COUNT(DISTINCT recording_id) n FROM backups WHERE away=1")["n"],
            "doing": _now["doing"], "last": db.get_setting("backup_ok"), "trouble": trouble["message"] if trouble else "",
            "drive_space": db.get_setting("drive_space"), "enabled": d["enabled"], "url": d["url"],
            "offload": (db.get_setting("storage", {}) or {}).get("offload", True),
            "script": drive.script(), "manifest": drive.manifest()}


@router.put("")
def put_storage(body: DriveSettings, admin: dict = Depends(admin_user)):
    url, old = body.url.strip(), drive.settings()
    kept = db.one("SELECT * FROM backups WHERE away=1 LIMIT 1")
    if (url or body.enabled) and not SCRIPT_URL.fullmatch(url):
        raise HTTPException(400, "Paste the web app URL. It starts with https://script.google.com/macros/s/ and ends with /exec.")
    if not url and kept:
        raise HTTPException(409, "Some videos are only in Google Drive, so the address is still needed. "
                                 "Turn off the switch to stop new copies.")
    if url and (url != old["url"] or (body.enabled and not old["enabled"])):
        tests.check("drive")
        drive.forget_pass()
        try:
            db.set_setting("drive_space", drive.space(url))
            if kept:
                drive.get(kept["drive_id"], url)
        except drive.Missing:
            raise HTTPException(409, "That script can't see the videos Showhow already keeps in Google Drive. "
                                     "Use the same script project as before.") from None
        except drive.DriveError as exc:
            raise HTTPException(502, str(exc)) from None
    db.set_setting("drive", {**old, "enabled": body.enabled, "url": url})
    db.set_setting("storage", {"offload": body.offload})
    db.set_setting("backup_trouble", None)
    wake()
    return get_storage(admin)


@router.post("/run")
def run_now(admin: dict = Depends(admin_user)):
    wake()
    return get_storage(admin)


@router.post("/restore")
def restore(admin: dict = Depends(admin_user)):
    if not drive.connected():
        raise HTTPException(409, "Google Drive isn't connected.")
    if _running.locked():
        raise HTTPException(409, "Showhow is busy with the copies. Try again in a few minutes.")
    tests.check("drive")

    def work() -> None:
        try:
            n = bring_back(admin["id"])
            title = f"{n} guide{'s' * (n != 1)} brought back" if n else "No guides were missing"
            notify.send(admin["id"], "storage", title, "Everything that Showhow has in Google Drive is on your server again.")
        except Exception as exc:
            print(f"storage: restore: {type(exc).__name__}: {exc}", flush=True)
            notify.send(admin["id"], "storage", "Guides couldn't be brought back",
                        str(exc) if isinstance(exc, drive.DriveError) else "Something went wrong. Look in the server log.")
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}
