"""X4r-11: "Refine with lasers" says it in plain words when the laser lines' disagreement held the step back
(ohs.server.processing.REFINE_HELD_ALL / REFINE_HELD_PART, from anchor_to_points' report["held_back"])."""
from __future__ import annotations

from test_server_error_words import problems, program_words, retired_names

from ohs.server.processing import REFINE_HELD_ALL, REFINE_HELD_PART, REFINE_HELD_SHARE, refine_held_share


def test_the_held_back_share_comes_from_the_report_and_is_zero_for_older_reports():
    assert refine_held_share({"held_back": {"share": 0.62, "spread_mm": 0.4, "agree": 1.0}}) == 0.62
    assert refine_held_share({"used": 900}) == 0.0 and refine_held_share({"held_back": None}) == 0.0
    assert 0.0 < REFINE_HELD_SHARE < 0.5


def test_the_held_back_sentences_are_plain_words():
    whole = REFINE_HELD_ALL
    part = "Pulled 3.1 % of the surface onto 12,000 laser points; " + REFINE_HELD_PART.format(40)
    assert whole == ("The laser lines from different moments of the scan disagree with each other more than with the "
                     "surface here, so the mesh was left as it was")
    assert part.endswith("(40 % of where it would have moved), it was left as it was")
    for text in (whole, part):
        src = f"X_HINT = {text!r}"
        found = problems(src) + retired_names(src) + program_words(src)
        assert not found, found
