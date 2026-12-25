"""Reading typed text off the screen."""
import pytest
from PIL import Image, ImageDraw, ImageFont

from showhow import media, ocr, pipeline

pytestmark = pytest.mark.skipif(not ocr.available, reason="tesseract is not installed")
FONT = ImageFont.truetype(str(media.FONTS / "Onest-SemiBold.ttf"), 20)


def screen(path, *texts, box=None):
    im = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(im)
    d.text((40, 60), "Item", "black", FONT)
    if box:
        d.rectangle(box, fill="#dde6ff", outline="black")
        d.text((box[0] + 30, box[1] + 30), "Save changes before closing", "black", FONT)
    for x, y, text in texts:
        d.text((x, y), text, "black", FONT)
    im.save(path, quality=95)
    return path


def test_rows_of_values_are_read_in_order(tmp_path):
    a, b, c = (40, 120, "Groceries"), (400, 120, "1178"), (40, 160, "Internet")
    shots = [screen(tmp_path / f"{i}.png", *t) for i, t in enumerate([(), (a,), (a, b), (a, b, c), (a, b, c)])]
    assert ocr.entries(ocr.typed(shots, pipeline._changed), 75) == [["Groceries", "1178"], ["Internet"]]


def test_a_formula_counts_and_its_result_does_not(tmp_path):
    shots = [screen(tmp_path / "0.png"), screen(tmp_path / "1.png", (400, 120, "=SUM(B4:B9)")),
             screen(tmp_path / "2.png", (400, 120, "3456"))]
    read = ocr.entries(ocr.typed(shots, pipeline._changed), 60)
    assert read and read[0][0].startswith("=SUM")


def test_buttons_beside_a_formula_bar_are_not_typed(tmp_path):
    shots = [screen(tmp_path / "0.png"), *(screen(tmp_path / f"{n}.png", (360, 120, "Xv"), (400, 120, "1178")) for n in (1, 2))]
    assert ocr.entries(ocr.typed(shots, pipeline._changed)) == [["1178"]]


def test_letters_behind_the_pointer_are_read_later(tmp_path):
    def shot(name, *texts, pointer=None):
        path = screen(tmp_path / name, *texts)
        if pointer:
            im = Image.open(path)
            ImageDraw.Draw(im).rectangle([pointer[0], pointer[1], pointer[0] + 40, pointer[1] + 26], fill="black")
            im.save(path)
        return path
    row = ((40, 120, "Electricity"), (400, 120, "352"))
    shots = [shot("0.png", pointer=(30, 118)), shot("1.png", *row, pointer=(30, 118))]
    later = shot("2.png", *row, pointer=(700, 400))
    assert ocr.entries(ocr.typed(shots, pipeline._changed, later), 75) == [["Electricity", "352"]]


def test_text_that_appears_all_at_once_is_not_typing(tmp_path):
    song = [(60, 160 + 34 * n, line) for n, line in enumerate((
        "Morning breaks above the river", "Every garden wakes again", "Quiet voices join together",
        "Golden fields receive the rain", "Children gather near the window"))]
    shots = [screen(tmp_path / "0.png"), screen(tmp_path / "1.png", *song), screen(tmp_path / "2.png", *song)]
    small = lambda a, b, light=False: [[*p[:2], p[2] * 0.1, p[3]] if light else p for p in pipeline._changed(a, b)]  # noqa: E731
    assert ocr.typed(shots, small) == []
    slowly = [screen(tmp_path / f"s{n}.png", *song[:n]) for n in range(6)]
    assert len(ocr.typed(slowly, small, pace=3)) == 5


def test_small_words_are_kept(tmp_path):
    text = "Hire a photographer for the spring event"
    shots = [screen(tmp_path / f"{n}.png", (40, 160, text[:n * 10])) for n in range(5)]
    assert ocr.entries(ocr.typed(shots, pipeline._changed)) == [[text]]


def test_a_dialog_is_not_typing(tmp_path):
    shots = [screen(tmp_path / "0.png"), screen(tmp_path / "1.png", box=(300, 200, 900, 560))]
    assert ocr.typed(shots, pipeline._changed) == []


def test_everything_read_reaches_the_guide():
    m = media.Moment(1, 2, "change", extra={"keyboard": True, "certain": ["Internet", "292", "613"]})
    note = {"m": m, "new_text": ""}
    w = pipeline._with_text({"title": "Add the internet row", "instruction": "Type **292** in the Planned column."}, [note])
    assert w["instruction"].endswith("Type **613**.")
    m.extra["certain"] = ["Groceres", "273"]  # the pointer hid a letter
    w = pipeline._with_text({"title": "Add groceries", "instruction": "Type 'Groceries' in A3."}, [note])
    assert w["instruction"] == "Type 'Groceries' in A3. Type **273**."
    m.extra["certain"] = ["Internet", "292", "613"]
    assert pipeline._plain_typing(m, "Calc")["instruction"] == "Type **Internet**, **292** and **613**, one field after another."


def test_a_link_read_as_one_word_is_not_typed_when_it_reads_as_two():
    old = ocr.Word("Viewhistory", 90, 1017, 700, 75, 14)
    assert ocr._within(ocr.Word("View", 89, 1017, 700, 30, 11), old)
    assert ocr._within(ocr.Word("Nstory", 59, 1052, 696, 40, 28), old)
    assert not ocr._within(ocr.Word("Budget", 89, 1017, 700, 40, 11), old)


def test_a_box_used_twice_gives_two_lines(tmp_path):
    box, first, second = (300, 120), "Water the garden", "Call grandmother today"
    shots = [screen(tmp_path / "0.png"), screen(tmp_path / "1.png", (*box, first)),
             screen(tmp_path / "2.png", (300, 200, first)), screen(tmp_path / "3.png", (*box, second), (300, 200, first))]

    def changed(a, b, light=False):
        # Rows that move are a large change.
        return [[0, 0, 1, 1]] if light and a.getpixel((0, 0)) and b.tobytes() == Image.open(shots[2]).convert("RGB").tobytes() \
            else pipeline._changed(a, b)
    assert ocr.entries(ocr.typed(shots, changed)) == [[first], [second]]


def test_what_was_sent_is_completed_from_the_list():
    def row(y, text):
        return [ocr.Word(t, 95, 300 + 60 * i, y, 55, 14) for i, t in enumerate(text.split())]
    kept = row(120, "Book the big")
    ocr._submitted(kept, [], row(200, "Book the big hall"))
    assert [k.text for k in kept] == ["Book", "the", "big", "hall"]
    kept = row(120, "Book the big hcll")
    ocr._submitted(kept, [], row(200, "Book the big hall"))
    assert kept[-1].text == "hall"
    kept = row(120, "Book the big")  # still in the box: what is below is a suggestion
    ocr._submitted(kept, [], row(120, "Book the big") + row(200, "Book the big hall"))
    assert len(kept) == 3


def test_a_suggestion_pushed_along_is_not_typed(tmp_path):
    shots = [screen(tmp_path / "0.png")] + [
        screen(tmp_path / f"{i}.png", (200, 120, t), (240 + 12 * len(t), 120, "Example Search"))
        for i, t in enumerate(("river", "riverboat", "riverboat holiday"), 1)]
    assert ocr.entries(ocr.typed(shots, pipeline._changed)) == [["riverboat holiday"]]


def test_the_name_at_a_click(tmp_path):
    im = Image.open(screen(tmp_path / "0.png", (300, 120, "Save as"), (500, 120, "Print")))
    assert ocr.label(im, 330, 132) == "Save as" and ocr.label(im, 520, 132) == "Print" and ocr.label(im, 700, 400) == ""
