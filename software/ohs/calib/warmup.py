"""Is the scanner still warming up? (X4l, 2026-12-14)

Seen on the owner's scanner: the board's motion-sensor (IMU) chip warms by 5 to 6 degC in the first 20
minutes after the scanner is plugged in, and a camera calibration made in those minutes did not fit the
warm scanner (its own calibration check failed 16 minutes later, and scans made 4 to 6 degC warmer read
left/right row mismatches of 0.5 to 0.9 px against 0.1 px for a scan calibrated and made at one
temperature). So before a calibration step the app says when the scanner is still warming up. It only
warns: the step starts either way.

:func:`assess` is a plain function of the board's recent temperature readings (``(time s, degC)``,
about one a second while the IMU streams; any clock in seconds, for example ``time.monotonic()``):

* **rate**: the least-squares slope of the readings of the last :data:`WINDOW_S` (5 minutes), in degC
  per minute. A slope over minutes is used, not two readings: the chip reads in 1/256 degC steps with
  a few hundredths of noise.
* **too little data** (``"unknown"``): fewer than :data:`MIN_SAMPLES` readings, or they span less than
  :data:`MIN_SPAN_S` (2 minutes), or the newest is older than :data:`STALE_S` (the IMU stopped). A gap
  longer than :data:`MAX_GAP_S` between two readings (the board was unplugged, or the IMU stopped)
  ends the series: only the readings after the last gap count.
* **warming** from :data:`WARMING_C_PER_MIN` (0.10 degC a minute) up; once warming it stays warming
  until the rate falls under :data:`SETTLED_C_PER_MIN` (0.05) (hysteresis: ``previous``, the last
  state the caller got, so the answer does not flip at the limit). Only a rising temperature counts:
  the steps are made indoors, and the case seen is the warm-up after plugging in.
* **how long to wait** (``wait_min``): the warm-up read as an exponential with time constant
  :data:`TAU_MIN` (7 minutes: 5 to 6 degC in the first 20 minutes is about 95 % of the rise at that
  constant), the minutes until the rate is under the settled limit, ``TAU * ln(rate / settled)``,
  rounded up, within :data:`WAIT_RANGE_MIN` (5 to 20 minutes).

* **just connected** (``"just_connected"``, review mend of 2026-12-14): too little data (as above, but
  not stale readings) within :data:`JUST_CONNECTED_S` (10 minutes) of connecting. Those are the minutes
  when the owner calibrated cold, and when the rate cannot be read yet. With the camera closed the board
  idles at about 23.8 degC and warms once the camera streams, so a fresh connection is a fair sign of a
  scanner still warming up. The words say "probably" and give a fixed 15 minutes.
  **A flat rate in those 10 minutes** is "just connected" too, not "settled" (the rate is kept in the
  answer); a rising one stays "warming" (its wait is the better words). Measured 2026-12-15 overnight:
  after a cold start the board read flat for its first 4 minutes (22.02, 21.98 degC...) and only then
  rose (to 25.3 degC by 40 minutes) while the cameras' row tilt had already started to move (0.06 to
  0.96 px per 1000 px, settled by about 22 minutes; the size reading by about 35), so the rule said
  "settled" from 2 to 4.5 minutes; and with the camera on again after only a few minutes off (the room
  cooling) the board never rose (26.34, 26.56, 25.85 degC) while the row tilt went 0.38 to 0.95 over the
  first 15 minutes: the cameras cool within minutes of closing and take 10 to 15 minutes to come back,
  and the board's sensor does not see it. (5 minutes before 2026-12-15.)

The limits come from one evening's readings on one scanner: provisional until more are measured.
``minutes_connected`` (when the caller gives how long the board has been connected) is reported with
the answer. It never decides "warming" (the app may connect to a scanner that has been powered for a
long time); in the first :data:`JUST_CONNECTED_S` it turns "too little data" and a flat rate into
"just connected". Without it nothing of this applies.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

__all__ = ["WINDOW_S", "MIN_SPAN_S", "MIN_SAMPLES", "MAX_GAP_S", "STALE_S", "WARMING_C_PER_MIN",
           "SETTLED_C_PER_MIN", "TAU_MIN", "WAIT_RANGE_MIN", "JUST_CONNECTED_S", "JUST_CONNECTED_WAIT_MIN", "STATES",
           "assess", "notice"]

WINDOW_S = 300.0  # the rate is the slope over the last 5 minutes of readings
MIN_SPAN_S = 120.0  # ... which must span at least 2 minutes
MIN_SAMPLES = 20  # ... with at least this many readings (the board sends about one a second)
MAX_GAP_S = 30.0  # a longer gap between two readings: only the readings after it count
STALE_S = 10.0  # the newest reading older than this (as DeviceState.imu_temp_c's staleness): unknown
WARMING_C_PER_MIN = 0.10  # from this rate up: still warming
SETTLED_C_PER_MIN = 0.05  # once warming, it stays so until the rate falls under this
TAU_MIN = 7.0  # the warm-up's time constant (minutes), for how long to wait
WAIT_RANGE_MIN = (5, 20)  # the wait said, in whole minutes
JUST_CONNECTED_S = 600.0  # this soon after connecting, too little data or a flat rate: "just_connected" (2026-12-15)
JUST_CONNECTED_WAIT_MIN = 15  # the wait said then (no rate to work it out from)
STATES = ("warming", "settled", "just_connected", "unknown")


def _finite(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def _clean(samples: Iterable[Any]) -> list[tuple[float, float]]:
    out = []
    for s in samples or ():
        try:
            t, c = float(s[0]), float(s[1])
        except (TypeError, ValueError, IndexError, KeyError, OverflowError):
            continue
        if math.isfinite(t) and math.isfinite(c):
            out.append((t, c))
    out.sort(key=lambda p: p[0])
    return out


def _slope_per_min(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mc = sum(c for _, c in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if var <= 0.0:
        return 0.0
    return 60.0 * sum((t - mt) * (c - mc) for t, c in pts) / var


def _wait_min(rate: float) -> int:
    lo, hi = WAIT_RANGE_MIN
    if rate <= SETTLED_C_PER_MIN:
        return lo
    return int(min(hi, max(lo, math.ceil(TAU_MIN * math.log(rate / SETTLED_C_PER_MIN)))))


def assess(samples: Iterable[Any], *, now: float | None = None, connected_s: float | None = None,
           previous: str | None = None) -> dict:
    """Whether the scanner is still warming up, from its recent ``(time s, degC)`` readings (module docstring).

    ``now``: the time on the readings' clock (default: the newest reading's). ``connected_s``: how long the board
    has been connected, reported as ``minutes_connected``. ``previous``: the state the caller got last time (the
    hysteresis). Returns ``{state ("warming" | "settled" | "just_connected" | "unknown"), rate_c_per_min (rounded to
    0.01, None without a rate), wait_min (minutes to wait while warming, else None), minutes_connected, span_s,
    samples (readings used), why (why there is no rate, else None)}``."""
    pts = _clean(samples)
    conn = _finite(connected_s)
    mins = None if conn is None else round(conn / 60.0, 1)
    # too little data: "just_connected" this soon after connecting (module docstring), else "unknown"
    few = "just_connected" if conn is not None and conn < JUST_CONNECTED_S else "unknown"

    def out(state: str, rate: float | None = None, used: list | None = None, why: str | None = None) -> dict:
        used = used or []
        span = round(used[-1][0] - used[0][0], 1) if len(used) >= 2 else None
        return {"state": state, "rate_c_per_min": None if rate is None else round(rate, 2),
                "wait_min": _wait_min(rate) if state == "warming" and rate is not None else None,
                "minutes_connected": mins, "span_s": span, "samples": len(used), "why": why}

    if not pts:
        return out(few, why="no temperature readings")
    t_now = _finite(now)
    t_now = pts[-1][0] if t_now is None else t_now
    if t_now - pts[-1][0] > STALE_S:
        return out("unknown", why="no recent temperature reading")
    pts = [p for p in pts if t_now - WINDOW_S <= p[0] <= t_now]
    start = 0
    for i in range(1, len(pts)):
        if pts[i][0] - pts[i - 1][0] > MAX_GAP_S:
            start = i
    pts = pts[start:]
    if len(pts) < MIN_SAMPLES or pts[-1][0] - pts[0][0] < MIN_SPAN_S:
        return out(few, used=pts, why="too few temperature readings yet")
    rate = _slope_per_min(pts)
    limit = SETTLED_C_PER_MIN if previous == "warming" else WARMING_C_PER_MIN
    if rate >= limit:
        return out("warming", rate, pts)
    # a flat rate this soon after connecting is not "settled" (module docstring, 2026-12-15): the rate is kept
    return out(few if few == "just_connected" else "settled", rate, pts)


def notice(result: dict | None) -> str | None:
    """The words before a calibration step when :func:`assess` says ``"warming"`` or ``"just_connected"``, else
    None."""
    if not isinstance(result, dict):
        return None
    if result.get("state") == "just_connected":
        return ("The scanner was connected only a few minutes ago, so it is probably still warming up. For the best "
                f"calibration wait about {JUST_CONNECTED_WAIT_MIN} minutes, or carry on.")
    if result.get("state") != "warming" or result.get("rate_c_per_min") is None:
        return None
    rate = max(0.1, float(result["rate_c_per_min"]))  # "0.1 °C a minute" at the least: never "0.0"
    wait = int(result.get("wait_min") or WAIT_RANGE_MIN[0])
    return (f"The scanner is still warming up ({rate:.1f} °C a minute). A calibration made now may not fit once it is "
            f"warm: wait about {wait} minutes, or carry on.")
