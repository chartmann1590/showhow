"""Long recordings: nothing may time out, get lost or be cut off."""
import wave

import httpx
import numpy as np
import pytest

from showhow import ai, db, media, pipeline, pointer
from showhow.config import config


def moment(t, end=None, kind="change", **k):
    return media.Moment(t, end or t + 0.5, kind, **k)


def test_work_continues_where_it_stopped(member, ready, monkeypatch):
    asked, look = [], ai.look

    def flaky(sheet, hint, previous, said):
        asked.append(hint)
        if len(asked) == 2:
            raise ai.AIError("The AI server went away")
        return look(sheet, hint, previous, said)
    monkeypatch.setattr(ai, "look", flaky)
    job = db.one("SELECT * FROM recordings WHERE id=?", ready)
    with pytest.raises(ai.AIError):
        pipeline.process(job)
    saved = pipeline.folder(ready) / "progress.jsonl"
    with open(saved, "a") as f:
        f.write('\n["look 9')  # the server lost power halfway through a line
    pipeline.process(job)
    assert len(asked) == 3  # the first moment wasn't looked at again
    assert not saved.exists()
    pipeline.process(job)
    assert len(asked) == 5  # writing it again really starts over


def test_one_unreadable_moment_does_not_cost_the_guide(member, ready, monkeypatch):
    look, n = ai.look, []

    def odd(*a):
        n.append(1)
        if len(n) == 1:
            raise ai.BadAnswer("no")
        return look(*a)
    monkeypatch.setattr(ai, "look", odd)
    pipeline.process(db.one("SELECT * FROM recordings WHERE id=?", ready))
    assert len(member.get(f"/api/recordings/{ready}").json()["doc"]["steps"]) == 1


def test_the_ai_server_may_be_away_for_a_while(monkeypatch):
    clock, down = [0.0], [30]
    monkeypatch.setattr(ai.time, "time", lambda: clock[0])
    monkeypatch.setattr(ai.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    def post(*_, **__):
        if down[0]:
            down[0] -= 1
            raise ai.httpx.ConnectError("refused")
        return ai.httpx.Response(200, json={"message": {"content": "{}"}})
    monkeypatch.setattr(ai.httpx, "post", post)
    assert ai._chat("m", [], {}, 1, 1) == {} and clock[0] > 1200
    down[0] = 10**6
    with pytest.raises(ai.AIError):
        ai._chat("m", [], {}, 1, 1)
    monkeypatch.setattr(ai.httpx, "post", lambda *_, **__: ai.httpx.Response(200, json={"message": {"content": "{"}}))
    with pytest.raises(ai.BadAnswer):
        ai._chat("m", [], {}, 1, 1)


def test_long_narration_is_cut_at_quiet_spots(tmp_path):
    rate, wav = 16000, tmp_path / "a.wav"
    loud = (np.sin(np.arange(rate * 60 * 20) / 9) * 9000).astype("<i2")
    loud[int(rate * 60 * 7.6):int(rate * 60 * 7.6) + rate] = 0
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(loud.tobytes())
    parts = media.split_speech(wav)
    assert parts[0][0] == 0 and parts[-1][1] == pytest.approx(1200, abs=0.1)
    assert all(a[1] == b[0] for a, b in zip(parts, parts[1:], strict=False)) and all(b - a <= 721 for a, b in parts)
    assert 456 <= parts[0][1] <= 457
    piece = media.cut_audio(wav, *parts[1], tmp_path / "p.wav")
    assert piece.stat().st_size == pytest.approx((parts[1][1] - parts[1][0]) * rate * 2, rel=0.01)


def test_many_moments_are_joined_not_dropped():
    acts = [moment(i * 4.0, x=0.1 + (i % 7) / 10, y=0.5, weight=0.02) for i in range(700)]
    out = media._condense(acts, 300)
    assert len(out) == 300 and out[0].t == 0 and out[-1].end == acts[-1].end
    typed = [moment(i * 2.0, x=0.5, y=0.5, weight=0.002, extra={"keyboard": i > 0}) for i in range(6)]
    one = media._condense(typed, 300)
    assert len(one) == 1 and one[0].t == 0 and one[0].end == typed[-1].end  # clicking a field and all the typing in it


def test_long_guides_get_sections(monkeypatch):
    monkeypatch.setattr(ai, "sections", lambda steps, goal, last: [
        {"first_step": steps[0][0] + 1, "title": f"Part from {steps[0][0]}."}, {"first_step": 9999, "title": "Nowhere"}])
    steps = [{"title": f"Do {i}"} for i in range(100)]
    pipeline._add_sections(steps, "Goal")
    assert [i for i, s in enumerate(steps) if s["section"]] == [0, 46, 91] and steps[0]["section"] == "Part from 1"
    few = [{"title": "a"}] * 5
    pipeline._add_sections(few, "Goal")
    assert not any(s["section"] for s in few)


def test_very_long_guides_can_be_edited_and_exported(member, ready):
    rec = member.get(f"/api/recordings/{ready}").json()
    first = rec["doc"]["steps"][0]
    rec["doc"]["steps"] = [{**first, "id": f"{i:08x}", "section": f"Part {i // 100}" if i % 100 == 0 else ""} for i in range(600)]
    saved = member.put(f"/api/recordings/{ready}/doc", json={"rev": rec["rev"], "doc": rec["doc"]})
    assert saved.status_code == 200 and len(saved.json()["doc"]["steps"]) == 600
    z = member.get(f"/api/recordings/{ready}/export/markdown")
    assert z.status_code == 200


def test_hours_of_clicks_are_accepted(member, clip):
    rec = member.post("/api/recordings", json={"source": "desktop"}).json()["id"]
    member.put(f"/api/recordings/{rec}/upload?offset=0", content=clip.read_bytes())
    events = [{"type": "click", "t": i / 10, "x": 0.5, "y": 0.5} for i in range(60000)]
    assert member.post(f"/api/recordings/{rec}/finish", json={"events": events, "duration": 7200}).status_code == 200
    assert config.max_upload_mb >= 20000


def test_typing_is_found_where_letters_keep_appearing():
    busy = np.zeros((30, 30), int)
    busy[10, 5:9] = 5  # letters, one after another
    busy[2:28, 20:29] = 1  # a side panel that changed once
    busy[29, 3] = 9  # the status bar
    assert media._typed(busy) == pytest.approx([4 / 30, 10 / 30, 6 / 30, 1 / 30])
    assert media._typed(np.ones((30, 30), int)) is None


def test_text_in_different_boxes_stays_apart():
    def typed(t, y):
        return moment(t, x=0.5, y=0.5, weight=0.01, extra={"keyboard": True, "typed": [0.3, y, 0.2, 0.05]})
    assert len(media._condense([typed(1, 0.2), typed(3, 0.25), typed(5, 0.6)], 99)) == 2


def test_a_key_that_did_almost_nothing_is_left_out():
    m = moment(1, weight=0.006, extra={"keyboard": True})
    assert pipeline._ignorable(m, True, "") and not pipeline._ignorable(m, True, "I press Tab")
    m.extra["typed"] = [0.1, 0.1, 0.1, 0.1]
    assert not pipeline._ignorable(m, True, "") and "typed" in pipeline._hint(m)


def test_the_model_is_released_before_its_memory_piles_up(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append(json["keep_alive"])
        return httpx.Response(200, json={"message": {"content": "{}"}}, request=httpx.Request("POST", url))
    monkeypatch.setattr(ai.httpx, "post", post)
    for _ in range(20):
        ai._chat("m", [], {}, 1024, 10)
    freed = [i for i, k in enumerate(sent) if k == 0]
    # Never more than five pictures, about 1 GB. The count goes on from earlier questions.
    assert len(sent) == 20 and freed[0] < 5 and [b - a for a, b in zip(freed, freed[1:], strict=False)] == [5] * 3


def test_searching_areas_of_many_sizes_keeps_memory_flat():
    rng = np.random.default_rng(1)
    sprite = pointer.Sprite(rng.integers(0, 255, (12, 9)).astype(np.float32), np.ones((12, 9), bool))
    for n in range(120, 400, 20):
        frame = np.full((n, n), 128, np.uint8)
        frame[40:52, 60:69] = sprite.pixels
        x, y = pointer.locate(frame, [sprite])
        assert (round(x * n - sprite.tip[0]), round(y * n - sprite.tip[1])) == (60, 40)
    assert len(sprite.spectra) <= 3


def test_clicking_a_field_and_filling_it_in_is_one_moment():
    click = moment(1, x=0.5, y=0.5, weight=0.005)
    typing = moment(2, x=0.5, y=0.5, weight=0.004, box=[0.45, 0.48, 0.1, 0.04], extra={"keyboard": True, "during": 2.2})
    far = moment(2, x=0.5, y=0.5, weight=0.004, box=[0.0, 0.0, 0.1, 0.04], extra={"keyboard": True})
    one = media._condense([click, typing], 99)
    assert len(one) == 1 and one[0].extra["fill"] and one[0].extra["during"] == 2.2
    assert pipeline._how(one[0]) == "clicked, then typed"
    assert len(media._condense([click, far], 99)) == 2
    assert not pipeline._ignorable(one[0], False, "", "1450")


def test_the_last_key_is_told_from_a_letter():
    letters = [(i, 20) for i in range(10, 30, 2)]
    assert media._last_key(letters) is None
    assert media._last_key([(5, 9000), *letters, (32, 200)]) == pytest.approx(32 / 8 - 0.15)
    assert media._last_key([(0, 205), (6, 378)]) == pytest.approx(6 / 8 - 0.15)  # typed in a flash, then Enter
    assert media._last_key([]) is None


def test_joined_typing_is_read_at_its_end():
    first = moment(1, weight=0.004, extra={"keyboard": True, "during": 1.2})
    more = moment(2, weight=0.004, extra={"keyboard": True, "during": None})
    out = media._condense([first, more], 99)
    assert len(out) == 1 and out[0].extra["during"] is None


def test_different_fields_and_views_are_different_steps():
    a, b = moment(1, extra={"typed": [0.3, 0.3, 0.2, 0.1]}), moment(2, extra={"typed": [0.3, 0.55, 0.2, 0.05], "keyboard": True})
    assert not pipeline._same_action(a, b)
    assert not pipeline._same_action(moment(1, weight=0.4, x=0.1, y=0.1), moment(2, x=0.1, y=0.1))
    assert pipeline._same_action(moment(1, x=0.1, y=0.1), moment(2, x=0.1, y=0.1))


def test_typed_text_is_found_by_reading_before_and_after(monkeypatch):
    monkeypatch.setattr(ai, "read", lambda p: p)
    assert ai.new_text("Rent 1450 Total", "Rent 1450 Total: Region North") == "Region North"
    assert ai.new_text("Save Open", "Save Open") == ""
    assert ai.new_text("Save", "") == ""
    assert ai.new_text(None, "Save") == ""  # not readable before, so nothing is known to be new


def test_a_model_going_in_circles_is_not_waited_for(monkeypatch):
    asked = []

    def post(url, json, timeout):
        asked.append(1)
        return httpx.Response(500, json={"error": "prediction aborted, token repeat limit reached"},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(ai.httpx, "post", post)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    with pytest.raises(ai.BadAnswer):
        ai._chat("m", [], {}, 1024, 10)
    assert len(asked) == 4


def test_a_highlight_just_before_a_click_is_not_a_step():
    glow = moment(1, 1.2, x=0.2, y=0.04, weight=0.09, extra={"keyboard": True})
    click = moment(1.5, x=0.2, y=0.07, weight=0.09)
    assert media._condense([glow, click], 99) == [click]
    assert len(media._condense([glow, moment(3, x=0.2, y=0.07, weight=0.09)], 99)) == 2
