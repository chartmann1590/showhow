import json
import time
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from showhow import auth, db
from showhow.config import config

ISSUER = "https://sso.example.com"


def test_first_account_is_admin_then_signup_closes(admin, new_client):
    assert admin.get("/api/session").json()["user"]["role"] == "admin"
    r = new_client().post("/api/auth/register", json={"email": "x@example.com", "name": "X", "password": "long enough pw"})
    assert r.status_code == 403


def test_session_cookie_is_protected(admin, new_client):
    r = new_client().post("/api/auth/login", json={"email": "ADMIN@example.com", "password": "correct horse battery"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie


def test_wrong_passwords_are_limited(admin, new_client):
    c = new_client()
    codes = [c.post("/api/auth/login", json={"email": "admin@example.com", "password": f"no{i}"}).status_code for i in range(10)]
    assert codes[0] == 401 and codes[-1] == 429


def test_cross_site_writes_are_blocked(admin):
    r = admin.patch("/api/me", json={"name": "Evil"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert admin.patch("/api/me", json={"name": "Ada L"}, headers={"origin": "https://guides.example.com"}).status_code == 200


def test_members_cannot_use_admin_routes(member):
    for path in ("/api/admin/users", "/api/admin/access", "/api/admin/health"):
        assert member.get(path).status_code == 403


def test_disabling_someone_signs_them_out(admin, member):
    uid = member.get("/api/session").json()["user"]["id"]
    assert admin.patch(f"/api/admin/users/{uid}", json={"disabled": True}).status_code == 200
    assert member.get("/api/recordings").status_code == 401


def test_desktop_pairing_needs_approval_and_works_once(member, new_client):
    app = new_client()
    p = app.post("/api/device/start", json={"label": "Mac"}).json()
    poll = {"device_code": p["device_code"]}
    assert app.post("/api/device/token", json=poll).json() == {"status": "pending"}
    assert app.post("/api/device/approve", json={"code": p["user_code"]}).status_code == 401
    assert member.post("/api/device/approve", json={"code": p["user_code"].lower()}).status_code == 200
    token = app.post("/api/device/token", json=poll).json()["token"]
    assert app.post("/api/device/token", json=poll).status_code == 410
    assert app.get("/api/recordings", headers={"Authorization": f"Bearer {token}"}).status_code == 200


@pytest.mark.parametrize("target,expected", [("/r/1?a=b", "/r/1?a=b"), ("//evil.example", "/"), ("https://evil.example", "/"),
                                             ("/\\evil.example", "/"), ("/\t/evil.example", "/"), (None, "/")])
def test_redirect_targets_stay_on_site(target, expected):
    assert auth.safe_next(target) == expected


class Provider:
    """A tiny OpenID Connect provider standing in for Authentik, Entra and friends."""

    def __init__(self, monkeypatch):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims, self.sign_with, self.posted, self.kid = {}, self.key, None, "k1"
        meta = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize", "token_endpoint": ISSUER + "/token",
                "jwks_uri": ISSUER + "/jwks", "id_token_signing_alg_values_supported": ["RS256"]}
        monkeypatch.setattr(auth, "discover", lambda issuer: meta)
        monkeypatch.setattr(auth.httpx, "post", self.token)
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        self.jwks = {"keys": [{**jwk, "kid": "enc", "use": "enc"}, {**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}
        monkeypatch.setattr(auth.httpx, "get", self.keys)

    def keys(self, url, **_):
        assert url == ISSUER + "/jwks"
        return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: self.jwks})()

    def token(self, url, data, **_):
        self.posted = data
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "client", "sub": "u1", "iat": now, "exp": now + 60, "email": "new@example.com",
                  "email_verified": True, "name": "New Person", "nonce": self.nonce, **self.claims}
        body = {"id_token": jwt.encode(claims, self.sign_with, algorithm="RS256", headers={"kid": self.kid}), "access_token": "x"}
        return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: json.loads(json.dumps(body))})()

    def sign_in(self, client, next="/", state=None):
        r = client.get("/api/auth/sso", params={"next": next})
        q = parse_qs(urlsplit(r.headers["location"]).query)
        assert q["code_challenge_method"] == ["S256"]
        self.nonce = q["nonce"][0]
        return client.get("/api/auth/sso/callback", params={"code": "c", "state": state or q["state"][0]})


@pytest.fixture
def sso(admin, monkeypatch):
    p = Provider(monkeypatch)
    r = admin.put("/api/admin/access", json={"enabled": True, "name": "Authentik", "issuer": ISSUER, "client_id": "client",
                                             "client_secret": "s3cret"})
    assert r.status_code == 200, r.text
    assert "s3cret" not in r.text and r.json()["has_secret"]
    return p


def test_sso_creates_a_member_and_returns_to_the_page(sso, new_client):
    c = new_client()
    r = sso.sign_in(c, "/connect?code=AB")
    assert r.headers["location"] == "/connect?code=AB"
    user = c.get("/api/session").json()["user"]
    assert user["email"] == "new@example.com" and user["role"] == "member" and user["sso"]
    assert sso.posted["code_verifier"] and sso.posted["redirect_uri"] == "https://guides.example.com/api/auth/sso/callback"


@pytest.mark.parametrize("claims", [{"nonce": "wrong"}, {"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": 1}])
def test_sso_rejects_bad_tokens(sso, new_client, claims):
    sso.claims = claims
    c = new_client()
    assert sso.sign_in(c).headers["location"].startswith("/login?error=")
    assert c.get("/api/session").json()["user"] is None


def test_sso_rejects_a_forged_signature_and_state(sso, new_client):
    c = new_client()
    assert sso.sign_in(c, state="forged").headers["location"].startswith("/login?error=")
    sso.sign_with = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert sso.sign_in(c).headers["location"].startswith("/login?error=")


def test_sso_rejects_unknown_and_encryption_keys(sso, new_client):
    c = new_client()
    for sso.kid in ("other", "enc"):
        assert sso.sign_in(c).headers["location"].startswith("/login?error=")


def test_sso_links_an_existing_account_only_when_verified(sso, new_client):
    sso.claims = {"email": "admin@example.com", "email_verified": False}
    c = new_client()
    assert "/login?error=" in sso.sign_in(c).headers["location"]
    sso.claims = {"email": "admin@example.com", "email_verified": True}
    assert sso.sign_in(c).headers["location"] == "/"
    assert c.get("/api/session").json()["user"]["role"] == "admin"


def test_passwords_cannot_be_turned_off_before_sso_works(admin):
    assert admin.put("/api/admin/access", json={"password_login": False}).status_code == 400


def test_people_can_delete_themselves_and_everything_they_made(admin, member, ready):
    assert (config.rec_dir / ready).is_dir()
    assert member.delete("/api/me").status_code == 200
    assert member.get("/api/session").json()["user"] is None
    assert not (config.rec_dir / ready).exists()
    assert not db.one("SELECT 1 FROM recordings") and len(admin.get("/api/admin/users").json()) == 1


def test_the_only_admin_cannot_delete_themselves(admin):
    assert admin.delete("/api/me").status_code == 409
    assert admin.get("/api/session").json()["user"]
