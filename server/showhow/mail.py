"""Email through a Google Apps Script web app, so no mail server or SMTP password is needed."""
import base64
import json
import re
import secrets
from html import escape
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import db
from .auth import Limiter, admin_user, current_user
from .config import config

router = APIRouter(prefix="/api")
ASSETS = Path(__file__).parent / "assets"
# The server posts to this address, so nothing but an Apps Script web app is accepted.
SCRIPT_URL = re.compile(r"https://script\.google\.com/(a/macros/[\w.-]+|macros)/s/[\w-]+/exec")
tests = Limiter(5, 600)
PROBLEMS = {"wrong key": "The script has a different key. Copy it from Showhow again and deploy a new version.",
            "daily limit": "Google's daily email limit was reached. Try again tomorrow."}


class MailError(Exception):
    pass


def settings() -> dict:
    s = db.get_setting("email", {}) or {}
    if not s.get("key"):
        s = {"enabled": False, "url": "", **s, "key": secrets.token_urlsafe(32)}
        db.set_setting("email", s)
    return s


def available() -> bool:
    s = db.get_setting("email", {}) or {}
    return bool(s.get("enabled") and s.get("url"))


def render(heading: str, lead: str, card: str, facts: str, button: str, url: str) -> tuple[str, str]:
    """HTML and plain text. Tables and inline styles, because that is what mail apps understand."""
    values = {"HEADING": heading, "LEAD": lead, "CARD": card, "FACTS": facts, "BUTTON": button, "URL": url,
              "SETTINGS": f"{config.public_url}/settings#notifications"}
    html = (ASSETS / "mail.html").read_text("utf-8")
    html = re.sub(r"\{\{(\w+)\}\}", lambda m: escape(values[m[1]]), html)
    text = "\n\n".join(p for p in (heading, lead, f"{card}\n{facts}".strip(), f"{button}: {url}",
                                    f"Turn these emails off: {values['SETTINGS']}") if p)
    return html, text


def deliver(to: str, subject: str, html: str, text: str) -> None:
    s = settings()
    if not SCRIPT_URL.fullmatch(s["url"]):
        raise MailError("Email isn't set up.")
    logo = base64.b64encode((ASSETS / "mail-logo.png").read_bytes()).decode()
    body = {"key": s["key"], "to": to, "subject": " ".join(subject.split())[:200], "html": html, "text": text,
            "images": {"logo": logo}}
    try:
        # Apps Script answers a post with a redirect to the result.
        r = httpx.post(s["url"], content=json.dumps(body), headers={"Content-Type": "application/json"},
                       timeout=40, follow_redirects=True)
        answer = r.json()
    except httpx.HTTPError:
        raise MailError("Google couldn't be reached. Try again.") from None
    except ValueError:
        raise MailError("The script didn't answer. Check that it's deployed as a web app with access for Anyone.") from None
    if not isinstance(answer, dict) or not answer.get("ok"):
        error = answer.get("error") if isinstance(answer, dict) else None
        raise MailError(PROBLEMS.get(error, "Google couldn't send the email."))


def _length(seconds: float | None) -> str:
    s = round(seconds or 0)
    return f"{s} seconds" if s < 60 else f"{s // 60} min {s % 60} s"


def notify(user_id: int, kind: str, title: str, body: str, rec_id: str | None) -> bool:
    """Email someone who asked for it. A problem here must never affect the guide."""
    try:
        user = db.one("SELECT * FROM users WHERE id=?", user_id)
        if not user or not user["email_notify"] or user["disabled"] or not available():
            return False
        rec = db.one("SELECT title,doc,duration FROM recordings WHERE id=?", rec_id) if rec_id else None
        name, url = user["name"].split()[0], f"{config.public_url}/r/{rec_id}" if rec_id else config.public_url
        if kind == "ready" and rec:
            n = len(json.loads(rec["doc"] or "{}").get("steps", []))
            facts = f"{n} step{'s' * (n != 1)}, {_length(rec['duration'])} of video"
            html, text = render("Your guide is ready", f"Hi {name}, we turned your recording into a step-by-step guide.",
                                rec["title"], facts, "Open the guide", url)
            deliver(user["email"], f"Ready: {rec['title']}", html, text)
        elif kind in ("storage", "problem"):
            html, text = render(title, f"Hi {name}, this is about the server that runs Showhow.", "", body,
                                "Open settings", f"{config.public_url}/settings#{'storage' if kind == 'storage' else 'system'}")
            deliver(user["email"], title, html, text)
        else:
            html, text = render(title, f"Hi {name}, we couldn't finish one of your guides.", rec["title"] if rec else "",
                                body.removeprefix(f"{rec['title']}: ") if rec else body, "See what happened", url)
            deliver(user["email"], title, html, text)
        return True
    except Exception as exc:
        print(f"mail: not sent: {exc if isinstance(exc, MailError) else type(exc).__name__}", flush=True)
        return False


class Choice(BaseModel):
    on: bool


@router.put("/me/email-notifications")
def choose(body: Choice, user: dict = Depends(current_user)):
    if body.on and not available():
        raise HTTPException(409, "Email isn't set up on this server yet.")
    db.run("UPDATE users SET email_notify=? WHERE id=?", int(body.on), user["id"])
    return {"on": body.on}


@router.post("/me/email-notifications/test")
def test_mail(user: dict = Depends(current_user)):
    if not available():
        raise HTTPException(409, "Email isn't set up on this server yet.")
    tests.check(str(user["id"]))
    lead = f"Hi {user['name'].split()[0]}, this is how you'll hear from us when a guide is ready."
    html, text = render("Email notifications work", lead,
                        "Example guide", "8 steps, 1 min 42 s of video", "Open Showhow", config.public_url)
    try:
        deliver(user["email"], "Email notifications work", html, text)
    except MailError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"sent_to": user["email"]}


class EmailSettings(BaseModel):
    enabled: bool
    url: str = Field(max_length=400)


def _script(s: dict) -> str:
    return (ASSETS / "mail.gs").read_text("utf-8").replace("__KEY__", s["key"])


@router.get("/admin/email")
def get_email(_: dict = Depends(admin_user)):
    s = settings()
    return {"enabled": s["enabled"], "url": s["url"], "script": _script(s)}


@router.put("/admin/email")
def put_email(body: EmailSettings, admin: dict = Depends(admin_user)):
    url = body.url.strip()
    if (url or body.enabled) and not SCRIPT_URL.fullmatch(url):
        raise HTTPException(400, "Paste the web app URL. It starts with https://script.google.com/macros/s/ and ends with /exec.")
    db.set_setting("email", {**settings(), "enabled": body.enabled, "url": url})
    return get_email(admin)
