"""The warm-up notice before a calibration step (X4l).

Seen on the owner's scanner (2026-12-14): the cameras were calibrated minutes after connecting, while the scanner still
warmed (5 to 6 degC in its first 20 minutes), and the calibration did not fit it warm. When a camera, laser or check
step starts while the board's temperatures say the scanner is still warming up (``ohs.calib.warmup``), the step's start
says so in a warning notice, and starts all the same. The motion sensor step does not warn, nor a step on a settled
scanner or with too few readings.

The rig is test_server_trigger_aim.py's (``FakeCamera`` and ``SimPico``, the real firmware behind an in-memory port).
The temperatures of the last minutes are handed to the connection as the board's readings would have filled them; the
simulated board's own readings are kept out meanwhile, so nothing waits for minutes.
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("open3d")

from test_server_trigger_aim import _Rig, sim_rec  # noqa: E402, F401 - sim_rec: the rig's recording (a fixture)

WARMING = ("The scanner is still warming up (0.3 °C a minute). A calibration made now may not fit once it is warm: "
           "wait about 13 minutes, or carry on.")
JUST_CONNECTED = ("The scanner was connected only a few minutes ago, so it is probably still warming up. For the best "
                  "calibration wait about 15 minutes, or carry on.")


@pytest.fixture
def rig(tmp_path, sim_rec):  # noqa: F811
    r = _Rig(tmp_path / "r", sim_rec)
    yield r
    r.close()


def _temperatures(r: _Rig, rate_c_per_min: float, seconds: int = 360, connected_s: float = 3600.0) -> None:
    """The connection's temperatures: one a second for the last ``seconds``, rising ``rate_c_per_min``, on a connection
    made ``connected_s`` ago. The connection's own (bounded) list is refilled in place."""
    dev = r.st.devices
    dev._on_temperature = lambda event: None  # the simulated board's own readings stay out of the series
    now = time.monotonic()
    c = dev._conn
    c.temp_log.clear()
    c.temp_log.extend((now - seconds + k, 27.0 + rate_c_per_min * k / 60.0) for k in range(seconds + 1))
    c.opened_t = now - connected_s
    c.warm_state = None


def _age_state(r: _Rig, seconds: float) -> None:
    """Make the connection's kept warm-up state ``seconds`` older (the state is kept with its time)."""
    c = r.st.devices._conn
    if isinstance(c.warm_state, tuple):
        c.warm_state = (c.warm_state[0], c.warm_state[1] - seconds)


def _warming_notices(r: _Rig, since: int) -> list[str]:
    return [m for lv, m in r.told[since:] if "warming up" in m]


@pytest.mark.parametrize("kind", ["stereo", "lasers", "check"])
def test_a_step_started_while_the_scanner_warms_up_says_so_and_starts(rig, kind):
    _temperatures(rig, 0.3)
    n = len(rig.told)
    rig.st.calibration.start(kind)
    try:
        assert rig.st.calibration.active and rig.st.calibration.session.kind == kind  # a warning, never a refusal
        assert _warming_notices(rig, n) == [WARMING], rig.told[n:]
        assert [lv for lv, m in rig.told[n:] if m == WARMING] == ["warn"]
    finally:
        rig.st.calibration.cancel()


def test_no_notice_when_settled_with_too_few_readings_or_for_the_motion_sensor(rig):
    for rate, seconds, kind in ((0.01, 360, "stereo"), (0.3, 60, "stereo"), (0.3, 360, "imu")):
        _temperatures(rig, rate, seconds)
        n = len(rig.told)
        rig.st.calibration.start(kind)
        try:
            assert rig.st.calibration.active
            assert _warming_notices(rig, n) == [], (rate, seconds, kind, rig.told[n:])
        finally:
            rig.st.calibration.cancel()


def test_the_board_readings_fill_the_series(rig):
    """The board's own temperature events land in the connection's series (time, degC), newest last."""
    dev = rig.st.devices

    class Ev:
        kind, value, t_host = "temperature", "28.50", 0.0

    before = len(dev._conn.temp_log)
    dev._on_temperature(Ev())
    t, c = dev._conn.temp_log[-1]
    assert len(dev._conn.temp_log) == before + 1 and c == 28.5 and abs(t - time.monotonic()) < 5.0
    assert dev.warmup()["state"] in ("unknown", "just_connected", "settled", "warming")
    # the list is bounded: the last TEMP_LOG_N readings (15 minutes at the board's 1 Hz)
    from ohs.server.devices import TEMP_LOG_N

    assert dev._conn.temp_log.maxlen == TEMP_LOG_N == 900
    for _ in range(TEMP_LOG_N + 25):
        dev._on_temperature(Ev())
    assert len(dev._conn.temp_log) == TEMP_LOG_N


# --------------------------------------------------------------------------- review mends (2026-12-14)
def test_just_after_connecting_a_camera_step_says_the_scanner_is_probably_still_warming(rig):
    """Mend 1: minutes after connecting the readings are too few for a rate, which is when the owner calibrated."""
    _temperatures(rig, 0.0, seconds=40, connected_s=45.0)
    n = len(rig.told)
    rig.st.calibration.start("stereo")
    try:
        assert rig.st.calibration.active
        assert _warming_notices(rig, n) == [JUST_CONNECTED], rig.told[n:]
        assert [lv for lv, m in rig.told[n:] if m == JUST_CONNECTED] == ["warn"]
    finally:
        rig.st.calibration.cancel()


def test_a_stale_warm_up_state_is_not_carried_on(rig):
    """Mend 2: the hysteresis holds "warming" only for a state from the last WARM_STATE_MAX_AGE_S."""
    from ohs.server import devices as devices_mod

    max_age = getattr(devices_mod, "WARM_STATE_MAX_AGE_S", 120.0)
    dev = rig.st.devices
    _temperatures(rig, 0.3)
    assert dev.warmup()["state"] == "warming"
    _temperatures(rig, 0.07)  # between the two limits
    rig.st.devices._conn.warm_state = None
    assert dev.warmup()["state"] == "settled"  # no state kept: the warming limit applies
    _temperatures(rig, 0.3)
    dev.warmup()
    kept = dev._conn.warm_state
    c = dev._conn
    c.temp_log.clear()
    now = time.monotonic()
    c.temp_log.extend((now - 360 + k, 27.0 + 0.07 * k / 60.0) for k in range(361))
    assert dev.warmup()["state"] == "warming"  # a fresh "warming" holds it (the hysteresis)
    c.warm_state = kept
    _age_state(rig, max_age + 10.0)
    assert dev.warmup()["state"] == "settled"  # an old one does not


def test_no_warm_up_without_the_real_camera_and_board(tmp_path, sim_rec):  # noqa: F811
    """Mend 3: a replayed recording (and the simulator, by the same rule) or a camera without the control board never
    gives a warm-up notice: warmup() is None."""
    r = _Rig(tmp_path / "replay", sim_rec)
    try:
        r.st.connect("replay", str(sim_rec))
        assert r.st.devices.source == "replay"
        _temperatures(r, 0.3)
        assert r.st.devices.warmup() is None
    finally:
        r.close()
    r = _Rig(tmp_path / "nopico", sim_rec, pico=False)
    try:
        assert r.st.devices.source == "camera" and not r.st.devices.has_pico
        _temperatures(r, 0.3)
        assert r.st.devices.warmup() is None
    finally:
        r.close()


def test_a_broken_warm_up_reading_never_stops_a_step_from_starting(rig):
    """Mend 6: whatever goes wrong in the warm-up notice (here a reading that cannot be put into words), the step
    starts and no notice is given."""
    rig.st.devices.warmup = lambda: {"state": "warming", "rate_c_per_min": "not a number", "wait_min": 5}
    n = len(rig.told)
    rig.st.calibration.start("stereo")
    try:
        assert rig.st.calibration.active and _warming_notices(rig, n) == []
    finally:
        rig.st.calibration.cancel()


def test_no_connection_and_a_reconnect_start_empty(rig):
    dev = rig.st.devices
    _temperatures(rig, 0.3)
    assert dev.warmup()["state"] == "warming" and dev._conn.warm_state is not None
    old = dev._conn
    rig.st.disconnect()
    assert dev.warmup() is None
    rig.connect()
    assert dev._conn is not old and dev._conn.warm_state is None
    assert len(dev._conn.temp_log) < 60  # only what the board sent since: nothing of the old connection's
