import subprocess

import pytest
from fastapi.testclient import TestClient

from showhow import ai, auth, db, pipeline, storage
from showhow.config import config

ADMIN = {"email": "admin@example.com", "name": "Ada", "password": "correct horse battery"}
HOST = "https://guides.example.com"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "data_dir", tmp_path)
    monkeypatch.setattr(config, "public_url", HOST)
    monkeypatch.setattr(config, "extra_origins", [])
    monkeypatch.setattr(config, "whisper_url", "")
    monkeypatch.setattr(pipeline, "start", lambda: type("T", (), {"join": lambda *a, **k: None})())
    monkeypatch.setattr(storage, "start", lambda: None)
    for limiter in (auth.login_ip, auth.login_account, auth.pairing):
        limiter.hits.clear()
    auth._discovery.clear()
    from showhow.main import app
    db.init()
    return app


@pytest.fixture
def new_client(app):
    return lambda: TestClient(app, base_url=HOST, follow_redirects=False)


@pytest.fixture
def admin(new_client):
    c = new_client()
    assert c.post("/api/auth/register", json=ADMIN).status_code == 200
    return c


@pytest.fixture
def member(admin, new_client):
    body = {"email": "mo@example.com", "name": "Mo", "password": "another long password"}
    assert admin.post("/api/admin/users", json=body).status_code == 200
    c = new_client()
    assert c.post("/api/auth/login", json=body).status_code == 200
    return c


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    """Nine seconds: a plain page, a box at 3s, a different page at 6s."""
    path = tmp_path_factory.mktemp("clip") / "clip.webm"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=640x360:r=15:d=9", "-vf",
                    "drawbox=x=60:y=80:w=120:h=60:color=navy:t=fill:enable='gte(t,3)',"
                    "drawbox=x=0:y=0:w=640:h=200:color=teal:t=fill:enable='gte(t,6)'",
                    "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", str(path)], check=True)
    return path


@pytest.fixture
def fake_ai(monkeypatch):
    def look(sheet, hint, previous, narration):
        assert sheet.exists()
        return {"app": "Notes", "control": "New", "what_changed": "A box", "title": "Select New", "useful": True,
                "instruction": "Select New."}

    monkeypatch.setattr(ai, "look", look)
    monkeypatch.setattr(ai, "unload", lambda *a: None)
    monkeypatch.setattr(ai, "overview", lambda n, t: {"title": "Make a note", "summary": "S <b>", "purpose": "P",
                                                      "prerequisites": ["An account"], "outcome": "Done."})
    # A sloppy reply: a repeated note, one that doesn't exist, and the rest missing.
    monkeypatch.setattr(ai, "refine", lambda n, g, p, quick=False: [
        {"from": [1, 1, 99], "title": "Select New.", "instruction": "Select **New**.", "result": "", "tip": "Tip",
         "caption": "Selecting <New> {now}"}])


@pytest.fixture
def ready(member, clip, fake_ai):
    """A finished guide, made by the real pipeline with only the models replaced."""
    rec = member.post("/api/recordings", json={"source": "desktop"}).json()["id"]
    data = clip.read_bytes()
    assert member.put(f"/api/recordings/{rec}/upload?offset=0", content=data).json() == {"offset": len(data)}
    events = [{"type": "click", "t": 3.0, "x": 0.2, "y": 0.3}, {"type": "click", "t": 6.0, "x": 0.5, "y": 0.2}]
    assert member.post(f"/api/recordings/{rec}/finish", json={"events": events, "duration": 10.5}).status_code == 200
    pipeline.process(db.one("SELECT * FROM recordings WHERE id=?", rec))
    return rec
