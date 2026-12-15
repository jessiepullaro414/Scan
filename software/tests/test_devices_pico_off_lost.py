"""A lost "off" must let the firmware's watchdog switch the lasers off (safety review of laser focusing, 2026-12-14).

The firmware switches every emitter off 1.5 s after the last host line (any line). The host sends ``HB`` every
``heartbeat_s`` while it believes an emitter is lit, and believed what the last CONFIRMED EMIT set. So when an
``EMIT 0 0 0`` was lost on its way (or its reply), the host still believed the lasers lit and kept the watchdog fed
with heartbeats: the lasers could stay lit for as long as the app ran. Once an off has been requested, the host now
sends no more heartbeats until a later EMIT succeeds; its other lines (the idle line every 3 s, the clock re-sync
every 5 s) come too seldom to keep the watchdog fed.

The rig is test_devices_pico.py's ``SimPico`` (the real firmware behind an in-memory port).
"""
from __future__ import annotations

import threading
import time

import pytest

from test_devices_pico import SimPico, wait_until

from ohs.devices.pico import Pico, PicoParams


class LostOffSim(SimPico):
    """SimPico that loses the next host lines starting with ``EMIT 0 0 0`` (``lose`` of them), as a USB hiccup would."""

    def __init__(self) -> None:
        self.lose = 0
        super().__init__()

    def host_write(self, data: bytes) -> None:
        if self.lose and data.decode("ascii").startswith("EMIT 0 0 0"):
            self.lose -= 1
            return
        super().host_write(data)


def test_a_lost_off_is_left_to_the_watchdog_no_heartbeat_keeps_the_lasers_lit():
    s = LostOffSim()
    try:
        with Pico(PicoParams(heartbeat_s=0.2, timeout_s=0.3), transport=s.port) as pico:
            pico.set_emitters(40, 40, 0)
            time.sleep(1.8)
            assert s.duties()[:2] == [26214, 26214]  # heartbeats keep them lit past 1.5 s
            s.lose = 1
            with pytest.raises(TimeoutError):
                pico.all_off()  # the line never arrived: the lasers are still lit
            assert s.duties()[:2] == [26214, 26214]
            dt = wait_until(lambda: s.duties()[:2] == [0, 0], timeout=4.0)
            assert dt < 2.5  # the watchdog, 1.5 s after the last line
            hb = [ln for ln in s.received if ln == "HB"]
            n = len(hb)
            time.sleep(0.6)
            assert len([ln for ln in s.received if ln == "HB"]) == n  # no heartbeat after the off request
            pico.set_emitters(10, 0, 0)  # a later EMIT that succeeds: heartbeats again
            time.sleep(1.8)
            assert s.duties()[0] == 6553
    finally:
        s.close()


def test_a_lit_laser_keeps_its_heartbeat():
    s = LostOffSim()
    try:
        with Pico(PicoParams(heartbeat_s=0.2), transport=s.port) as pico:
            pico.set_emitters(30, 0, 0)
            time.sleep(3.0)  # twice the watchdog
            assert s.duties()[0] == 30 * 65535 // 100
            pico.all_off()
            assert s.duties()[:2] == [0, 0]
    finally:
        s.close()


class HeldEmitSim(LostOffSim):
    """Also holds the next lit EMIT line on its way (``hold``) until ``release`` is set; ``held`` tells it is held."""

    def __init__(self) -> None:
        self.hold = False
        self.held, self.release = threading.Event(), threading.Event()
        super().__init__()

    def host_write(self, data: bytes) -> None:
        text = data.decode("ascii")
        if self.hold and text.startswith("EMIT ") and not text.startswith("EMIT 0 0 0"):
            self.hold = False
            self.held.set()
            self.release.wait(5.0)
        super().host_write(data)


def test_an_off_requested_while_a_lit_emit_is_on_its_way_and_then_lost_still_stops_the_heartbeat():
    """Second review: thread B's lit EMIT is on its way; thread A asks for every laser off meanwhile; B's reply
    comes; A's off is lost. The host must not go on with heartbeats (B's success must not clear A's request)."""
    s = HeldEmitSim()
    try:
        with Pico(PicoParams(heartbeat_s=0.2, timeout_s=0.3), transport=s.port) as pico:
            s.hold, s.lose = True, 1
            b = threading.Thread(target=pico.set_emitters, args=(40, 40, 0))
            b.start()
            assert s.held.wait(5.0)
            errors: list = []

            def off():
                try:
                    pico.all_off()
                except TimeoutError as e:
                    errors.append(e)

            a = threading.Thread(target=off)
            a.start()
            time.sleep(0.3)  # A has asked for the off (and waits for B's command to finish)
            s.release.set()
            b.join(5.0)
            a.join(5.0)
            assert not a.is_alive() and not b.is_alive() and errors  # A's off was lost
            assert s.duties()[:2] == [26214, 26214]
            dt = wait_until(lambda: s.duties()[:2] == [0, 0], timeout=4.0)
            assert dt < 2.5  # the watchdog: no heartbeat kept them lit
    finally:
        s.close()
