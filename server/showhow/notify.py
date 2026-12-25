"""In-app notifications, Web Push and email."""
import base64
import json
import threading
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from pywebpush import WebPushException, webpush

from . import db, mail
from .auth import current_user
from .config import config

PAGES = {"storage": "/settings#storage", "problem": "/settings#system"}
router = APIRouter(prefix="/api")
# The server posts to these addresses, so only real browser push services are allowed.
PUSH_HOSTS = ("fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com", "push.apple.com")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def vapid() -> dict:
    keys = db.get_setting("vapid")
    if not keys:
        key = ec.generate_private_key(ec.SECP256R1())
        public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        keys = {"private": _b64(key.private_numbers().private_value.to_bytes(32, "big")), "public": _b64(public)}
        db.run("INSERT OR IGNORE INTO settings(key,value) VALUES('vapid',?)", json.dumps(keys))
        keys = db.get_setting("vapid")
    return keys


def send(user_id: int, kind: str, title: str, body: str, rec_id: str | None = None) -> None:
    cur = db.run("INSERT INTO notifications(user_id,recording_id,kind,title,body,created) VALUES(?,?,?,?,?,?)",
                 user_id, rec_id, kind, title, body, time.time())
    db.run("DELETE FROM notifications WHERE created<?", time.time() - 60 * 86400)
    payload = json.dumps({"title": title, "body": body, "tag": rec_id or f"n{cur.lastrowid}",
                          "url": f"/r/{rec_id}" if rec_id else PAGES.get(kind, "/")})
    threading.Thread(target=_push, args=(user_id, payload), daemon=True).start()
    threading.Thread(target=mail.notify, args=(user_id, kind, title, body, rec_id), daemon=True).start()


def _push(user_id: int, payload: str) -> int:
    ok, contact = 0, config.push_contact
    for s in db.rows("SELECT * FROM push_subs WHERE user_id=?", user_id):
        try:
            webpush({"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}}, payload,
                    vapid_private_key=vapid()["private"], vapid_claims={"sub": contact}, ttl=86400, timeout=10)
            ok += 1
        except WebPushException as exc:
            code = exc.response.status_code if exc.response is not None else None
            if code in (404, 410):
                db.run("DELETE FROM push_subs WHERE endpoint=?", s["endpoint"])
            else:
                print(f"push: failed with {code}", flush=True)
        except Exception as exc:
            print(f"push: failed: {type(exc).__name__}", flush=True)
    return ok


class Subscription(BaseModel):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


@router.get("/push/key")
def push_key(_: dict = Depends(current_user)):
    return {"key": vapid()["public"]}


@router.post("/push/subscribe")
def subscribe(body: Subscription, user: dict = Depends(current_user)):
    url = urlsplit(body.endpoint)
    host = url.hostname or ""
    if url.scheme != "https" or url.port not in (None, 443) or \
            not any(host == h or host.endswith("." + h) for h in PUSH_HOSTS):
        raise HTTPException(400, "This browser's push service isn't supported.")
    db.run("INSERT INTO push_subs(endpoint,user_id,p256dh,auth,created) VALUES(?,?,?,?,?) ON CONFLICT(endpoint) "
           "DO UPDATE SET user_id=excluded.user_id,p256dh=excluded.p256dh,auth=excluded.auth",
           body.endpoint, user["id"], body.p256dh, body.auth, time.time())
    return {"ok": True}


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.post("/push/unsubscribe")
def unsubscribe(body: Endpoint, user: dict = Depends(current_user)):
    db.run("DELETE FROM push_subs WHERE endpoint=? AND user_id=?", body.endpoint, user["id"])
    return {"ok": True}


@router.post("/push/test")
def test_push(user: dict = Depends(current_user)):
    sent = _push(user["id"], json.dumps({"title": "Notifications are on", "body": "You'll hear from us when a guide is ready.",
                                         "tag": "test", "url": "/settings"}))
    if not sent:
        raise HTTPException(502, "The test notification couldn't be delivered. Turn notifications off and on again.")
    return {"sent": sent}


@router.get("/notifications")
def notifications(user: dict = Depends(current_user)):
    return db.rows("SELECT id,recording_id,kind,title,body,read,created FROM notifications WHERE user_id=? "
                   "ORDER BY id DESC LIMIT 30", user["id"])


@router.post("/notifications/read")
def mark_read(user: dict = Depends(current_user)):
    db.run("UPDATE notifications SET read=1 WHERE user_id=?", user["id"])
    return {"ok": True}
