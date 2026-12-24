import numpy as np
from PIL import Image, ImageDraw

from showhow import pipeline
from showhow.light import relit


def page(extra=False, dim=1.0, spot=None, dialog=False):
    im = Image.new("RGB", (960, 540), (58, 58, 60))
    d = ImageDraw.Draw(im)
    for y in range(20, 520, 26):
        d.text((30, y), "Verse one of the song and more words", fill=(230, 230, 230))
        d.rectangle([520, y, 900, y + 15], fill=(200, 196, 180))
    if extra:
        d.rectangle([300, 200, 420, 260], fill=(250, 220, 0))
    a = np.asarray(im, np.float32)
    lit = a * dim
    if spot:
        lit[spot[1]:spot[3], spot[0]:spot[2]] = a[spot[1]:spot[3], spot[0]:spot[2]]
    im = Image.fromarray(lit.astype(np.uint8))
    if dialog:
        ImageDraw.Draw(im).rectangle([380, 180, 580, 320], fill="white")
    return im


def test_dimming_is_not_a_change():
    for dim in (0.8, 0.5, 0.35):
        for a, b in ((page(), page(dim=dim)), (page(dim=dim), page()), (page(), page(dim=dim, spot=(20, 100, 480, 300)))):
            assert pipeline._changed(a, b) == []


def test_real_changes_show_through_a_change_of_light():
    parts = pipeline._changed(page(), page(extra=True, dim=0.5))
    assert len(parts) == 1 and abs(parts[0][0] - 300 / 960) < 0.02 and abs(parts[0][2] - 120 / 960) < 0.03
    (x, y, w, h), = pipeline._changed(page(), page(dim=0.5, dialog=True))
    assert abs(x - 380 / 960) < 0.02 and abs(w - 200 / 960) < 0.03


def test_other_pages_and_typing_are_changes():
    blank = Image.new("RGB", (960, 540), "white")
    assert sum(p[2] * p[3] for p in pipeline._changed(page(), blank)) > 0.5
    assert sum(p[2] * p[3] for p in pipeline._changed(blank, page())) > 0.5
    a = np.zeros((100, 100), np.int16)
    assert relit(a, a) is a
