"""Error reports from the apps, kept on this server. Nothing goes to GitHub unless an admin sends it."""
import re
import threading
import time
import traceback
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import __version__, db, notify
from .auth import Limiter, admin_user, current_user

router = APIRouter(prefix="/api")
DAY = 86400
KEPT = 200
incoming = Limiter(30, 3600)
_lock = threading.Lock()

HIDE = ((re.compile(r"(users|home)([\\/]+)[^\\/\s:\"']+", re.I), r"\1\2someone"),
        (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
        (re.compile(r"\b(?:https?|wss?)://[^\s\"')]+", re.I), "[address]"),
        (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[address]"),
        (re.compile(r"\b[\w-]{32,}\b"), "[key]"))


def clean(text: str) -> str:
    """Leave out names, addresses and keys, because reports may end up in a public issue."""
    for pattern, instead in HIDE:
        text = pattern.sub(instead, text)
    return text


def add(app: str, version: str, system: str, message: str, detail: str) -> None:
    message, detail, now = clean(message)[:300], clean(detail)[:4000], time.time()
    with _lock:
        old = db.one("SELECT id FROM problems WHERE app=? AND version=? AND message=?", app, version, message)
        if old:
            db.run("UPDATE problems SET count=count+1,last=?,detail=?,system=? WHERE id=?", now, detail, system, old["id"])
            return
        db.run("INSERT INTO problems(app,version,system,message,detail,count,first,last) VALUES(?,?,?,?,?,1,?,?)",
               app, version, system, message, detail, now, now)
        db.run("DELETE FROM problems WHERE last<? OR id NOT IN (SELECT id FROM problems ORDER BY last DESC LIMIT ?)",
               now - 90 * DAY, KEPT)
    # Many different errors at once are one piece of news.
    if now - (db.get_setting("problems_told") or 0) > 3600:
        db.set_setting("problems_told", now)
        where = {"desktop": "the desktop app", "web": "the website", "server": "the server"}[app]
        for u in db.rows("SELECT id FROM users WHERE role='admin' AND disabled=0"):
            notify.send(u["id"], "problem", "Something went wrong in Showhow", f"In {where}: {message}")


def server_error(message: str, exc: BaseException) -> None:
    """Report an error of the server itself. Never raises, since it is called while handling one."""
    try:
        add("server", __version__, "", f"{message}: {type(exc).__name__}", "".join(traceback.format_exception(exc))[-4000:])
    except Exception as again:
        print(f"problems: {type(again).__name__}: {again}", flush=True)


class Problem(BaseModel):
    app: Literal["desktop", "web"]
    version: str = Field(max_length=20)
    system: str = Field(default="", max_length=200)
    message: str = Field(min_length=1, max_length=300)
    detail: str = Field(default="", max_length=4000)


@router.post("/problems")
def report(body: Problem, user: dict = Depends(current_user)):
    incoming.check(str(user["id"]))
    add(body.app, body.version, body.system, body.message, body.detail)
    return {"ok": True}


@router.get("/admin/problems")
def problems(_: dict = Depends(admin_user)):
    return db.rows("SELECT * FROM problems ORDER BY last DESC LIMIT 50")


@router.delete("/admin/problems")
def clear(_: dict = Depends(admin_user)):
    db.run("DELETE FROM problems")
    return {"ok": True}
