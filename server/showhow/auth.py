"""Accounts, sessions, desktop pairing and OpenID Connect single sign-on."""
import base64
import hashlib
import hmac
import json
import secrets
import shutil
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlencode

import httpx
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import db
from .config import config

router = APIRouter(prefix="/api")
_ph = PasswordHasher()
_DUMMY = _ph.hash("not-a-real-password")
COOKIE = "showhow_session"
OIDC_COOKIE = "showhow_oidc"
CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ23456789"


# ---------------------------------------------------------------- rate limits
class Limiter:
    """Sliding window limiter held in memory; good enough for a single process."""

    def __init__(self, limit: int, window: int):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.time()
        with self.lock:
            if len(self.hits) > 5000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and v[-1] > now - self.window})
            q = self.hits[key]
            while q and q[0] < now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
            q.append(now)

    def clear(self, key: str) -> None:
        with self.lock:
            self.hits.pop(key, None)


login_ip = Limiter(30, 600)
login_account = Limiter(8, 600)
pairing = Limiter(20, 600)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ------------------------------------------------------------------- sessions
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def is_https(request: Request) -> bool:
    return request.url.scheme == "https"


def create_session(user_id: int, kind: str, label: str) -> str:
    token, now = secrets.token_urlsafe(32), time.time()
    days = config.session_days if kind == "web" else 365
    db.run("DELETE FROM sessions WHERE expires<?", now)
    db.run("INSERT INTO sessions(token_hash,user_id,kind,label,created,last_seen,expires) VALUES(?,?,?,?,?,?,?)",
           _hash(token), user_id, kind, label[:120], now, now, now + days * 86400)
    return token


def browser_label(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
                                   ("Safari", "Safari")) if k in ua), "Browser")
    system = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
                                  ("iPad", "iPad"), ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "")
    return f"{browser} on {system}" if system else browser


def set_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=config.session_days * 86400, httponly=True, samesite="lax",
                        secure=is_https(request), path="/")


def session_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE)


def current_user(request: Request) -> dict:
    token = session_token(request)
    if token:
        row = db.one("""SELECT u.*, s.id AS session_id, s.last_seen, s.kind AS session_kind FROM sessions s
                        JOIN users u ON u.id=s.user_id
                        WHERE s.token_hash=? AND s.expires>? AND u.disabled=0""", _hash(token), time.time())
        if row:
            if time.time() - row["last_seen"] > 300:
                db.run("UPDATE sessions SET last_seen=? WHERE id=?", time.time(), row["session_id"])
            return row
    raise HTTPException(401, "Sign in to continue.")


def admin_user(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Only admins can do that.")
    return user


def public_user(u: dict) -> dict:
    return {"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"],
            "has_password": bool(u["password_hash"]), "sso": bool(u["oidc_sub"]), "disabled": bool(u["disabled"]),
            "email_notify": bool(u["email_notify"])}


# ------------------------------------------------------------------- accounts
class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=1, max_length=256)


class NewUser(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=10, max_length=256)


def create_user(email: str, name: str, password: str | None, role: str = "member",
                iss: str | None = None, sub: str | None = None) -> dict:
    try:
        cur = db.run("INSERT INTO users(email,name,password_hash,role,oidc_iss,oidc_sub,created) VALUES(?,?,?,?,?,?,?)",
                     email.strip().lower(), name.strip(), _ph.hash(password) if password else None, role, iss, sub,
                     time.time())
    except db.sqlite3.IntegrityError:
        raise HTTPException(409, "An account with that email already exists.") from None
    return db.one("SELECT * FROM users WHERE id=?", cur.lastrowid)


def set_password(user_id: int, password: str) -> None:
    db.run("UPDATE users SET password_hash=? WHERE id=?", _ph.hash(password), user_id)


def oidc_settings() -> dict:
    s = db.get_setting("oidc", {}) or {}
    return {"enabled": False, "name": "SSO", "issuer": "", "client_id": "", "client_secret": "",
            "auto_create": True, "allowed_domains": "", **s}


@router.get("/session")
def session_info(request: Request):
    """Everything the sign-in screen needs, plus the current user when there is one."""
    try:
        user = public_user(current_user(request))
    except HTTPException:
        user = None
    oidc = oidc_settings()
    return {"user": user, "needs_setup": db.one("SELECT 1 FROM users LIMIT 1") is None,
            "allow_signup": bool(db.get_setting("allow_signup", False)),
            "password_login": bool(db.get_setting("password_login", True)) or not oidc["enabled"],
            "youtube": config.youtube,
            "email_available": bool((db.get_setting("email", {}) or {}).get("enabled")),
            "sso": {"name": oidc["name"]} if oidc["enabled"] else None}


_setup_lock = threading.Lock()


@router.post("/auth/register")
def register(body: NewUser, request: Request, response: Response):
    login_ip.check(client_ip(request))
    with _setup_lock:
        first = db.one("SELECT 1 FROM users LIMIT 1") is None
        if not first and not db.get_setting("allow_signup", False):
            raise HTTPException(403, "Sign-up is closed. Ask an admin to add you.")
        user = create_user(body.email, body.name, body.password, "admin" if first else "member")
    set_cookie(response, request, create_session(user["id"], "web", browser_label(request)))
    return public_user(user)


@router.post("/auth/login")
def login(body: Credentials, request: Request, response: Response):
    email = body.email.strip().lower()
    login_ip.check(client_ip(request))
    login_account.check(email)
    if not db.get_setting("password_login", True) and oidc_settings()["enabled"]:
        raise HTTPException(403, "Password sign-in is turned off. Use single sign-on.")
    user = db.one("SELECT * FROM users WHERE email=?", email)
    try:
        _ph.verify(user["password_hash"] if user and user["password_hash"] else _DUMMY, body.password)
        ok = bool(user and user["password_hash"] and not user["disabled"])
    except (VerificationError, InvalidHashError):
        ok = False
    if not ok:
        raise HTTPException(401, "That email and password don't match.")
    login_account.clear(email)
    set_cookie(response, request, create_session(user["id"], "web", browser_label(request)))
    return public_user(user)


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = session_token(request)
    if token:
        db.run("DELETE FROM sessions WHERE token_hash=?", _hash(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class Profile(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.patch("/me")
def update_me(body: Profile, user: dict = Depends(current_user)):
    db.run("UPDATE users SET name=? WHERE id=?", body.name.strip(), user["id"])
    return public_user(db.one("SELECT * FROM users WHERE id=?", user["id"]))


@router.delete("/me")
def delete_me(response: Response, user: dict = Depends(current_user)):
    if user["role"] == "admin" and not db.one("SELECT 1 FROM users WHERE role='admin' AND disabled=0 AND id<>?", user["id"]):
        raise HTTPException(409, "You're the only admin. Make someone else an admin first.")
    ids = [r["id"] for r in db.rows("SELECT id FROM recordings WHERE user_id=?", user["id"])]
    db.run("DELETE FROM users WHERE id=?", user["id"])  # everything else follows by foreign key
    for rec_id in ids:
        db.run("DELETE FROM settings WHERE key=?", f"named:{rec_id}")
        shutil.rmtree(config.rec_dir / rec_id, ignore_errors=True)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class PasswordChange(BaseModel):
    current: str = Field(default="", max_length=256)
    new: str = Field(min_length=10, max_length=256)


@router.post("/me/password")
def change_password(body: PasswordChange, user: dict = Depends(current_user)):
    login_account.check(f"pw:{user['id']}")
    if user["password_hash"]:
        try:
            _ph.verify(user["password_hash"], body.current)
        except (VerificationError, InvalidHashError):
            raise HTTPException(400, "Your current password isn't right.") from None
    set_password(user["id"], body.new)
    db.run("DELETE FROM sessions WHERE user_id=? AND id<>?", user["id"], user["session_id"])
    return {"ok": True}


@router.get("/me/sessions")
def my_sessions(user: dict = Depends(current_user)):
    items = db.rows("SELECT id,kind,label,created,last_seen FROM sessions WHERE user_id=? AND expires>? "
                    "ORDER BY last_seen DESC", user["id"], time.time())
    return [{**s, "current": s["id"] == user["session_id"]} for s in items]


@router.delete("/me/sessions/{sid}")
def end_session(sid: int, user: dict = Depends(current_user)):
    db.run("DELETE FROM sessions WHERE id=? AND user_id=?", sid, user["id"])
    return {"ok": True}


# ----------------------------------------------- desktop pairing (RFC 8628 style)
class DeviceStart(BaseModel):
    label: str = Field(default="Desktop app", max_length=100)


@router.post("/device/start")
def device_start(body: DeviceStart, request: Request):
    pairing.check("start:" + client_ip(request))
    device, now = secrets.token_urlsafe(32), time.time()
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    code = f"{code[:4]}-{code[4:]}"
    db.run("DELETE FROM device_codes WHERE expires<?", now)
    db.run("INSERT INTO device_codes(device_hash,user_code,label,expires) VALUES(?,?,?,?)",
           _hash(device), code, body.label, now + 600)
    return {"device_code": device, "user_code": code, "path": f"/connect?code={code}", "expires_in": 600, "interval": 2}


class DevicePoll(BaseModel):
    device_code: str = Field(max_length=100)


@router.post("/device/token")
def device_token(body: DevicePoll):
    row = db.one("SELECT * FROM device_codes WHERE device_hash=? AND expires>?", _hash(body.device_code), time.time())
    if not row:
        raise HTTPException(410, "This sign-in request expired. Start again.")
    if not row["user_id"]:
        return {"status": "pending"}
    if db.run("DELETE FROM device_codes WHERE device_hash=?", row["device_hash"]).rowcount != 1:
        raise HTTPException(410, "This sign-in request was already used.")
    user = db.one("SELECT * FROM users WHERE id=? AND disabled=0", row["user_id"])
    if not user:
        raise HTTPException(403, "This account can't sign in.")
    return {"status": "approved", "token": create_session(user["id"], "desktop", row["label"]),
            "user": public_user(user)}


class DeviceApprove(BaseModel):
    code: str = Field(max_length=12)


@router.get("/device/{code}")
def device_lookup(code: str, user: dict = Depends(current_user)):
    pairing.check(f"code:{user['id']}")
    row = db.one("SELECT label FROM device_codes WHERE user_code=? AND expires>? AND user_id IS NULL",
                 code.strip().upper(), time.time())
    if not row:
        raise HTTPException(404, "That code isn't valid any more. Start again in the desktop app.")
    return row


@router.post("/device/approve")
def device_approve(body: DeviceApprove, user: dict = Depends(current_user)):
    pairing.check(f"code:{user['id']}")
    done = db.run("UPDATE device_codes SET user_id=? WHERE user_code=? AND expires>? AND user_id IS NULL",
                  user["id"], body.code.strip().upper(), time.time())
    if done.rowcount != 1:
        raise HTTPException(404, "That code isn't valid any more. Start again in the desktop app.")
    return {"ok": True}


# ------------------------------------------------------------- OpenID Connect
_discovery: dict[str, tuple[float, dict]] = {}


def discover(issuer: str) -> dict:
    issuer = issuer.rstrip("/")
    cached = _discovery.get(issuer)
    if cached and cached[0] > time.time() - 3600:
        return cached[1]
    r = httpx.get(issuer + "/.well-known/openid-configuration", timeout=10, follow_redirects=True)
    r.raise_for_status()
    meta = r.json()
    if meta["issuer"].rstrip("/") != issuer:
        raise ValueError(f"the provider reports a different issuer: {meta['issuer']}")
    _discovery[issuer] = (time.time(), meta)
    return meta


def _state_key() -> bytes:
    key = db.get_setting("state_key")
    if not key:
        db.run("INSERT OR IGNORE INTO settings(key,value) VALUES('state_key',?)", json.dumps(secrets.token_hex(32)))
        key = db.get_setting("state_key")
    return key.encode()


def _seal(data: dict) -> str:
    return jwt.encode({**data, "exp": int(time.time()) + 600}, _state_key(), algorithm="HS256")


def safe_next(target: str | None) -> str:
    """Only same-site paths; blocks //host and /\\host open redirects."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target \
            and all(ord(c) > 31 for c in target):
        return target
    return "/"


def request_origin(request: Request) -> str:
    """The address the browser used, if it is one we know; otherwise the main public URL."""
    origin = f"{request.url.scheme}://{request.headers.get('host', '')}"
    return origin if origin in config.extra_origins else config.public_url


def _fail(message: str) -> RedirectResponse:
    return RedirectResponse("/login?" + urlencode({"error": message}), 303)


@router.get("/auth/sso")
def sso_start(request: Request, next: str = "/"):
    s = oidc_settings()
    if not s["enabled"]:
        return _fail("Single sign-on isn't set up.")
    try:
        meta = discover(s["issuer"])
    except (httpx.HTTPError, ValueError, KeyError):
        return _fail("Couldn't reach the sign-in provider. Try again shortly.")
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    redirect = request_origin(request) + "/api/auth/sso/callback"
    params = {"response_type": "code", "client_id": s["client_id"], "redirect_uri": redirect,
              "scope": "openid email profile", "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    sep = "&" if "?" in meta["authorization_endpoint"] else "?"
    response = RedirectResponse(meta["authorization_endpoint"] + sep + urlencode(params), 303)
    sealed = _seal({"state": state, "nonce": nonce, "verifier": verifier, "redirect": redirect,
                    "next": safe_next(next)})
    response.set_cookie(OIDC_COOKIE, sealed, max_age=600, httponly=True, samesite="lax", secure=is_https(request),
                        path="/api/auth/sso")
    return response


def _signing_key(url: str, token: str):
    # Not PyJWKClient: its "Python-urllib" user agent is blocked by common bot filters such as Cloudflare's.
    r = httpx.get(url, timeout=10, follow_redirects=True)
    r.raise_for_status()
    keys = [k for k in jwt.PyJWKSet.from_dict(r.json()).keys if k.public_key_use in (None, "sig")]
    kid = jwt.get_unverified_header(token).get("kid")
    match = [k for k in keys if k.key_id == kid] if kid else keys if len(keys) == 1 else []
    if not match:
        raise ValueError("the token was signed with an unknown key")
    return match[0].key


def _verify_id_token(token: str, meta: dict, s: dict, nonce: str) -> dict:
    allowed = [a for a in meta.get("id_token_signing_alg_values_supported", ["RS256"])
               if a in ("RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA")]
    alg = jwt.get_unverified_header(token).get("alg")
    if alg == "HS256":  # symmetric providers sign with the client secret
        key, algs = s["client_secret"], ["HS256"]
        if not key:
            raise ValueError("missing client secret")
    else:
        key, algs = _signing_key(meta["jwks_uri"], token), allowed
    claims = jwt.decode(token, key, algorithms=algs, audience=s["client_id"], issuer=meta["issuer"], leeway=60,
                        options={"require": ["exp", "iat", "sub"]})
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise ValueError("nonce mismatch")
    return claims


@router.get("/auth/sso/callback")
def sso_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    s = oidc_settings()
    try:
        saved = jwt.decode(request.cookies.get(OIDC_COOKIE, ""), _state_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return _fail("That sign-in took too long. Try again.")
    if error or not code or not s["enabled"] or not hmac.compare_digest(saved["state"], state):
        return _fail("Sign-in was cancelled or couldn't be verified.")
    try:
        meta = discover(s["issuer"])
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": saved["redirect"],
                "code_verifier": saved["verifier"], "client_id": s["client_id"]}
        auth = None
        if s["client_secret"]:
            methods = meta.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
            if "client_secret_post" in methods:
                data["client_secret"] = s["client_secret"]
            else:
                auth = (s["client_id"], s["client_secret"])
        tokens = httpx.post(meta["token_endpoint"], data=data, auth=auth, timeout=15)
        tokens.raise_for_status()
        tokens = tokens.json()
        claims = _verify_id_token(tokens["id_token"], meta, s, saved["nonce"])
        if not claims.get("email") and meta.get("userinfo_endpoint") and tokens.get("access_token"):
            info = httpx.get(meta["userinfo_endpoint"], timeout=10,
                             headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()
            if info.get("sub") == claims["sub"]:
                claims = {**info, **claims}
    except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError) as exc:
        print(f"sso: sign-in rejected: {type(exc).__name__}: {exc}", flush=True)
        return _fail("The sign-in provider's reply couldn't be verified.")

    iss, sub, email = claims["iss"], str(claims["sub"]), str(claims.get("email") or "").strip().lower()
    user = db.one("SELECT * FROM users WHERE oidc_iss=? AND oidc_sub=?", iss, sub)
    if not user:
        if not email:
            return _fail("Your provider didn't share an email address.")
        domains = [d.strip().lower().lstrip("@") for d in s["allowed_domains"].split(",") if d.strip()]
        if domains and email.rsplit("@", 1)[-1] not in domains:
            return _fail("Your email domain isn't allowed here.")
        existing = db.one("SELECT * FROM users WHERE email=?", email)
        if existing:
            # Linking by email is only safe when the provider vouches for the address.
            if claims.get("email_verified") is not True or existing["oidc_sub"]:
                return _fail("An account with this email exists. Your provider must mark the email as verified to link it.")
            db.run("UPDATE users SET oidc_iss=?, oidc_sub=? WHERE id=?", iss, sub, existing["id"])
            user = existing
        elif s["auto_create"]:
            name = claims.get("name") or claims.get("preferred_username") or email.split("@")[0]
            first = db.one("SELECT 1 FROM users LIMIT 1") is None
            user = create_user(email, str(name)[:80], None, "admin" if first else "member", iss, sub)
        else:
            return _fail("You don't have an account here yet. Ask an admin to add you.")
    if user["disabled"]:
        return _fail("This account is turned off.")
    response = RedirectResponse(safe_next(saved.get("next")), 303)
    response.delete_cookie(OIDC_COOKIE, path="/api/auth/sso")
    set_cookie(response, request, create_session(user["id"], "web", browser_label(request)))
    return response


# ---------------------------------------------------------------------- admin
@router.get("/admin/users")
def list_users(_: dict = Depends(admin_user)):
    counts = {r["user_id"]: r["n"] for r in db.rows("SELECT user_id, COUNT(*) n FROM recordings GROUP BY user_id")}
    return [{**public_user(u), "recordings": counts.get(u["id"], 0)} for u in db.rows("SELECT * FROM users ORDER BY id")]


@router.post("/admin/users")
def add_user(body: NewUser, _: dict = Depends(admin_user)):
    return public_user(create_user(body.email, body.name, body.password))


class UserPatch(BaseModel):
    role: str | None = Field(default=None, pattern="^(admin|member)$")
    disabled: bool | None = None


@router.patch("/admin/users/{uid}")
def patch_user(uid: int, body: UserPatch, admin: dict = Depends(admin_user)):
    if uid == admin["id"]:
        raise HTTPException(400, "You can't change your own role or turn off your own account.")
    if body.role:
        db.run("UPDATE users SET role=? WHERE id=?", body.role, uid)
    if body.disabled is not None:
        db.run("UPDATE users SET disabled=? WHERE id=?", int(body.disabled), uid)
        if body.disabled:
            db.run("DELETE FROM sessions WHERE user_id=?", uid)
    user = db.one("SELECT * FROM users WHERE id=?", uid)
    if not user:
        raise HTTPException(404, "No such user.")
    return public_user(user)


class AccessSettings(BaseModel):
    allow_signup: bool = False
    password_login: bool = True
    enabled: bool = False
    name: str = Field(default="SSO", min_length=1, max_length=40)
    issuer: str = Field(default="", max_length=300)
    client_id: str = Field(default="", max_length=300)
    client_secret: str | None = Field(default=None, max_length=600)
    auto_create: bool = True
    allowed_domains: str = Field(default="", max_length=500)


@router.get("/admin/access")
def get_access(_: dict = Depends(admin_user)):
    s = oidc_settings()
    secret = s.pop("client_secret")
    return {**s, "has_secret": bool(secret), "allow_signup": bool(db.get_setting("allow_signup", False)),
            "password_login": bool(db.get_setting("password_login", True)),
            "redirect_uris": [o + "/api/auth/sso/callback" for o in [config.public_url, *config.extra_origins]]}


@router.put("/admin/access")
def put_access(body: AccessSettings, admin: dict = Depends(admin_user)):
    old = oidc_settings()
    issuer = body.issuer.strip().rstrip("/")
    if body.enabled:
        if not issuer or not body.client_id.strip():
            raise HTTPException(400, "Add the issuer URL and client ID before turning on single sign-on.")
        _discovery.pop(issuer, None)
        try:
            discover(issuer)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise HTTPException(400, f"Couldn't read that provider's settings: {exc}") from None
    if not body.password_login and not (body.enabled and admin["oidc_sub"]):
        raise HTTPException(400, "Sign in with SSO yourself once before turning off passwords, so you can't be locked out.")
    db.set_setting("allow_signup", body.allow_signup)
    db.set_setting("password_login", body.password_login)
    db.set_setting("oidc", {"enabled": body.enabled, "name": body.name.strip(), "issuer": issuer,
                            "client_id": body.client_id.strip(), "auto_create": body.auto_create,
                            "allowed_domains": body.allowed_domains,
                            "client_secret": old["client_secret"] if body.client_secret is None
                            else body.client_secret.strip()})
    return get_access(admin)
