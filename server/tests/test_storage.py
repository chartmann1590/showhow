"""Freeing space, copies in Google Drive, alerts and bringing guides back, against a stand-in for Google."""
import collections
import gzip
import hashlib
import json
import os
import re
import sqlite3
import time
from urllib.parse import parse_qs

import httpx
import pytest

from showhow import db, drive, mail, notify, pipeline, storage
from showhow.config import config

URL = "https://script.google.com/macros/s/AKfycb_drive/exec"
Disk = collections.namedtuple("Disk", "total used free")


class Google:
    """Apps Script and as much of Drive as Showhow uses."""

    def __init__(self):
        self.files, self.sessions, self.count, self.key = {}, {}, 0, None
        self.limit, self.used, self.token, self.trouble = 15 << 30, 0, "pass-1", []

    def shown(self, f):
        return {k: v for k, v in f.items() if k != "data"}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path, q = r.url.path, {k: v[0] for k, v in parse_qs(r.url.query.decode()).items()}
        if r.url.host == "script.google.com":
            ok = json.loads(r.content)["key"] == self.key
            return httpx.Response(200, json={"ok": True, "token": self.token} if ok else {"ok": False, "error": "wrong key"})
        if path.startswith("/session/"):
            return self.receive(r, path.split("/")[-1])
        if r.headers["authorization"] != f"Bearer {self.token}":
            return httpx.Response(401, json={"error": {}})
        if path.endswith("/about"):
            return httpx.Response(200, json={"storageQuota": {"usage": str(self.used), "limit": str(self.limit)}})
        file_id = path.split("/files")[1].strip("/")
        if file_id and file_id not in self.files:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        if r.method == "GET" and file_id and q.get("alt") == "media":
            data = self.files[file_id]["data"]
            assert r.headers["accept-encoding"] == "identity"
            if m := re.fullmatch(r"bytes=(\d+)-(\d*)", r.headers.get("range", "")):
                a, b = int(m[1]), int(m[2] or len(data) - 1)
                return httpx.Response(206, content=data[a:b + 1], headers={"content-range": f"bytes {a}-{b}/{len(data)}"})
            return httpx.Response(200, content=data)
        if r.method == "GET" and file_id:
            return httpx.Response(200, json=self.shown(self.files[file_id]))
        if r.method == "GET":
            want = re.search(r"value='(\w+)'", q["q"])[1]
            return httpx.Response(200, json={"files": [self.shown(f) for f in self.files.values()
                                                       if f["appProperties"].get("showhow") == want and not f.get("trashed")]})
        body = json.loads(r.content)
        if path.startswith("/upload"):
            if self.used >= self.limit:
                return httpx.Response(403, json={"error": {"errors": [{"reason": "storageQuotaExceeded"}]}})
            self.count += 1
            self.sessions[str(self.count)] = {"id": file_id, "body": body, "data": b""}
            return httpx.Response(200, headers={"location": f"https://www.googleapis.com/session/{self.count}"})
        if not file_id:
            self.count += 1
            file_id = f"id{self.count}"
            self.files[file_id] = {"id": file_id, "appProperties": {}}
        self.files[file_id].update(body)
        if body.get("trashed"):
            for f in self.files.values():
                if file_id in f.get("parents", []):
                    f["trashed"] = True
        return httpx.Response(200, json={"id": file_id})

    def receive(self, r, key):
        s, total = self.sessions[key], int(r.headers["content-range"].split("/")[1])
        if self.trouble and r.content:
            s["data"] += r.content[:self.trouble.pop()]  # part of it arrives, then the line drops
            raise httpx.ReadError("gone", request=r)
        if r.content:
            assert int(re.search(r"(\d+)-", r.headers["content-range"])[1]) == len(s["data"])
            s["data"] += r.content
        if len(s["data"]) < total:
            return httpx.Response(308, headers={"range": f"bytes=0-{len(s['data']) - 1}"} if s["data"] else {})
        self.count += 1
        file_id = s["id"] or f"id{self.count}"
        self.files[file_id] = {**self.files.get(file_id, {}), **s["body"], "id": file_id, "data": s["data"],
                               "size": str(total), "md5Checksum": hashlib.md5(s["data"]).hexdigest()}
        return httpx.Response(200, json=self.shown(self.files[file_id]))

    def named(self, name):
        return [f for f in self.files.values() if f.get("name") == name and not f.get("trashed")]


@pytest.fixture
def google(monkeypatch):
    g = Google()
    monkeypatch.setattr(drive, "client", httpx.Client(transport=httpx.MockTransport(g)))
    monkeypatch.setattr(drive, "sleep", lambda s: None)
    drive.forget_pass()
    storage.tests.hits.clear()
    return g


@pytest.fixture
def disk(monkeypatch):
    """How much is free. Removing files makes room, like on a real disk."""
    d = {"free": 60 << 30, "gain": 0}

    def usage(_):
        gone = sum(1 for _ in db.rows("SELECT 1 FROM backups WHERE away=1")) * d["gain"]
        return Disk(100 << 30, 0, d["free"] + gone)
    monkeypatch.setattr(storage.shutil, "disk_usage", usage)
    return d


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "send", lambda user, kind, title, body, rec=None: out.append((kind, title, body)))
    return out


@pytest.fixture
def connected(admin, google, disk):
    google.key = drive.settings()["key"]
    r = admin.put("/api/admin/storage", json={"enabled": True, "url": URL})
    assert r.status_code == 200, r.text
    return google


def test_a_guide_is_copied_once_and_again_when_it_changes(connected, member, ready):
    storage.round_trip()
    names = sorted(f["name"] for f in connected.files.values())
    assert names[:4] == ["Make a note", "Showhow backup", "captioned.mp4", "guide.zip"] and "video.mp4" in names
    assert connected.named("video.mp4")[0]["data"] == (pipeline.folder(ready) / "video.mp4").read_bytes()
    before = connected.count
    storage.round_trip()
    assert connected.count == before  # nothing new to send
    guide = member.get(f"/api/recordings/{ready}").json()
    doc = {**guide["doc"], "title": "Write a note"}
    assert member.put(f"/api/recordings/{ready}/doc", json={"rev": guide["rev"], "doc": doc}).status_code == 200
    storage.round_trip()
    assert connected.named("Write a note") and len(connected.named("guide.zip")) == 1 and len(connected.named("video.mp4")) == 1
    s = storage.get_storage({})
    assert s["copied"] == s["guides"] == 1 and s["trouble"] == "" and s["last"]


def test_an_interrupted_upload_carries_on(connected, tmp_path, monkeypatch):
    monkeypatch.setattr(drive, "CHUNK", 1000)
    data = bytes(range(256)) * 20
    (tmp_path / "x.bin").write_bytes(data)
    connected.trouble = [300, 0, 1000]
    sent = drive.upload(tmp_path / "x.bin", "x.bin", "root", {})
    assert connected.files[sent["id"]]["data"] == data
    connected.token = "pass-2"  # the old pass ran out
    assert drive.get(sent["id"])["size"] == str(len(data))


def test_space_is_freed_only_from_checked_copies_and_videos_still_play(connected, disk, member, ready, told):
    disk.update(free=10 << 30, gain=6 << 30)
    base = pipeline.folder(ready)
    video = (base / "video.mp4").read_bytes()
    storage.round_trip()
    assert not (base / "video.mp4").exists() or not (base / "captioned.mp4").exists()
    disk["gain"] = 0
    storage.round_trip()
    assert not (base / "video.mp4").exists() and not (base / "captioned.mp4").exists() and list((base / "shots").iterdir())
    r = member.get(f"/api/recordings/{ready}/files/video.mp4")
    assert r.status_code == 200 and r.content == video and r.headers["content-type"] == "video/mp4"
    r = member.get(f"/api/recordings/{ready}/files/video.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == video[10:20] and r.headers["content-range"].startswith("bytes 10-19/")
    r = member.get(f"/api/recordings/{ready}/files/captioned.mp4?download=true")
    assert "Make%20a%20note%20%28captioned%29.mp4" in r.headers["content-disposition"]
    # A new screenshot needs the video, so it comes back.
    step = member.get(f"/api/recordings/{ready}").json()["doc"]["steps"][0]["id"]
    assert member.post(f"/api/recordings/{ready}/shots", json={"step_id": step, "t": 2}).status_code == 200
    assert (base / "video.mp4").read_bytes() == video and not storage.away(ready, "video.mp4")


def test_space_is_looked_after_during_a_long_upload(connected, disk, ready, told, monkeypatch):
    monkeypatch.setattr(drive, "CHUNK", 5000)
    seen = []
    watch = storage._watch_space

    def during():
        disk["free"] = 2 << 30  # the disk fills up while the copy is on its way
        watch()
        seen.append(bool(storage._now["doing"].startswith("Copying")))
    monkeypatch.setattr(storage, "_watch_space", during)
    storage.round_trip()
    assert seen[0] and told[0][1] == "Showhow is out of space"


def test_a_video_whose_copy_is_gone_or_different_stays(connected, disk, ready, told):
    storage.round_trip()
    disk["free"] = 10 << 30
    connected.named("video.mp4")[0]["md5Checksum"] = "0" * 32
    connected.named("captioned.mp4")[0]["trashed"] = True
    storage._offload(lambda: False)
    base = pipeline.folder(ready)
    assert (base / "video.mp4").exists() and (base / "captioned.mp4").exists()
    storage.round_trip()  # copied again, and only then moved
    assert not (base / "video.mp4").exists() and storage.away(ready, "video.mp4")


def test_without_google_drive_nothing_is_lost_and_admins_are_told_once(admin, disk, ready, told):
    base = pipeline.folder(ready)
    (base / "guide-1.pdf").write_bytes(b"x")
    os.utime(base / "guide-1.pdf", (time.time() - 1000,) * 2)
    disk["free"] = 10 << 30
    storage.round_trip()
    storage.round_trip()
    assert not (base / "guide-1.pdf").exists() and (base / "video.mp4").exists() and (base / "captioned.mp4").exists()
    assert [t[1] for t in told] == ["Showhow is running low on space"] and "Connect Google Drive" in told[0][2]
    disk["free"] = 2 << 30
    storage.round_trip()
    assert told[-1][1] == "Showhow is out of space"
    assert admin.post("/api/recordings", json={}).status_code == 507
    disk["free"] = 60 << 30
    storage.round_trip()
    assert admin.post("/api/recordings", json={}).status_code == 200 and len(told) == 2


def test_a_small_disk_has_sensible_limits():
    for gb in (8, 24, 100, 4000):
        lim = storage.limits(gb << 30)
        assert lim["critical"] < lim["low"] < lim["goal"] < gb << 29


def test_the_database_copy_holds_no_secrets(connected, member, ready):
    db.set_setting("oidc", {"client_secret": "sso-secret-value"})
    db.set_setting("email", {"key": "mail-secret-value"})
    key = drive.settings()["key"]
    storage.round_trip()
    storage.round_trip()
    copies = [f for f in connected.files.values() if f.get("name", "").endswith(".db.gz")]
    assert len(copies) == 1
    raw = gzip.decompress(copies[0]["data"])
    for secret in ("sso-secret-value", "mail-secret-value", key):
        assert secret.encode() not in raw
    path = config.data_dir / "check.db"
    path.write_bytes(raw)
    c = sqlite3.connect(path)
    assert c.execute("SELECT COUNT(*) FROM recordings").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    c.close()


def test_deleting_a_guide_trashes_its_copy(connected, member, ready):
    storage.round_trip()
    assert member.delete(f"/api/recordings/{ready}").status_code == 200
    storage.round_trip()
    assert not connected.named("Make a note") and not connected.named("video.mp4")
    assert not db.rows("SELECT * FROM backups WHERE recording_id=?", ready)


def test_a_folder_removed_from_google_drive_is_made_again(connected, member, ready):
    storage.round_trip()
    home = connected.named("Make a note")[0]["id"]
    connected.files = {k: f for k, f in connected.files.items() if k != home and home not in f.get("parents", [])}
    db.set_setting("storage_compared", 0)
    storage.round_trip()
    assert connected.named("Make a note") and connected.named("video.mp4") and connected.named("guide.zip")


def test_guides_come_back_after_a_lost_disk(connected, admin, member, ready, told):
    storage.round_trip()
    old = member.get(f"/api/recordings/{ready}").json()
    video = (pipeline.folder(ready) / "video.mp4").read_bytes()
    storage.shutil.rmtree(pipeline.folder(ready))
    db.run("DELETE FROM recordings")
    db.run("DELETE FROM backups")
    assert storage.bring_back(1) == 1 and storage.bring_back(1) == 0
    new = member.get(f"/api/recordings/{ready}").json()
    assert new["doc"] == old["doc"] and new["title"] == old["title"] and new["poster"]
    assert member.get(f"/api/recordings/{ready}/files/{new['doc']['steps'][0]['shot']}").status_code == 200
    assert member.get(f"/api/recordings/{ready}/files/video.mp4").content == video
    count = connected.count
    db.set_setting("backup_ok", None)
    storage.back_up()
    assert connected.count <= count + 2  # at most a new database copy: the guide itself is already there


def test_problems_are_explained(admin, google, disk, member, told):
    put = lambda **k: admin.put("/api/admin/storage", json={"enabled": True, "url": URL, **k})  # noqa: E731
    r = put()
    assert r.status_code == 502 and "different key" in r.json()["detail"]
    assert put(url="https://example.com/x").status_code == 400
    assert member.get("/api/admin/storage").status_code == 403
    google.key = drive.settings()["key"]
    assert put().status_code == 200
    google.used = google.limit
    storage.round_trip()
    titles = [t[1] for t in told]
    assert "Google Drive is almost full" in titles and "Copies to Google Drive have stopped" in titles
    assert "full" in storage.get_storage({})["trouble"]


def test_the_address_stays_while_videos_live_in_google_drive(connected, admin, disk, ready, told):
    disk["free"] = 10 << 30
    storage.round_trip()
    assert admin.put("/api/admin/storage", json={"enabled": False, "url": ""}).status_code == 409
    assert admin.put("/api/admin/storage", json={"enabled": False, "url": URL}).status_code == 200
    storage.round_trip()
    assert admin.delete("/api/recordings/none").status_code == 404 and storage.away(ready, "video.mp4")


def test_admins_can_get_storage_alerts_by_email(admin, monkeypatch):
    sent = []
    db.run("UPDATE users SET email_notify=1")
    monkeypatch.setattr(mail, "available", lambda: True)
    monkeypatch.setattr(mail, "deliver", lambda to, subject, html, text: sent.append((subject, html, text)))
    assert mail.notify(1, "storage", "Showhow is running low on space", "3.0 GB of 24.0 GB is free.", None)
    assert sent[0][0] == "Showhow is running low on space" and "/settings#storage" in sent[0][2] and "3.0 GB" in sent[0][1]
