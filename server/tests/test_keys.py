"""Only text that grows letter by letter counts as typed."""
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from showhow import keys, media, ocr, pipeline

FONT = ImageFont.truetype(str(media.FONTS / "Onest-SemiBold.ttf"), 20)


def screen(*lines, pointer=None, bar=0):
    im = Image.new("L", (1440, 900), 245)
    d = ImageDraw.Draw(im)
    for x, y, text in lines:
        d.text((x, y), text, 20, FONT)
    if pointer:
        x, y = pointer
        d.polygon([(x, y), (x, y + 18), (x + 12, y + 12)], 0)
    if bar:
        d.rectangle((300, 600, 300 + bar, 616), 60)
    return np.asarray(im)


NAME = "Quarterly sales report"


def test_letters_that_appear_one_by_one_are_typing():
    shots = [screen((300, 200, NAME[:n])) for n in range(len(NAME) + 1)]
    ((x0, y0, x1, y1), n), = keys.typed_areas(shots)
    assert n >= len(shots) - 2
    assert x0 < 320 and x1 > 480 and y0 < 215 < y1


@pytest.mark.skipif(not ocr.available, reason="needs Tesseract")
def test_the_typed_line_is_read_in_place():
    im = Image.fromarray(screen((300, 200, NAME))).convert("RGB")
    ImageDraw.Draw(im).rectangle((294, 196, 300 + 260, 230), outline=(40, 90, 200))
    assert NAME in ocr.line(im, (290, 194, 566, 234))[0]
    assert ocr.line(im, (800, 500, 1000, 530)) == ("", 0.0)
    looks = [("Send the agendal", 80.0), ("Send the agenda", 95.0), ("Send the", 99.0), ("", 0.0)]
    assert ocr.clearest(looks) == "Send the agenda"


def test_two_letters_between_pictures_and_pauses_are_still_typing():
    shots = [screen((300, 200, NAME[:n // 3 * 3])) for n in range(len(NAME) + 1)]
    assert keys.typed_areas(shots)


def test_typing_in_front_of_other_text_finds_only_the_new_letters():
    def line(n, caret=True):
        im = Image.fromarray(screen((300, 200, NAME[:n])))
        x = 300 + round(FONT.getlength(NAME[:n]))
        d = ImageDraw.Draw(im)
        d.text((x + 2, 200), "Old words here", 20, FONT)
        if caret:
            d.line((x, 200, x, 226), 20)
        return np.asarray(im)
    end = 300 + FONT.getlength(NAME)
    for step in (1, 3):
        ((x0, _, x1, _), _), = keys.typed_areas([line(n) for n in range(0, len(NAME) + 1, step)])
        assert x0 < 310 and end - 24 < x1 < end + 4


def test_a_short_label_behind_a_field_moves_along_with_the_typing():
    def field(n):
        im = Image.fromarray(screen((300, 200, NAME[:n])))
        x = 300 + round(FONT.getlength(NAME[:n]))
        d = ImageDraw.Draw(im)
        d.line((x, 202, x, 224), 20)
        d.rectangle((294, 198, x + 6, 228), outline=90)
        d.text((x + 20, 200), "10s", 20, FONT)
        return np.asarray(im)
    ((x0, _, x1, _), _), = keys.typed_areas([field(n) for n in range(len(NAME) + 1)])
    assert x0 < 310 and abs(x1 - 300 - FONT.getlength(NAME)) < 24


@pytest.mark.skipif(not ocr.available, reason="needs Tesseract")
def test_a_word_that_goes_on_behind_the_caret_is_not_read():
    im = Image.fromarray(screen((300, 200, f"Send the {NAME}"))).convert("RGB")
    x = round(300 + FONT.getlength("Send the Quart"))
    assert ocr.around(im, (296, 196, x, 230))[0] == "Send the"


def test_only_more_than_a_caret_is_a_difference():
    box = (290, 196, 520, 230)
    def shot(text, x):
        im = Image.fromarray(screen((300, 200, text)))
        ImageDraw.Draw(im).line((x, 200, x + 1, 226), 20)
        return np.asarray(im)
    assert not keys.differs(shot(NAME, 512), screen((300, 200, NAME)), box)
    assert keys.differs(shot(NAME[:-2], 495), screen((300, 200, NAME)), box)


def test_the_line_is_looked_at_again_when_the_pointer_has_left_it():
    box, clear = (296, 196, 520, 230), screen((300, 200, NAME))
    covered = screen((300, 200, NAME), pointer=(420, 205))
    assert keys.uncovered(covered, clear, box)
    assert not keys.uncovered(covered, covered, box)
    assert not keys.uncovered(covered, screen((300, 200, "Something else entirely")), box)


def test_a_label_that_slides_to_the_right_is_not_typing():
    assert keys.typed_areas([screen((300 + 14 * n, 200, NAME)) for n in range(16)]) == []


def test_text_that_is_shown_at_once_is_not_typing():
    empty = screen()
    assert keys.typed_areas([empty, empty, screen((300, 200, NAME)), screen((300, 200, NAME))]) == []
    folders = [(300, 200 + 30 * i, f"{i} {NAME}") for i in range(3)]
    assert keys.typed_areas([empty, *(screen(*folders[:n]) for n in range(1, 4)), screen(*folders)]) == []


def test_a_pointer_moving_along_a_line_is_not_typing():
    assert keys.typed_areas([screen((300, 200, NAME), pointer=(280 + 14 * n, 205)) for n in range(16)]) == []
    assert keys.typed_areas([screen(pointer=(280 + 14 * n, 205)) for n in range(16)]) == []


def test_a_label_that_lights_up_under_the_pointer_is_not_typing():
    def row(n):
        im = Image.fromarray(screen((300, 200, NAME), pointer=(280 + 14 * n, 212)))
        lit = np.asarray(im).copy()
        lit[196:232, 290:300 + 16 * n] = np.maximum(lit[196:232, 290:300 + 16 * n].astype(int) - 50, 0)
        return lit
    assert keys.typed_areas([screen((300, 200, NAME)), *(row(n) for n in range(1, 16))]) == []


def test_text_that_fades_in_is_not_typing():
    empty, full = screen().astype(float), screen((300, 200, NAME)).astype(float)
    x = np.arange(full.shape[1])
    # It fades in from left to right, but all of it is faintly there from the start.
    fade = [np.clip(0.3 + (n * 30 + 330 - x) / 60, 0.3, 1) for n in range(12)]
    assert keys.typed_areas([empty.astype(np.uint8), *((empty + (full - empty) * f).astype(np.uint8) for f in fade)]) == []


def test_the_same_line_with_its_neighbour_is_not_new_text():
    assert keys.around("Weekly plan", "Weekly My Files plan") and keys.around("Weekly plan", "2 Weekly plan")
    assert not keys.around("Weekly plan", "Weekly plan for May") and not keys.around("Weekly plan", "Lunch order")


def test_a_progress_bar_is_not_typing():
    assert keys.typed_areas([screen(bar=12 * n) for n in range(20)]) == []


def test_a_guess_without_proof_never_becomes_a_typing_step(monkeypatch, tmp_path):
    shown = {"app": "Files", "control": "", "what_changed": "Folders appeared.", "new_text": "Quarterly sales",
             "title": "Type Quarterly sales", "instruction": "Type **Quarterly sales**.", "useful": True}
    monkeypatch.setattr(pipeline.ai, "look", lambda *a: dict(shown))
    m = media.Moment(1, 2, "change", 0.5, 0.5, weight=0.01, extra={"keyboard": True, "grew": False})
    seen = pipeline._look(tmp_path / "x.jpg", m, "", "")
    assert seen["untrue"] and not seen["new_text"] and "typed" not in pipeline._how(m)
    assert "did not type" in pipeline._hint(m)

    m.extra["grew"] = True
    assert pipeline._look(tmp_path / "x.jpg", m, "", "")["new_text"] == "Quarterly sales"


def test_recorded_keys_need_no_proof(monkeypatch, tmp_path):
    m = media.Moment(1, 2, "typing", before=1, after=2)
    monkeypatch.setattr(media, "grey", lambda *a: [screen()] * 12)
    pipeline._check_typing(tmp_path / "none.mp4", m, tmp_path)
    assert pipeline._by_keyboard(m) and not pipeline._guessed(m)


def test_overlapping_looks_become_one_text():
    assert keys.join("we should send the report to eve", "the report to everyone on Monday") == \
        "we should send the report to everyone on Monday"
    assert keys.join("Quarterly", "Quarterly sales") == "Quarterly sales"
    assert keys.join("Quarterly sales", "sales") == "Quarterly sales"
    assert keys.join("example.com/todomy", "example.com/todomvc") == "example.com/todomvc"
    assert keys.join("Room 12 is free", "Room 13 is free") is None
    assert keys.join("Send the agenda", "Order lunch for six") is None


def test_a_long_line_is_read_once(monkeypatch, tmp_path):
    m = media.Moment(1, 25, "typing", before=1, after=25)
    seen = iter(["Quarterly", "Quarterly sales", "Quarterly sales", "Budget"])
    monkeypatch.setattr(media, "grey", lambda *a: [screen()] * 12)
    monkeypatch.setattr(keys, "typed_areas", lambda shots: [((0, 0, 9, 9), 5)])
    monkeypatch.setattr(pipeline, "_read_line", lambda *a: next(seen, "Budget"))
    pipeline._check_typing(tmp_path / "none.mp4", m, tmp_path)
    pipeline._read_typing(tmp_path / "none.mp4", m, tmp_path)
    assert m.extra["read"][0] == ["Quarterly sales"] and len(m.extra["read"]) <= 2


def note(n, t, title, said="", app="Files", **extra):
    m = media.Moment(t, t + 0.5, "change", 0.5, 0.5, weight=0.01, before=t - 0.2, after=t + 0.7, extra=extra)
    return {"n": n, "m": m, "how": "probably a click", "said": said, "app": app, "control": title, "useful": True,
            "what_changed": "It lit up.", "new_text": "", "title": title, "instruction": f"{title} in the list."}


def titles(*notes, written=()):
    return [s["title"] for s in pipeline._assemble(list(written), list(notes))]


def test_clicking_through_a_list_keeps_only_the_last_choice():
    a, b, c = (note(i, 3 * i, f"Select the {x} slide") for i, x in enumerate(("Budget", "Staff", "Summary"), 1))
    done = note(4, 12, "Open the View menu")
    assert titles(a, b, c, done) == ["Select the Summary slide", "Open the View menu"]


def test_choices_that_matter_are_kept():
    talked = note(1, 3, "Select the Budget slide", said="First we pick the budget slide")
    assert len(titles(talked, note(2, 6, "Select the Summary slide"))) == 2
    assert len(titles(note(1, 3, "Click Save"), note(2, 6, "Click Close"))) == 2
    assert len(titles(note(1, 3, "Select the Budget slide"), note(2, 40, "Select the Summary slide"))) == 2
    assert len(titles(note(1, 3, "Select the Arial font"), note(2, 6, "Select the size 24"))) == 2
    assert len(titles(note(1, 3, "Select the Archive folder"), note(2, 6, "Select the Summary file"))) == 2


def test_the_writer_cannot_make_up_typing():
    made_up = {"from": [1], "title": "Enter the name", "instruction": "Type **Summary**.",
               "result": "", "tip": "", "caption": "x"}
    assert titles(note(1, 3, "Open the Summary folder"), written=[made_up]) == ["Open the Summary folder"]
    assert titles(note(1, 3, "Fill the box", keyboard=True, grew=True), written=[made_up]) == ["Enter the name"]
    assert titles(note(1, 3, "Fill the box", said="and type Summary here"), written=[made_up]) == ["Enter the name"]


def test_typing_joined_to_a_click_keeps_its_seconds(monkeypatch, tmp_path):
    acts = [media.Moment(4, 5, "click", 0.5, 0.5), media.Moment(6, 8, "typing"), media.Moment(9, 12, "typing"),
            media.Moment(30, 31, "click", 0.9, 0.9)]
    first, second = media._condense(acts, 2)
    assert first.kind == "click" and media.typed_spans(first) == [(6, 8), (9, 12)] and not media.typed_spans(second)
    looked = []
    monkeypatch.setattr(media, "grey", lambda video, start, end, rate: looked.append((start, end)) or [screen()] * 12)
    monkeypatch.setattr(keys, "typed_areas", lambda shots: [((700, 440, 800, 460), 5)])
    monkeypatch.setattr(pipeline, "_read_line", lambda *a: "Quarterly sales")
    pipeline._check_typing(tmp_path / "none.mp4", first, tmp_path)
    pipeline._read_typing(tmp_path / "none.mp4", first, tmp_path)
    assert looked == [(5.6, 8.6), (8.6, 12.6)] and first.extra["read"] == [["Quarterly sales"]]
    assert pipeline._how(first) == "clicked, then typed" and "Then they typed" in pipeline._hint(first)
    assert pipeline._by_keyboard(first)


def test_a_drag_says_where_it_started_and_ended(tmp_path):
    events = [{"type": "click", "t": 2.0, "x": 0.7, "y": 0.5, "x2": 0.1, "y2": 0.4, "end": 4.0, "button": "left"},
              {"type": "click", "t": 9.0, "x": 0.2, "y": 0.2, "button": "left"}]
    acts = moments_of(events)
    drag, click = acts
    assert drag.extra["to"] == (0.1, 0.4) and drag.after > 4.5 and "to" not in click.extra
    assert pipeline._how(drag) == "dragged" and "let go" in pipeline._hint(drag)
    before, after = tmp_path / "b.png", tmp_path / "a.png"
    Image.fromarray(screen((900, 440, NAME))).save(before)
    Image.fromarray(screen((120, 340, NAME))).save(after)
    assert pipeline._sheet(before, after, drag, tmp_path / "s.jpg").exists()
    assert pipeline._step({"title": "Drag it", "instruction": "x", "result": "", "tip": "", "caption": ""},
                          [{"m": drag, "app": "Files"}])["marker"] == [0.7, 0.5]


def moments_of(events):
    real, media.screen_changes = media.screen_changes, lambda *a: []
    try:
        return media.find_moments(None, 60.0, events, 100)
    finally:
        media.screen_changes = real


def test_typing_far_from_the_click_is_shown_where_it_happened(tmp_path):
    m = media.Moment(1, 5, "click", 0.27, 0.01, before=1, after=5, weight=0.02,
                     extra={"fill": True, "keys": [(2, 5)], "where": [0.02, 0.8, 0.1, 0.02], "apart": True, "read": [["Report"]]})
    before, after = tmp_path / "b.png", tmp_path / "a.png"
    Image.fromarray(screen()).save(before)
    Image.fromarray(screen((40, 725, "Report"))).save(after)
    pipeline._sheet(before, after, m, tmp_path / "s.jpg")
    assert m.extra["strip"] and "do not say they clicked" in pipeline._hint(m) and pipeline._how(m) == "typed text"
    words = {"title": "Name it", "instruction": "x", "result": "", "tip": "", "caption": ""}
    step = pipeline._step(words, [{"m": m, "app": "Files"}])
    assert step["marker"] is None and step["box"] == [0.02, 0.8, 0.1, 0.02]


def test_the_edge_of_the_screen_is_explained():
    assert "taskbar" in pipeline._hint(media.Moment(1, 2, "click", 0.5, 0.99, weight=0.4))
    assert "title bar" in pipeline._hint(media.Moment(1, 2, "click", 0.3, 0.01, weight=0.01))
    assert "taskbar" not in pipeline._hint(media.Moment(1, 2, "click", 0.5, 0.5, weight=0.4))


def test_what_changes_by_itself_is_not_a_step(monkeypatch):
    show = [media.Moment(t, t + 0.5, "change", weight=0.4) for t in range(20, 50, 10)]
    monkeypatch.setattr(media, "screen_changes", lambda *a: list(show))
    clicks = [{"type": "click", "t": 2.0, "x": 0.5, "y": 0.5, "button": "left"},
              {"type": "click", "t": 5.0, "x": 0.3, "y": 0.01, "button": "left"},  # an empty title bar
              {"type": "click", "t": 8.0, "x": 0.2, "y": 0.6, "button": "left"}]
    assert [m.t for m in media.find_moments(None, 60.0, clicks, 100)] == [2.0, 8.0]
    assert len(media.find_moments(None, 60.0, clicks[:1], 100)) == 4  # one click doesn't prove that it sees them all
    monkeypatch.setattr(media, "_find_pointers", lambda video, duration, changes, *a: changes)
    assert len(media.find_moments(None, 60.0, [], 100)) == 3  # without recorded input, the picture is all there is


def test_text_the_writer_corrected_is_not_added_again():
    n = note(1, 3, "Name the slide", keyboard=True, grew=True, certain=["The Finaf Report sad"])
    w = {"from": [1], "title": "Name the slide", "instruction": "Type 'The Final Report' into the title field.",
         "result": "", "tip": "", "caption": "x"}
    step, = pipeline._assemble([w], [n])
    assert step["instruction"] == w["instruction"]
    n["m"].extra["certain"] = ["Order lunch for six"]
    assert "Order lunch for six" in pipeline._assemble([w], [n])[0]["instruction"]


def test_the_window_title_names_the_app(tmp_path):
    im = Image.new("RGB", (1920, 1080), (245, 245, 245))
    ImageDraw.Draw(im).text((40, 3), "Quarterly plan - Notebook", (30, 30, 30), ImageFont.truetype(FONT.path, 15))
    im.save(tmp_path / "a.png")
    assert not ocr.available or "Notebook" in pipeline._window(tmp_path / "a.png")
    Image.new("RGB", (1920, 1080), (245, 245, 245)).save(tmp_path / "b.png")
    assert pipeline._window(tmp_path / "b.png") == ""


@pytest.mark.parametrize("wrote, reads", [
    ("**Export** button to save it.", "Click the **Export** button to save it."),
    ('**Click** the "Save and send" button. It closes.', "Click the **Save and send** button. It closes."),
    ("**Select** the **Total** row.", "Select the **Total** row."),
    ("**Choose files...** to add one.", "Click **Choose files...** to add one."),
    ("**Export** opens a window.", "**Export** opens a window."),
    ("Click **Export** to save it.", "Click **Export** to save it."),
])
def test_an_instruction_says_what_to_do(wrote, reads):
    n = note(1, 3, "Export the plan")
    w = {"from": [1], "title": "Export the plan", "instruction": wrote, "result": "", "tip": "", "caption": "x"}
    assert pipeline._assemble([w], [n])[0]["instruction"] == reads
