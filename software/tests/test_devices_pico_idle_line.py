"""While connected, the PC client sends a line at least every 3 s, also when every emitter is off (X3b).

Firmware 1.4.0 lights every emitter on a trigger press when no program has talked to it for
``HOST_IDLE_US`` (10 s): the test light. A connected app must never be taken for absent, so
``ohs.devices.pico.Pico`` sends ``HB`` every ``IDLE_HEARTBEAT_S`` (3 s) while idle: more often than
those 10 s, less often than the firmware's 1.5 s watchdog, which must still catch a board lit behind the
app's back. ``SimPico`` (from
test_devices_pico.py) runs the REAL firmware state machine on the host's clock behind the real
``Pico`` class. Two tests shorten the firmware's 10 s to 5 s (and turn the 5 s clock re-sync off) so
that only the new idle line keeps the board in control; one runs the real numbers for 11 s.
"""
import threading
import time

import pytest

import ohs.devices.pico as pico_mod
from ohs.app.config import Config
from ohs.app.selftest import _SelfTest
from ohs.devices.pico import Pico, PicoParams
from test_devices_pico import FW, SimPico

FULL = 65535


class TimedSim(SimPico):
    """SimPico that also records when each host line arrived, and the highest duty any channel had."""

    def __init__(self) -> None:
        self.sent: list[tuple[float, str]] = []
        self.max_duty = 0
        super().__init__(channels=5)

    def host_write(self, data: bytes) -> None:
        t = time.perf_counter()
        super().host_write(data)
        for ln in data.decode("ascii").split("\n")[:-1]:
            self.sent.append((t, ln.strip()))

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self.lock:
                self.fw.process("")
                d = max((p.duty or 0) for p in self.pwms)
                if d > self.max_duty:
                    self.max_duty = d
            time.sleep(0.0003)


@pytest.fixture
def tsim():
    s = TimedSim()
    yield s
    s.close()


def press(sim, hold: float = 0.1) -> None:
    sim.button.level = 0
    time.sleep(hold)
    sim.button.level = 1
    time.sleep(0.1)


def test_an_idle_connection_sends_a_line_every_3_s(tsim):
    assert pico_mod.IDLE_HEARTBEAT_S == 3.0
    assert FW.WATCHDOG_US / 1e6 < pico_mod.IDLE_HEARTBEAT_S < FW.HOST_IDLE_US / 1e6  # the firmware's own numbers
    with Pico(PicoParams(resync_s=60.0), transport=tsim.port) as pico:
        assert pico.emitters == (0, 0, 0) and pico.alternating is None
        t0 = time.perf_counter()
        n0 = len(tsim.sent)
        time.sleep(7.0)
        t1 = time.perf_counter()
        idle = tsim.sent[n0:]
        assert [ln for _, ln in idle] and all(ln == "HB" for _, ln in idle), idle  # only HB, nothing else
        times = [t0] + [t for t, _ in idle] + [t1]
        assert max(b - a for a, b in zip(times, times[1:])) <= 3.0 + 0.3, times
        assert len(idle) <= 3  # about one every 3 s, not the 0.4 s heartbeat of lit emitters
        assert pico.last_error_line is None and pico.stats["errors"] == 0 and pico.stats["unparsed"] == 0
        assert pico.connected


def test_a_press_while_connected_and_idle_lights_nothing(tsim, monkeypatch):
    monkeypatch.setattr(FW, "HOST_IDLE_US", 5_000_000)  # the firmware's 10 s shortened, and no 5 s re-sync
    with Pico(PicoParams(resync_s=60.0), transport=tsim.port) as pico:
        time.sleep(6.5)
        press(tsim)
        time.sleep(0.1)
        events = [(e.kind, e.value) for e in pico.read_events()]
        assert events == [("button", "down"), ("button", "up")]  # the B lines reach the host
        assert tsim.duties() == [0] * 5 and tsim.max_duty == 0  # the board itself lit nothing
    assert not tsim.fw._test_on


def test_a_board_lit_behind_the_apps_back_still_goes_dark_between_idle_lines(tsim):
    """The board carried out an EMIT whose reply the host missed: the host believes everything is off and sends
    only idle lines. Those must come less often than the firmware's 1.5 s watchdog, so the board goes dark."""
    with Pico(PicoParams(resync_s=60.0), transport=tsim.port) as pico:
        n = len(tsim.sent)
        deadline = time.perf_counter() + 5.0
        while len(tsim.sent) == n and time.perf_counter() < deadline:  # right after an idle line
            time.sleep(0.002)
        assert tsim.sent[-1][1] == "HB"
        with tsim.lock:  # the EMIT took effect on the board; its reply never reached the host
            tsim.fw.last_rx = tsim.fw.now()
            tsim.fw.set_levels(50, 50, 50)
        t_lit = time.perf_counter()
        assert pico.emitters == (0, 0, 0) and tsim.duties()[0] > 0
        while tsim.duties()[0] and time.perf_counter() - t_lit < 6.0:
            time.sleep(0.005)
        assert tsim.duties() == [0] * 5, "still lit: the idle lines keep the watchdog from firing"
        assert time.perf_counter() - t_lit < 1.5 + 0.4  # dark by the watchdog, about 1.5 s after the last line
        n_dark = len(tsim.sent)
        time.sleep(4.0)
        assert tsim.duties() == [0] * 5  # and stays dark
        assert [ln for _, ln in tsim.sent[n_dark:]] and all(ln == "HB" for _, ln in tsim.sent[n_dark:])  # lines go on


@pytest.mark.slow
def test_a_press_after_11_s_connected_and_idle_lights_nothing_with_the_real_numbers(tsim):
    assert FW.HOST_IDLE_US == 10_000_000
    with Pico(PicoParams(), transport=tsim.port) as pico:
        time.sleep(11.0)
        press(tsim)
        time.sleep(0.1)
        assert [(e.kind, e.value) for e in pico.read_events()] == [("button", "down"), ("button", "up")]
        assert tsim.duties() == [0] * 5 and tsim.max_duty == 0


def test_the_self_test_trigger_window_never_sees_the_test_light(tsim, monkeypatch):
    monkeypatch.setattr(FW, "HOST_IDLE_US", 5_000_000)
    pico = Pico(PicoParams(resync_s=60.0), transport=tsim.port)
    asked = threading.Event()

    def echo(line: str) -> None:
        if line.startswith("Press and release the trigger"):
            asked.set()

    def presser() -> None:
        if asked.wait(15.0):
            time.sleep(6.0)  # late in the window: more than the (shortened) idle time after the last line
            press(tsim)

    th = threading.Thread(target=presser, daemon=True)
    th.start()
    t = _SelfTest(Config(), 7.0, 0.1, None, pico, False, echo)
    try:
        t.open_pico()
        t.trigger()
    finally:
        t.close()
    th.join(timeout=10.0)
    by = {c.name: c for c in t.checks}
    assert by["trigger"].status == "PASS", by["trigger"]
    assert tsim.max_duty == 0  # "during the self-test it never lights the lasers and dots"
