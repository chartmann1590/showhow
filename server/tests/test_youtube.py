import json

import pytest

from showhow import db, media, pipeline, youtube
from showhow.config import config

ID = "dQw4w9WgXcQ"


@pytest.mark.parametrize("text", [
    f"https://www.youtube.com/watch?v={ID}", f"youtube.com/watch?list=PL1&v={ID}&t=30s", f"https://youtu.be/{ID}?si=abc",
    f"https://m.youtube.com/shorts/{ID}", f" https://www.youtube.com/embed/{ID} ", f"https://youtube.com/live/{ID}"])
def test_reads_every_kind_of_link(text):
    assert youtube.video_id(text) == ID


@pytest.mark.parametrize("text", [
    "", "hello", f"https://example.com/watch?v={ID}", f"https://youtube.com.example.com/watch?v={ID}",
    f"https://youtube.com@10.0.0.1/watch?v={ID}", f"file:///watch?v={ID}", "https://www.youtube.com/watch?v=--exec=ls -la",
    "https://www.youtube.com/@channel", "https://www.youtube.com/playlist?list=PL1", "http://[bad"])
def test_refuses_everything_else(text):
    assert youtube.video_id(text) is None


def test_link_becomes_a_recording(admin, monkeypatch):
    r = admin.post("/api/recordings/link", json={"url": f"https://youtu.be/{ID}"})
    assert r.status_code == 200 and r.json()["source"] == "youtube" and r.json()["status"] == "queued"
    assert r.json()["origin"]["url"] == f"https://www.youtube.com/watch?v={ID}"
    assert admin.post("/api/recordings/link", json={"url": "https://example.com/a"}).status_code == 422

    def fetch(vid, folder, on_progress):
        assert vid == ID
        (folder / "raw.bin").write_bytes(b"not a video")
        return {"title": "How to add songs", "channel": "Some church"}

    monkeypatch.setattr(youtube, "fetch", fetch)
    rec = r.json()["id"]
    with pytest.raises(media.MediaError):
        pipeline.process(db.one("SELECT * FROM recordings WHERE id=?", rec))
    row = db.one("SELECT * FROM recordings WHERE id=?", rec)
    assert row["title"] == "How to add songs" and json.loads(row["origin"])["channel"] == "Some church"


def test_link_needs_an_account_and_can_be_turned_off(new_client, admin, monkeypatch):
    body = {"url": f"https://youtu.be/{ID}"}
    assert new_client().post("/api/recordings/link", json=body).status_code == 401
    monkeypatch.setattr(config, "youtube", False)
    assert admin.post("/api/recordings/link", json=body).status_code == 403


@pytest.mark.parametrize("script,expected", [
    ("import sys; print('ERROR: [youtube] x: Private video. Sign in'); sys.exit(1)", "private"),
    ("import sys; print('ERROR: something new'); sys.exit(1)", "couldn't fetch"),
    ("import time; time.sleep(30)", "couldn't fetch")])
def test_failures_are_explained(tmp_path, monkeypatch, script, expected):
    popen = youtube.subprocess.Popen
    monkeypatch.setattr(youtube.subprocess, "Popen", lambda cmd, **k: popen([cmd[0], "-c", script], **k))
    with pytest.raises(media.MediaError, match=expected):
        youtube.fetch(ID, tmp_path, quiet=1.5)
    assert not list(tmp_path.iterdir())
