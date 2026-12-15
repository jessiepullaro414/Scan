"""``tools/laser_focus.py`` (X4m): a folder of pictures is read (a side-by-side picture by its left half),
the table gives one row per laser, and the background of a view is the median of the other lasers'
frames (the minimum is darker than every frame along an edge the frames jitter across)."""
from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

SOFTWARE = Path(__file__).resolve().parents[1]
if str(SOFTWARE) not in sys.path:
    sys.path.insert(0, str(SOFTWARE))

from tools import laser_focus as T  # noqa: E402

from test_calib_laser_focus import H, W, draw  # noqa: E402


def test_a_folder_of_pictures_is_read_and_tabled(tmp_path):
    cv2.imwrite(str(tmp_path / "a.png"), draw(fwhm=8.0, seed=1))
    cv2.imwrite(str(tmp_path / "b.png"), np.hstack([draw(fwhm=12.0, seed=2), np.full((H, W), 100, np.uint8)]))
    rows = T.from_pictures(tmp_path)
    assert [r["view"] for r in rows] == ["a.png", "b.png"]
    assert abs(rows[0]["reading"]["fwhm_px"] - 8.0) < 0.4 and abs(rows[1]["reading"]["fwhm_px"] - 12.0) < 0.6, rows
    text = T.table(rows)
    assert "| ? | 2/2 | vertical |" in text and "wobble px" in text, text
    assert T.main([str(tmp_path), "--json", str(tmp_path / "out.json")]) == 0 and (tmp_path / "out.json").is_file()


def test_the_background_is_the_median_of_the_other_frames():
    a = np.zeros((4, 6), np.uint8)
    a[:, 3:] = 200  # an edge ...
    b = np.zeros_like(a)
    b[:, 4:] = 200  # ... that moved by a pixel between the frames
    c = a.copy()
    c[0, 0] = 255  # another laser's line in one frame
    bg = T.background([a, b, c])
    assert bg[0, 0] == 0 and (bg == a).all()  # the median: no line, the edge where most frames have it
    assert (T.background([a, b]) == np.minimum(a, b)).all()  # two: the minimum
    assert T.background([]) is None
