"""A dot frame at exactly a laser frame's time, positioning on targets (``ohs.app.dot_pass``; review 1, track F3).

``ohs.track.pose_between.place_laser_frames`` leaves such a frame out as "same_time" (a recording fault: duplicate
times across kinds). The dot pass reads the reasons with the roles swapped; the frame's cause and its words must be
its own, not "recording_gap" (a gap in time or frames the recording does not hold) or "scan_end".
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from ohs.app.dot_pass import DOT_CAUSES, DOT_LEFT_OUT, _cause
from ohs.track.pose_between import LEFT_OUT_REASONS, place_laser_frames


def test_a_dot_frame_at_a_laser_frames_own_time_has_its_own_cause_and_words():
    dt = 1 / 30
    lasers = [(2 * k + 1, 100.0 + k * dt, True, np.eye(4)) for k in range(5)]  # positioned laser frames
    (p,) = place_laser_frames([(4, lasers[2][1])], lasers)  # a dot frame at the third laser frame's own time
    assert p.T_wc is None and p.reason == "same_time"
    pos = SimpleNamespace(t=[x[1] for x in lasers], T_wc=[x[3] for x in lasers])
    assert _cause(p, pos) == "same_time"
    assert "same_time" in DOT_CAUSES and "same time" in DOT_CAUSES["same_time"]
    assert set(LEFT_OUT_REASONS) <= set(DOT_LEFT_OUT)  # every reason has its words in the report
