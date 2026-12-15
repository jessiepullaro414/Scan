"""Is the scanner still warming up? (X4l, ``ohs.calib.warmup``)

Seen on the owner's scanner (2026-12-14): the cameras were calibrated minutes after connecting, at 27.05 degC; the
scanner warmed 5 to 6 degC in its first 20 minutes and the cold calibration did not fit it warm. Before a calibration
step the app now says when the scanner is still warming up. The helper is a plain function of the board's
``(time s, degC)`` readings: warming, settled, unknown with too little data, the hysteresis, a gap in the readings,
and the words.
"""
from __future__ import annotations

import math

import pytest

from ohs.calib import warmup


def readings(rate_c_per_min: float, seconds: float = 360.0, start: float = 27.0, t0: float = 1000.0,
             noise: float = 0.03) -> list[tuple[float, float]]:
    """One reading a second rising ``rate_c_per_min``, with a fixed wobble of ``noise`` degC and the chip's
    1/256 degC steps (as the board sends them)."""
    out = []
    for k in range(int(seconds) + 1):
        c = start + rate_c_per_min * k / 60.0 + noise * math.sin(1.7 * k)
        out.append((t0 + k, round(round(c * 256.0) / 256.0, 2)))
    return out


def test_a_scanner_warming_up_is_said_to_warm_up():
    """The owner's case: about 0.3 degC a minute in the first minutes after connecting."""
    r = warmup.assess(readings(0.3), connected_s=6 * 60)
    assert r["state"] == "warming" and r["rate_c_per_min"] == pytest.approx(0.3, abs=0.02), r
    assert r["wait_min"] == math.ceil(warmup.TAU_MIN * math.log(0.3 / warmup.SETTLED_C_PER_MIN)) == 13
    assert r["minutes_connected"] == 6.0 and r["samples"] == 301 and r["span_s"] == 300.0 and r["why"] is None
    # the first minutes after plugging in (0.8 degC a minute) wait the longest, never more than 20 minutes
    assert warmup.assess(readings(0.8))["wait_min"] == 20
    # near the settled limit (still warming by the hysteresis): the shortest wait
    assert warmup.assess(readings(0.08), previous="warming")["wait_min"] == 5


def test_a_settled_scanner_is_not_said_to_warm_up():
    for rate in (0.0, 0.02, -0.2):  # flat, a slow drift with the room, cooling
        r = warmup.assess(readings(rate))
        assert r["state"] == "settled" and r["wait_min"] is None, (rate, r)
        assert warmup.notice(r) is None


def test_too_little_data_is_unknown():
    assert warmup.assess([])["state"] == "unknown"
    assert warmup.assess([])["why"] == "no temperature readings"
    r = warmup.assess(readings(0.5, seconds=90))  # 90 s: under the 2 minutes needed
    assert r["state"] == "unknown" and r["rate_c_per_min"] is None and r["why"] == "too few temperature readings yet"
    sparse = readings(0.5)[::30]  # 13 readings over 6 minutes: under MIN_SAMPLES
    assert warmup.assess(sparse)["state"] == "unknown"
    # the newest reading 30 s old (the motion sensor stopped): unknown, not what it said before
    r = warmup.assess(readings(0.5), now=1000.0 + 360.0 + 30.0)
    assert r["state"] == "unknown" and r["why"] == "no recent temperature reading"
    # junk is skipped, not raised
    assert warmup.assess([(1.0, float("nan")), ("x", 2), None])["state"] == "unknown"
    assert warmup.notice(warmup.assess([])) is None and warmup.notice(None) is None


def test_the_hysteresis_keeps_the_answer_from_flipping_at_the_limit():
    between = readings(0.07)  # between the settled limit (0.05) and the warming limit (0.10)
    assert warmup.assess(between)["state"] == "settled"
    assert warmup.assess(between, previous="settled")["state"] == "settled"
    assert warmup.assess(between, previous="warming")["state"] == "warming"  # once warming, it stays so ...
    assert warmup.assess(readings(0.03), previous="warming")["state"] == "settled"  # ... until under 0.05
    assert warmup.assess(readings(0.12), previous="settled")["state"] == "warming"


def test_a_gap_in_the_readings_ends_the_series():
    """The board unplugged and plugged in warm (or the motion sensor stopped for a while): the readings before the gap
    are not joined to those after it, which would read as a fast warm-up."""
    before = [(1000.0 + k, 25.0) for k in range(201)]  # flat at 25.0 degC
    after = [(1260.0 + k, 30.0) for k in range(161)]  # 60 s later, flat at 30.0 degC
    r = warmup.assess(before + after)
    assert r["state"] == "settled" and r["rate_c_per_min"] == 0.0 and r["samples"] == 161, r
    # joined, the window would have read a rise of 5 degC within it
    joined = warmup._slope_per_min([p for p in before + after if p[0] >= 1420.0 - warmup.WINDOW_S])
    assert joined > warmup.WARMING_C_PER_MIN
    # too little after the gap: unknown
    assert warmup.assess(before + after[:60])["state"] == "unknown"
    # a short pause (under MAX_GAP_S) does not split the series
    paused = [p for p in readings(0.3) if not 1100.0 < p[0] < 1120.0]
    assert warmup.assess(paused)["state"] == "warming"


JUST_CONNECTED = ("The scanner was connected only a few minutes ago, so it is probably still warming up. For the best "
                  "calibration wait about 15 minutes, or carry on.")


def test_just_after_connecting_too_little_data_says_probably_warming():
    """Review mend 1: the owner calibrated minutes after connecting, when the readings were still too few to give a
    rate. Too few readings within JUST_CONNECTED_S of connecting is its own state, with its own words; it never reads as
    warming or settled."""
    for samples, connected in ((readings(0.5, seconds=60), 120.0), ([], 30.0), (readings(0.0, seconds=90), 0.0)):
        r = warmup.assess(samples, connected_s=connected)
        assert r["state"] == "just_connected" and r["rate_c_per_min"] is None and r["wait_min"] is None, r
        assert warmup.notice(r) == JUST_CONNECTED
    # connected longer ago: unknown, no words
    r = warmup.assess(readings(0.5, seconds=60), connected_s=warmup.JUST_CONNECTED_S + 1)
    assert r["state"] == "unknown" and warmup.notice(r) is None
    # no connection time given: unknown, as before
    assert warmup.assess(readings(0.5, seconds=60))["state"] == "unknown"
    # stale readings are not a lack of data: unknown even just after connecting
    r = warmup.assess(readings(0.5), now=1000.0 + 360.0 + 30.0, connected_s=60.0)
    assert r["state"] == "unknown" and r["why"] == "no recent temperature reading"
    # enough readings: a rising rate is warming whatever the connection time; a flat one is "settled" only after the
    # first JUST_CONNECTED_S (2026-12-15: a flat rate in the first 10 minutes is "just_connected", see below)
    assert warmup.assess(readings(0.0), connected_s=warmup.JUST_CONNECTED_S + 1)["state"] == "settled"
    assert warmup.assess(readings(0.3), connected_s=60.0)["state"] == "warming"


def test_a_flat_rate_in_the_first_ten_minutes_is_just_connected():
    """2026-12-15 overnight measurement: after a cold start the board read flat for 4 minutes while the cameras had
    started to move, and after a quick restart it never rose while the cameras took 10 to 15 minutes to come back. In
    the first JUST_CONNECTED_S a flat rate says "just connected", never "settled" and never "warming"."""
    assert warmup.JUST_CONNECTED_S == 600.0
    for connected in (150.0, 400.0, 599.0):
        r = warmup.assess(readings(0.0), connected_s=connected)
        assert r["state"] == "just_connected" and r["wait_min"] is None, (connected, r)
        assert r["rate_c_per_min"] == pytest.approx(0.0, abs=0.02)  # the rate is kept
        assert warmup.notice(r) == JUST_CONNECTED
    r = warmup.assess(readings(0.0), connected_s=601.0)
    assert r["state"] == "settled" and warmup.notice(r) is None
    assert warmup.assess(readings(0.0))["state"] == "settled"  # no connection time: as before
    # warming in the first minutes stays warming (its wait is the better words)
    for connected in (150.0, 599.0):
        r = warmup.assess(readings(0.3), connected_s=connected)
        assert r["state"] == "warming" and r["wait_min"] == 13, r
    # stale readings stay unknown
    assert warmup.assess(readings(0.0), now=1000.0 + 360.0 + 30.0, connected_s=150.0)["state"] == "unknown"


# the board's temperature once a minute, measured 2026-12-15 (D:\OpenHandScan-work\scratch\hw\warm_fixture.txt):
# (seconds since the camera came on, degC)
COLD_START = [  # thermal_b: a cold start, the scanner at room temperature
    (3.4, 22.02), (63.4, 22.00), (123.4, 21.98), (183.4, 22.25), (243.4, 22.34), (303.4, 22.47), (363.5, 22.63),
    (423.4, 23.00), (483.4, 23.04), (543.3, 23.07), (603.4, 23.29), (663.3, 23.53), (723.4, 23.82), (783.4, 23.75),
    (843.4, 23.85), (903.5, 24.09), (963.4, 24.20), (1023.3, 24.24), (1083.4, 24.30), (1143.4, 24.43), (1203.4, 24.56),
    (1263.3, 24.50), (1323.4, 24.75), (1383.3, 24.67), (1443.4, 24.73), (1503.3, 24.92), (1563.4, 24.88),
    (1623.4, 25.05), (1683.4, 24.99), (1743.4, 25.00), (1803.5, 25.04), (1863.4, 25.02), (1923.3, 25.06),
    (1983.4, 25.25), (2043.4, 25.19), (2103.3, 25.26), (2163.4, 25.23), (2223.4, 25.42), (2283.4, 25.23),
    (2343.4, 25.30), (2403.4, 25.19), (2463.4, 25.30), (2523.3, 25.34), (2583.5, 25.30), (2643.3, 25.32),
    (2703.5, 25.29)]
QUICK_RESTART = [  # thermal_a "heat": the camera on again after a few minutes off, the room cooling
    (3.5, 26.34), (63.3, 26.43), (123.4, 26.41), (183.4, 26.47), (243.3, 26.46), (303.3, 26.47), (363.3, 26.51),
    (423.4, 26.45), (483.3, 26.54), (543.4, 26.59), (603.3, 26.55), (663.8, 26.61), (723.9, 26.64), (783.3, 26.50),
    (843.5, 26.63), (903.6, 26.53), (963.4, 26.57), (1023.5, 26.52), (1083.4, 26.44), (1143.7, 26.57)]


def _replay(rows: list[tuple[float, float]], step_s: int = 10) -> list[tuple[float, str]]:
    """The minute readings joined by lines to one a second, and ``assess`` asked every ``step_s`` as the server asks
    it: ``connected_s`` the time since the camera came on, ``previous`` the last "warming" / "settled"."""
    per_s = []
    for (t0, c0), (t1, c1) in zip(rows, rows[1:]):
        k = math.ceil(t0)
        while k < t1:
            per_s.append((float(k), c0 + (c1 - c0) * (k - t0) / (t1 - t0)))
            k += 1
    out, previous = [], None
    for i in range(0, len(per_s), step_s):
        t = per_s[i][0]
        r = warmup.assess(per_s[: i + 1], now=t, connected_s=t, previous=previous)
        if r["state"] in ("warming", "settled"):
            previous = r["state"]
        out.append((t, r["state"]))
    return out


def test_the_cold_start_of_2026_12_15_is_never_called_settled_while_it_warms():
    states = _replay(COLD_START)
    assert not [t for t, s in states if s == "settled" and t < 25 * 60], [(t, s) for t, s in states if t < 25 * 60]
    assert any(s == "warming" for t, s in states if t <= 6 * 60)
    assert all(s == "warming" for t, s in states if 6 * 60 <= t < 25 * 60)
    assert any(s == "settled" for t, s in states if t <= 35 * 60)


def test_the_quick_restart_of_2026_12_15_is_not_called_settled_in_its_first_ten_minutes():
    states = _replay(QUICK_RESTART)
    assert all(s in ("just_connected",) for t, s in states if t < 10 * 60), states
    assert all(s == "settled" for t, s in states if t > 10 * 60), states


def test_now_earlier_than_the_newest_reading_drops_the_later_readings():
    r = warmup.assess(readings(0.3), now=1300.0)  # readings up to 1360: the last 60 s are after "now"
    assert r["state"] == "warming" and r["samples"] == 301 and r["span_s"] == 300.0, r


def test_a_nan_inside_a_long_series_is_skipped():
    s = readings(0.3)
    for k in (50, 120, 121, 300):
        s[k] = (s[k][0], float("nan"))
    s[200] = (float("inf"), 27.0)
    r = warmup.assess(s)
    assert r["state"] == "warming" and r["samples"] == 301 - 4 and r["rate_c_per_min"] == pytest.approx(0.3, abs=0.02)


def test_junk_never_raises():
    """Review mend 5: a mapping (KeyError), a huge integer (OverflowError) and a bad connection time are skipped."""
    s = readings(0.3) + [{}, {"t": 1.0}, (10 ** 400, 27.0), (1361.0, 10 ** 400)]
    assert warmup.assess(s)["state"] == "warming"
    for bad in ("x", 10 ** 400, float("nan"), None):
        r = warmup.assess(readings(0.3), connected_s=bad)
        assert r["state"] == "warming" and r["minutes_connected"] is None, bad
        assert warmup.assess([], connected_s=bad)["state"] == "unknown", bad  # no time known: not "just connected"


def test_the_words():
    r = warmup.assess(readings(0.3))
    assert warmup.notice(r) == ("The scanner is still warming up (0.3 °C a minute). A calibration made now may not "
                                "fit once it is warm: wait about 13 minutes, or carry on.")
    # in the hysteresis band the rate can read under 0.1: never "0.0 °C a minute"
    slow = warmup.assess(readings(0.06), previous="warming")
    assert slow["state"] == "warming" and "(0.1 °C a minute)" in warmup.notice(slow)
    assert "wait about 5 minutes" in warmup.notice(slow)
