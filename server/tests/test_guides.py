import io
import json
import zipfile

import pytest
from PIL import Image

from showhow import ai, db, media, pipeline
from showhow.config import config


def get(c, rec):
    return c.get(f"/api/recordings/{rec}").json()


def test_pipeline_makes_a_complete_guide(member, ready):
    r = get(member, ready)
    assert r["status"] == "ready" and r["title"] == "Make a note"
    # The recorder said 10.5s although the file has 9s: the still ending is kept.
    assert r["duration"] == pytest.approx(10.5, abs=0.15)
    steps = r["doc"]["steps"]
    assert len(steps) == 2  # the note the writer skipped is still there
    assert steps[0]["marker"] == [0.2, 0.3] and steps[0]["start"] == 3.0
    assert not (pipeline.folder(ready) / "raw.bin").exists()
    for name in ("video.mp4", "captioned.mp4", "poster.jpg", steps[0]["shot"]):
        assert member.get(f"/api/recordings/{ready}/files/{name}").status_code == 200
    info = media.probe(pipeline.folder(ready) / "captioned.mp4", "mov")
    assert info["width"] == 640 and info["height"] > 360  # captions sit below the picture
    vtt = member.get(f"/api/recordings/{ready}/files/captions.vtt").text
    assert vtt.startswith("WEBVTT") and "&lt;New&gt;" in vtt
    assert member.get("/api/notifications").json()[0]["title"] == "Your guide is ready"


def test_video_supports_seeking(member, ready):
    r = member.get(f"/api/recordings/{ready}/files/video.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100


def test_exports(member, ready):
    pdf = member.get(f"/api/recordings/{ready}/export/pdf")
    assert pdf.content[:5] == b"%PDF-" and ".pdf" in pdf.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(member.get(f"/api/recordings/{ready}/export/markdown").content))
    assert set(z.namelist()) == {"guide.md", "images/step-01.jpg", "images/step-02.jpg"}


def test_moments_without_input_tracking(clip, tmp_path):
    out = tmp_path / "v.mp4"
    info = media.normalise(clip, out, None, None, lambda p: None)
    found = media.find_moments(out, info["duration"], [], 40)
    assert [round(m.t) for m in found] == [3, 6]
    x, y, w, h = found[0].box
    assert x == pytest.approx(60 / 640, abs=0.02) and w == pytest.approx(120 / 640, abs=0.03)
    click = {"type": "click", "t": 5.8, "x": 0, "y": 0}
    assert [round(m.t) for m in media.find_moments(out, info["duration"], [click], 40)] == [3, 6]


def test_every_kind_of_input_is_described():
    for kind in ("click", "typing", "shortcut", "change"):
        m = media.Moment(1, 2, kind, x=0.5 if kind == "click" else None, y=0.5, keys="Ctrl+S")
        assert pipeline._hint(m) and pipeline._how(m)
    assert "Ctrl+S" in pipeline._how(media.Moment(1, 1, "shortcut", keys="Ctrl+S"))


def test_area_is_cropped_and_clicks_follow(member, clip, fake_ai):
    rec = member.post("/api/recordings", json={"source": "web"}).json()["id"]
    member.put(f"/api/recordings/{rec}/upload?offset=0", content=clip.read_bytes())
    body = {"crop": {"x": 0, "y": 0, "w": 0.5, "h": 0.5},
            "events": [{"type": "click", "t": 3, "x": 0.25, "y": 0.25}, {"type": "click", "t": 4, "x": 0.9, "y": 0.9}]}
    member.post(f"/api/recordings/{rec}/finish", json=body)
    row = db.one("SELECT * FROM recordings WHERE id=?", rec)
    assert [(e["x"], e["y"]) for e in json.loads(row["events"])] == [(0.5, 0.5)]
    pipeline.process(row)
    r = get(member, rec)
    assert (r["width"], r["height"]) == (320, 180)


def test_uploads_only_append_at_the_right_place(member):
    rec = member.post("/api/recordings", json={}).json()["id"]
    url = f"/api/recordings/{rec}/upload"
    assert member.put(url + "?offset=0", content=b"a" * 50).json() == {"offset": 50}
    r = member.put(url + "?offset=0", content=b"b" * 50)
    assert r.status_code == 409 and r.json()["detail"]["offset"] == 50
    assert member.get(url).json()["offset"] == 50


def test_playlists_and_junk_are_refused(member):
    rec = member.post("/api/recordings", json={}).json()["id"]
    member.put(f"/api/recordings/{rec}/upload?offset=0", content=b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n" * 60)
    assert member.post(f"/api/recordings/{rec}/finish", json={}).status_code == 415
    assert not pipeline.folder(rec).exists()


def test_guides_are_private_even_from_admins(admin, ready, new_client):
    for c, code in ((admin, 404), (new_client(), 401)):
        assert c.get(f"/api/recordings/{ready}").status_code == code
        assert c.get(f"/api/recordings/{ready}/files/video.mp4").status_code == code
        assert c.get(f"/api/recordings/{ready}/export/pdf").status_code == code
        assert c.delete(f"/api/recordings/{ready}").status_code == code


def test_share_links_can_be_turned_off(member, ready, new_client):
    token = member.post(f"/api/recordings/{ready}/share").json()["share_token"]
    guest, shot = new_client(), get(member, ready)["doc"]["steps"][0]["shot"]
    assert guest.get(f"/api/share/{token}").json()["author"] == "Mo"
    assert guest.get(f"/api/share/{token}/files/{shot}").status_code == 200
    # A screenshot removed from the guide is no longer reachable through the link.
    old = member.post(f"/api/recordings/{ready}/shots", json={"step_id": "0" * 8, "t": 1}).json()["shot"]
    assert guest.get(f"/api/share/{token}/files/{old}").status_code == 404
    member.delete(f"/api/recordings/{ready}/share")
    assert guest.get(f"/api/share/{token}").status_code == 404


def test_edits_are_versioned_and_captions_follow(member, ready):
    r = get(member, ready)
    doc = r["doc"]
    doc["steps"][0]["title"] = "Better title"
    saved = member.put(f"/api/recordings/{ready}/doc", json={"rev": r["rev"], "doc": doc}).json()
    assert saved["rev"] == r["rev"] + 1 and saved["video_rev"] == saved["rev"]  # captions unchanged, video still right
    assert member.put(f"/api/recordings/{ready}/doc", json={"rev": r["rev"], "doc": doc}).status_code == 409
    doc["steps"][0]["caption"] = "Something new"
    saved = member.put(f"/api/recordings/{ready}/doc", json={"rev": saved["rev"], "doc": doc}).json()
    assert saved["video_rev"] < saved["rev"] and saved["cues"][0]["text"] == "Something new"


@pytest.mark.parametrize("name", ["../showhow.db", "..%2f..%2fshowhow.db", "raw.bin", "captions.ass"])
def test_only_known_files_are_served(member, ready, name):
    assert member.get(f"/api/recordings/{ready}/files/{name}").status_code == 404


def test_push_only_goes_to_real_push_services(member):
    keys = {"p256dh": "a", "auth": "b"}
    for bad in ("http://fcm.googleapis.com/x", "https://10.0.0.1/x", "https://evilfcm.googleapis.com.example/x", "https://fcm.googleapis.com:22/"):
        assert member.post("/api/push/subscribe", json={"endpoint": bad, **keys}).status_code == 400
    good = {"endpoint": "https://fcm.googleapis.com/fcm/send/1", **keys}
    assert member.post("/api/push/subscribe", json=good).status_code == 200


def test_downloads_list_the_newest_installers(admin, new_client):
    d = config.data_dir / "downloads"
    d.mkdir()
    for n in ("Showhow-1.9.0-win-x64.exe", "Showhow-1.10.0-win-x64.exe", "Showhow-1.10.0-mac-arm64.dmg", "notes.txt"):
        (d / n).write_bytes(b"x")
    guest = new_client()
    names = {f["name"] for f in guest.get("/api/downloads").json()["files"]}
    assert names == {"Showhow-1.10.0-win-x64.exe", "Showhow-1.10.0-mac-arm64.dmg"}
    assert guest.get("/api/downloads/notes.txt").status_code == 404
    assert guest.get("/api/downloads/..%2fshowhow.db").status_code == 404


def test_separate_clicks_are_never_merged_into_one_step():
    def note(n, t, kind="click", changed=""):
        m = media.Moment(t, t + 0.5, kind, x=0.5, y=0.5, before=t - 0.3, after=t + 0.7)
        return {"n": n, "title": f"Step {n}", "instruction": f"Do {n}", "m": m,
                "control": "File", "app": "Writer", "what_changed": changed}

    def written(*ids):
        return {"from": list(ids), "title": "All of it", "instruction": "Everything", "result": "", "tip": "", "caption": ""}

    apart = pipeline._assemble([written(1, 2)], [note(1, 3), note(2, 6.5)])
    assert [s["title"] for s in apart] == ["Step 1", "Step 2"]
    typing = pipeline._assemble([written(1, 2)], [note(1, 3), note(2, 6.5, "typing")])
    assert [s["title"] for s in typing] == ["All of it"]
    chosen = pipeline._assemble([written(1, 2)], [note(1, 3), note(2, 4.6)])
    assert len(chosen) == 1
    menu = pipeline._assemble([written(1, 2)], [note(1, 3, changed="Opened the File menu."), note(2, 7)])
    assert len(menu) == 1 and menu[0]["shot_t"] == 6.7  # the open menu, not the closed one
    left = pipeline._assemble([written(1), written(2), written(3)],
                              [note(1, 3, changed="Opened the File menu."), note(2, 7), note(3, 12)])
    assert len(left) == 2 and left[0]["start"] == 3 and left[0]["instruction"] == "Everything Everything"
    after_key = note(2, 7, "change")
    after_key["m"].extra["keyboard"] = True
    assert len(pipeline._assemble([written(1), written(2)], [note(1, 3, changed="Opened the File menu."), after_key])) == 2


def test_titles_are_sentence_case_but_keep_names_from_the_screen():
    notes = [{"control": "Slide menu", "app": "LibreOffice Impress"}]
    assert pipeline._title("Open The Slide Menu.", notes) == "Open the Slide menu"
    assert pipeline._title("Open Slide Sorter Quickly", notes) == "Open Slide sorter quickly"
    assert pipeline._title("Save As PDF Now", notes) == "Save as PDF now"


def test_the_exact_change_is_outlined_for_the_model(tmp_path):
    before = Image.new("RGB", (1280, 720), "white")
    after = before.copy()
    assert pipeline._changed(before, after) == []
    after.paste("black", (640, 360, 660, 380))
    after.paste("black", (100, 100, 108, 108))
    x, y, w, h = pipeline._changed(before, after)[0]
    assert len(pipeline._changed(before, after)) == 2
    assert 0.49 < x <= 0.5 and 0.49 < y <= 0.5 and w < 0.03 and h < 0.05
    before.save(tmp_path / "b.png")
    after.save(tmp_path / "a.png")
    sheet = pipeline._sheet(tmp_path / "b.png", tmp_path / "a.png", media.Moment(1, 1, "click", x=0.6, y=0.5), tmp_path / "s.jpg")
    assert sum(b > 200 and r < 60 for r, _, b in Image.open(sheet).get_flattened_data()) > 50



def test_only_small_unnarrated_changes_can_be_dropped():
    small, page = (media.Moment(1, 2, "change", weight=w) for w in (0.002, 0.027))
    assert pipeline._ignorable(small, False, "")
    assert not pipeline._ignorable(small, True, "")
    assert not pipeline._ignorable(small, False, "Now I open the menu")
    assert not pipeline._ignorable(page, False, "")
    assert not pipeline._ignorable(media.Moment(1, 1, "click", weight=0.0), False, "")


def test_many_frames_can_be_picked_from_a_long_recording(clip, tmp_path):
    out = tmp_path / "v.mp4"
    media.normalise(clip, out, None, None, lambda p: None)
    assert [i for i, _ in media.pointer.frames(out, 100, list(range(0, 800, 2)), (64, 36))] == list(range(0, 800, 2))


def test_narration_waits_for_the_gpu_and_a_failure_is_shown(monkeypatch, tmp_path, member, ready):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    calls, busy = [], [500, 500]
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    monkeypatch.setattr(ai, "unload", lambda *m: calls.append(m))

    def post(url, **_):
        code = busy.pop() if busy else 200
        said = {"segments": [{"start": 0, "end": 1, "text": "Hello"}]}
        return ai.httpx.Response(code, json=said, request=ai.httpx.Request("POST", url))
    monkeypatch.setattr(ai.httpx, "post", post)
    assert ai.transcribe(wav)[0]["text"] == "Hello" and len(calls) == 3

    def broken(_):
        raise RuntimeError("no")
    monkeypatch.setattr(ai, "transcribe", broken)
    monkeypatch.setattr(media, "extract_audio", lambda *a: True)
    monkeypatch.setattr(config, "whisper_url", "http://whisper")
    probe = media.probe
    monkeypatch.setattr(media, "probe", lambda *a: {**probe(*a), "audio": True})
    pipeline.process(db.one("SELECT * FROM recordings WHERE id=?", ready))
    rec = member.get(f"/api/recordings/{ready}").json()
    assert rec["status"] == "ready" and "transcribed" in rec["error"]


def test_a_slow_export_is_polled_for(member, ready, monkeypatch):
    from concurrent.futures import Future

    from showhow import render
    slow = Future()
    slow.result = lambda timeout=None: (_ for _ in ()).throw(TimeoutError())
    url = f"/api/recordings/{ready}/export/pdf?check=true"
    with monkeypatch.context() as patch:
        patch.setattr(render, "prepare", lambda *a: slow)
        assert member.get(url).json() == {"ready": False}
    assert member.get(url).json() == {"ready": True}
    assert member.get(f"/api/recordings/{ready}/export/nonsense").status_code == 404


def test_moments_about_one_thing_become_one_note():
    def note(t, control, text="", useful=True, title="Do it", said="talk"):
        return {"n": 0, "app": "App", "control": control, "new_text": text, "useful": useful, "title": title, "said": said,
                "what_changed": "", "instruction": title, "m": media.Moment(t, t + 0.5, "change")}

    def fold(*notes):
        return [(n["control"], n["new_text"], len(n["parts"])) for n in pipeline._fold(list(notes))]

    # Lingering on a button, then clicking a field and typing in it bit by bit.
    assert fold(note(1, "Background"), note(3, "Background button", useful=False), note(6, "Song title"),
                note(8, "Song title field", "Amazing"), note(10, "Song title", "Amazing Grace"),
                note(12, "", useful=False)) == [("Background", "", 2), ("Song title", "Amazing Grace", 3)]
    # Real repeats stay: the same button twice, other cells, other values, other menus, or much later.
    for a, b in ((note(1, "Next"), note(3, "Next")), (note(1, "cell B3", "12"), note(3, "cell B4", "15")),
                 (note(1, "Find", "Fuel"), note(3, "Find", "Rent")), (note(1, "Format"), note(3, "Number Format", useful=False)),
                 (note(1, "Save"), note(60, "Save", useful=False))):
        assert len(fold(a, b)) == 2


def test_steps_with_one_title_are_one_step_when_nothing_new_happened():
    def note(n, t, useful, **extra):
        return {"n": n, "app": "App", "control": f"c{n}", "useful": useful, "title": "Pick a color", "instruction": "Pick one.",
                "said": "", "what_changed": "",
                "m": media.Moment(t, t + 0.5, "change", 0.9, 0.9, [0.1, 0.1, 0.2, 0.05], extra=extra)}

    assert len(pipeline._assemble([], [note(1, 1, True), note(2, 9, False)])) == 1
    assert len(pipeline._assemble([], [note(1, 1, True), note(2, 9, True)])) == 2
    step, = pipeline._assemble([], [note(1, 1, True, keyboard=True)])
    assert step["marker"] is None and step["box"]  # the mouse rested elsewhere while typing
