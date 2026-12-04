"""Self-test wiring hints name the physical pin, so they hold on both boards (review F5).

The Waveshare ESP32-S3-Pico uses the same physical pins as the Raspberry Pi Pico (firmware/main.py
``PINS``; docs/BUILD.md: GP4 is pin 6, GP5 pin 7, GP15 pin 20), but other GPIO numbers: on the
ESP32 GPIO15 is the motion sensor's SDA, so "GP15" alone would send the trigger onto the wrong pin.
"""
from __future__ import annotations

from ohs.app.config import Config
from ohs.app.selftest import _SelfTest
from ohs.server.selftest import fix_for


def test_server_hints_name_the_physical_pin_first():
    trig = fix_for("trigger", "WARN", "no press within 2 s")
    assert "pin 20" in trig and "GP15 on a Pico" in trig, trig
    assert trig.index("pin 20") < trig.index("GP15")
    imu = fix_for("imu", "FAIL", "no motion sensor (IMU) found by the firmware (check the wiring)")
    assert "pin 6" in imu and "pin 7" in imu and "GP4" in imu and "GP5" in imu, imu
    assert imu.index("pin 6") < imu.index("GP4")


class _NoImuPico:
    def open(self) -> dict:
        return {"firmware": "ohs-fw", "version": "1.3.0", "imu": "NONE", "port": "COM9"}

    def read_events(self) -> list:
        return []


def test_cli_selftest_hints_name_the_physical_pin_first():
    t = _SelfTest(Config(), 0.2, 0.1, None, _NoImuPico(), False, lambda _line: None)
    t.open_pico()
    t.trigger()
    by = {c.name: c for c in t.checks}
    imu, trig = by["imu"].detail, by["trigger"].detail
    assert "pin 6" in imu and "pin 7" in imu and "GP4 on a Pico" in imu, imu
    assert imu.index("pin 6") < imu.index("GP4")
    assert "pin 20" in trig and "GP15 on a Pico" in trig, trig
    assert trig.index("pin 20") < trig.index("GP15")
