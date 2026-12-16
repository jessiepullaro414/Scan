"""While a step lights the lasers itself, nothing else may light one it left off.

1. The Lasers step lights one laser at a time (and every laser off between them), as ``Pico.lit_only`` records. A
   brightness set by hand then (the Device page's sliders, ``Studio.set_emitters``) changes the level only: the
   lasers the step left off stay off.
2. A trigger press and a cancel of laser focusing together: a press the step was already handling lights nothing
   after the cancel; a press that comes after the cancel is an idle press, and its aim light is not the step's (it is
   the answer to that press, and the cancel does not switch it off).

The rig is test_server_calib_focus.py's: a real Studio, the real firmware behind an in-memory port (no real board).
"""
from __future__ import annotations

import threading

import pytest

pytest.importorskip("open3d")

from test_server_calib_focus import PWM, all_off, lit_lasers, rig_factory, wait_found  # noqa: E402, F401
from test_server_trigger_aim import sim_rec  # noqa: E402, F401 - sim_rec: the rig's recording (a fixture)

LEVELS = (40.0, 40.0, 0.0)


# --------------------------------------------------------------------------- 1. sliders while a step has the lasers
def test_a_brightness_set_by_hand_lights_no_laser_the_step_left_off(rig_factory):  # noqa: F811 - the fixture, imported above
    r = rig_factory()
    dev = r.st.devices
    assert dev.emitters_to(LEVELS, only=("h",))  # the step lights the horizontal laser alone (as its burst does)
    assert r.cam.lit_now() == (PWM["horizontal"],)
    r.st.set_emitters({"vertical": 30.0, "horizontal": 50.0})
    assert r.cam.lit_now() == (PWM["horizontal"],), r.emits()[-1]
    assert r.st.devices.emitter_levels()["horizontal"] == pytest.approx(50.0)  # the level itself is taken
    assert dev.emitters_to(LEVELS, only=())  # the step's dark frame: every laser off
    r.st.set_emitters({"horizontal": 60.0})
    assert r.cam.lit_now() == (), r.emits()[-1]


def test_with_every_laser_lit_a_brightness_set_by_hand_lights_them_all_as_before(rig_factory):  # noqa: F811 - the fixture, imported above
    r = rig_factory()
    assert r.st.devices.emitters_to(LEVELS)
    r.st.set_emitters({"vertical": 30.0})
    assert sorted(r.cam.lit_now()) == sorted(PWM.values())
    r.st.devices.emitters_off()
    r.st.set_emitters({"vertical": 30.0, "horizontal": 30.0})  # off before: the sliders light them, as before
    assert sorted(r.cam.lit_now()) == sorted(PWM.values())


# --------------------------------------------------------------------------- 2. a press and a cancel together
class _SeenLock:
    """``Studio._lock`` itself, telling the test when the thread named ``who`` starts waiting for it."""

    def __init__(self, inner, who: str) -> None:
        self.inner, self.who, self.waiting = inner, who, threading.Event()

    def acquire(self, *a, **k):
        if threading.current_thread().name == self.who:
            self.waiting.set()
        return self.inner.acquire(*a, **k)

    def release(self) -> None:
        self.inner.release()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


def test_a_press_the_step_was_handling_when_it_was_cancelled_lights_nothing(rig_factory):  # noqa: F811 - the fixture, imported above
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    lock = _SeenLock(r.st._lock, "press")
    r.st._lock = lock
    th = threading.Thread(target=lambda: r.st._handle_trigger("short"), name="press")
    with lock.inner:  # the press has been taken as the step's (focus_next) and waits for the lock held here
        th.start()
        assert lock.waiting.wait(20), "the press never reached the step"
        r.cal.cancel()
        assert not r.cal.active and all_off(r)
    th.join(timeout=20)
    assert not th.is_alive()
    # the step was over by the time the press got the lock: it says so (its 409 as a notice) and lights nothing
    assert any("Laser focusing is not running" in m for _, m in r.told), r.told
    assert not r.cal.active and all_off(r) and r.st._aim is None, r.emits()[-3:]


def test_a_press_after_the_cancel_is_an_idle_press_and_its_aim_light_is_not_the_steps(rig_factory):  # noqa: F811 - the fixture, imported above
    """What test_server_calib_focus's hammer test saw now and then: its presses go on for 0.5 s after the cancel."""
    r = rig_factory()
    r.cal.start("focus")
    wait_found(r, "vertical", 1)
    r.cal.cancel()
    assert all_off(r)
    r.st._handle_trigger("short")  # the scanner is idle: the aim light (test_server_trigger_aim.py)
    assert r.st._aim is not None and lit_lasers(r.emits()[-1])[0] == 4
    r.cal.cancel()  # no step to cancel: the aim light stays, the answer to the press
    assert not r.cal.active and not all_off(r)
    r.st._handle_trigger("long")  # a long press switches it off
    assert all_off(r) and r.st._aim is None
