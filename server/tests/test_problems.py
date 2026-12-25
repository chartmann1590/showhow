"""Error reports from the apps and the server."""
import pytest

from showhow import db, notify, problems
from showhow.config import config

P = {"app": "desktop", "version": "1.1.0", "system": "Windows 11", "message": "The recorder stopped",
     "detail": r"at C:\Users\jo\app.js for jo@example.com on https://my.example/x and 10.1.2.3 " + "k" * 40}


@pytest.fixture
def told(monkeypatch):
    problems.incoming.hits.clear()
    out = []
    monkeypatch.setattr(notify, "send", lambda user, kind, title, body, rec=None: out.append((kind, body)))
    return out


def test_reports_reach_admins_once_and_without_personal_details(admin, member, told):
    for _ in range(3):
        assert member.post("/api/problems", json=P).status_code == 200
    member.post("/api/problems", json={**P, "app": "web", "message": "Another one"})
    rows = admin.get("/api/admin/problems").json()
    assert {(r["message"], r["count"]) for r in rows} == {("The recorder stopped", 3), ("Another one", 1)}
    text = next(r["detail"] for r in rows if r["count"] == 3)
    assert "someone" in text and not any(w in text for w in ("jo\\", "jo@", "my.example", "10.1.2.3", "kkkk"))
    assert told == [("problem", "In the desktop app: The recorder stopped")]
    assert member.get("/api/admin/problems").status_code == 403 and member.delete("/api/admin/problems").status_code == 403
    assert admin.delete("/api/admin/problems").status_code == 200 and admin.get("/api/admin/problems").json() == []


def test_reports_need_an_account_and_have_limits(new_client, member, told):
    assert new_client().post("/api/problems", json=P).status_code == 401
    assert member.post("/api/problems", json={**P, "detail": "x" * 5000}).status_code == 422
    assert member.post("/api/problems", json={**P, "app": "server"}).status_code == 422
    codes = [member.post("/api/problems", json={**P, "message": f"n{i}"}).status_code for i in range(40)]
    assert codes[-1] == 429


def test_only_the_latest_are_kept(member, told, monkeypatch):
    monkeypatch.setattr(problems, "KEPT", 5)
    for i in range(9):
        problems.add("web", "1", "", f"m{i}", "")
    assert db.one("SELECT COUNT(*) n FROM problems")["n"] == 5


def test_server_errors_are_reported(admin, told):
    try:
        raise ValueError("bad thing")
    except ValueError as exc:
        problems.server_error("Making a guide failed", exc)
    row = admin.get("/api/admin/problems").json()[0]
    assert row["app"] == "server" and row["message"].endswith("ValueError") and "bad thing" in row["detail"]


def test_the_desktop_app_can_find_its_update(new_client):
    """desktop/src/update.js looks for exactly these names."""
    base = config.data_dir / "downloads"
    base.mkdir(parents=True, exist_ok=True)
    for name in ("Showhow-1.9.0-win-x64.exe", "Showhow-1.10.0-win-x64.exe", "Showhow-1.10.0-mac-arm64.dmg"):
        (base / name).write_bytes(b"x")
    files = new_client().get("/api/downloads").json()["files"]
    assert {(f["system"], f["arch"], f["version"]) for f in files} == {("windows", "x64", "1.10.0"), ("mac", "arm64", "1.10.0")}
