"""Firmware 1.4.0, the test light: with no program talking to the board, a trigger press lights every
laser and the dots (firmware/main.py, ``Firmware``), so a builder can check the scanner before any software.

Same fakes and simulated clock as test_firmware.py (imported from there, no hardware). Class 3R lasers:
most of these tests are about the light NOT coming on, and going off, when it must.
"""
import struct

import pytest

from test_firmware import MASK30, FakeLsmBus, FakePin, FakePWM, LogPWM, Out, SimClock, fw, lsm, make_fw, mp_ticks_diff

FULL = 65535  # TEST_LEVEL = 100 % as a duty
HOST_IDLE = 10_000_000
TIMEOUT = 120_000_000


def board(channels: int = 3, pin_level: int = 1, clock=None, log: bool = False):
    clock = clock or SimClock(1_000_000)
    pwms = [LogPWM(clock) if log else FakePWM() for _ in range(channels)]
    pin = FakePin(pin_level)
    f, out, clock, pwms = make_fw(clock=clock, button=pin, pwms=pwms)
    return f, out, clock, pwms, pin


def run_for(f, clock, us: int, step: int = 1000) -> None:
    for _ in range(us // step):
        clock.advance(step)
        f.process("")


def press(f, clock, pin, hold: int = 30_000) -> int:
    """Press and keep it held ``hold`` us (debounced after 20 ms). Returns the time stamp the B line carries."""
    pin.level = 0
    t_edge = clock.t + 1000
    run_for(f, clock, hold)
    return t_edge


def release(f, clock, pin, hold: int = 30_000) -> int:
    pin.level = 1
    t_edge = clock.t + 1000
    run_for(f, clock, hold)
    return t_edge


def duties(pwms) -> list:
    return [p.duty for p in pwms]


def test_version_and_constants():
    assert fw.FW_VERSION == "1.4.0"
    assert fw.HOST_IDLE_US == HOST_IDLE and fw.TEST_TIMEOUT_US == TIMEOUT and fw.TEST_LEVEL == 100


@pytest.mark.parametrize("channels", [3, 5])
def test_a_press_with_no_program_lights_everything_and_the_next_press_turns_it_off(channels):
    f, out, clock, pwms, pin = board(channels)
    assert duties(pwms) == [0] * channels
    t1 = press(f, clock, pin)
    assert duties(pwms) == [FULL] * channels  # every laser channel and the dots, the second lasers too
    t2 = release(f, clock, pin)
    assert duties(pwms) == [FULL] * channels  # a release changes nothing
    t3 = press(f, clock, pin)
    assert duties(pwms) == [0] * channels
    t4 = release(f, clock, pin)
    assert duties(pwms) == [0] * channels and not f.emitters_on()
    assert out.take() == ["B %d 1" % t1, "B %d 0" % t2, "B %d 1" % t3, "B %d 0" % t4]  # B lines as before, nothing else


def test_power_up_with_the_trigger_held_lights_nothing():
    f, out, clock, pwms, pin = board(5, pin_level=0)  # held down at power-up
    run_for(f, clock, 500_000)
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    assert duties(pwms) == [0] * 5
    out.take()
    press(f, clock, pin)  # the first press edge seen after start-up
    assert duties(pwms) == [FULL] * 5


def test_contact_bounce_does_not_toggle():
    f, out, clock, pwms, pin = board()
    for level, dur in ((0, 5000), (1, 3000), (0, 4000), (1, 2000), (0, 15_000), (1, 5000)):  # never 20 ms stable
        pin.level = level
        run_for(f, clock, dur)
    assert duties(pwms) == [0, 0, 0] and out.take() == []
    for level, dur in ((0, 3000), (1, 2000), (0, 40_000)):  # a bouncy press that settles: ONE toggle
        pin.level = level
        run_for(f, clock, dur)
    assert duties(pwms) == [FULL] * 3
    for level, dur in ((1, 3000), (0, 2000), (1, 4000), (0, 3000), (1, 40_000)):  # a bouncy release: no toggle
        pin.level = level
        run_for(f, clock, dur)
    assert duties(pwms) == [FULL] * 3
    assert [ln.split()[2] for ln in out.take()] == ["1", "0"]


def test_the_light_goes_off_by_itself_after_120_s_and_the_watchdog_leaves_it_alone():
    f, out, clock, pwms, pin = board(5)
    press(f, clock, pin)
    t_on = clock.t  # the debounce ended (and the light came on) within the last 10 ms
    release(f, clock, pin)
    out.take()
    run_for(f, clock, TIMEOUT - 200_000 - (clock.t - t_on), step=100_000)  # far past the 1.5 s watchdog
    assert duties(pwms) == [FULL] * 5
    run_for(f, clock, 300_000, step=1000)
    assert duties(pwms) == [0] * 5 and not f.emitters_on()
    assert out.take() == []  # no watchdog line: no program is there to read it
    press(f, clock, pin)  # and it can be lit again
    assert duties(pwms) == [FULL] * 5


@pytest.mark.parametrize("line, reply", [
    ("HELLO", "OK HELLO ohs-fw %s imu=NONE" % fw.FW_VERSION),
    ("EMIT 20 0 0", "OK EMIT 20 0 0"),
    ("FOO bad", "E unknown FOO"),
    ("X" * 100, "E line too long"),
    ("ALT 20000000 5000 5000", None),
])
def test_any_host_line_turns_the_light_off_before_it_is_handled(line, reply):
    f, out, clock, pwms, pin = board(5, log=True)
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5
    out.take()
    for p in pwms:
        p.writes.clear()
    f.feed(line + "\n")
    lines = out.take()
    if reply is not None:
        assert lines == [reply]
    else:
        assert lines[0].startswith("OK ALT ")
    for p in pwms:  # every channel was written 0 first, before the command did anything
        assert p.writes and p.writes[0][1] == 0, p.writes
        assert all(d < FULL for _, d in p.writes)
    if line.startswith("EMIT"):
        assert duties(pwms) == [20 * 65535 // 100, 0, 0, 20 * 65535 // 100, 0]
        run_for(f, clock, 1_600_000, step=10_000)  # the program's levels: the 1.5 s watchdog as before
        assert duties(pwms) == [0] * 5 and out.take() == ["L emitters-off watchdog"]
    elif not line.startswith("ALT"):
        assert duties(pwms) == [0] * 5 and not f.emitters_on()


def test_a_press_within_10_s_of_the_last_host_line_lights_nothing():
    f, out, clock, pwms, pin = board(5)
    f.feed("HELLO\n")
    t_line = clock.t
    out.take()
    press(f, clock, pin)  # a program is in control: the program decides
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    run_for(f, clock, HOST_IDLE - 100_000 - (clock.t - t_line), step=10_000)
    t_press = press(f, clock, pin)  # its debounce ends just under 10 s after the line
    assert clock.t - t_line < HOST_IDLE
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    lines = out.take()
    assert len(lines) == 4 and all(ln.startswith("B ") for ln in lines) and "B %d 1" % t_press in lines
    run_for(f, clock, 100_000)
    assert clock.t - t_line >= HOST_IDLE  # 10 s after the last line the board is on its own
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5


def test_a_program_that_crashes_with_its_levels_on():
    f, out, clock, pwms, pin = board(5)
    f.feed("EMIT 50 50 50\n")
    t_line = clock.t
    out.take()
    run_for(f, clock, 1_600_000, step=10_000)
    assert duties(pwms) == [0] * 5 and out.take() == ["L emitters-off watchdog"]  # watchdog as before
    press(f, clock, pin)  # 1.6 s after the last line: still the program's
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    run_for(f, clock, HOST_IDLE - (clock.t - t_line), step=10_000)
    assert duties(pwms) == [0] * 5  # on its own now, everything still off
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5


def test_a_press_on_its_own_with_outputs_still_on_never_lights_more():
    """Cannot normally happen (the watchdog clears a program's levels after 1.5 s): a press must not make it worse."""
    f, out, clock, pwms, pin = board(5, log=True)
    f.set_levels(10, 0, 0)  # levels on, no host line ever: as if the watchdog had not run yet
    press(f, clock, pin, hold=25_000)
    assert all(d < FULL for p in pwms for _, d in p.writes)
    f2, out2, clock2, pwms2, pin2 = board(5, log=True)
    f2.set_levels(10, 10, 10)
    f2.alt_start(20_000_000, 5000, 5000)  # switching in turn, no host line ever
    press(f2, clock2, pin2, hold=25_000)
    assert all(d < FULL for p in pwms2 for _, d in p.writes)


def test_the_clock_wrapping_changes_nothing():
    true = [MASK30 - 50_000]  # the device ticks wrap right after the press, and many times during the 120 s
    clk = fw.UnwrappedClock(lambda: true[0] & MASK30, mp_ticks_diff, start_us=1 << 33)

    class Clock:
        t = 0

        def __call__(self):
            return clk()

        def advance(self, dt):
            true[0] += int(dt)

    clock = Clock()
    f, out, clock, pwms, pin = board(5, clock=clock)
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5
    release(f, clock, pin)
    for _ in range(1190):  # 119 s more
        clock.advance(100_000)
        f.process("")
    assert duties(pwms) == [FULL] * 5
    for _ in range(20):
        clock.advance(100_000)
        f.process("")
    assert duties(pwms) == [0] * 5
    f.feed("HB\n")  # in control for 10 s across further wraps
    for _ in range(99):
        clock.advance(100_000)
        f.process("")
    press(f, clock, pin)
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    for _ in range(10):
        clock.advance(100_000)
        f.process("")
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5


def _session_in_control(with_press: bool) -> tuple[list[str], list[str], list[str]]:
    """A program in control: the IMU streams and the emitters switch in turn; a press (or none) halfway."""
    clock = SimClock(5_000_000)
    pwms = [LogPWM(clock) for _ in range(5)]
    pin = FakePin(1)
    bus = FakeLsmBus(clock)
    bus.regs[0x20:0x22] = struct.pack("<h", 1600)
    out = Out()
    f = fw.Firmware(pwms, pin, lsm.LSM6DSOX(bus), clock, out)
    f.feed("HELLO\nEMIT 30 40 50 60 70\nIMU 416\nALT 16666667 4000 4000\n")
    next_hb = clock.t + 500_000
    t_end = clock.t + 2_500_000
    while clock.t < t_end:
        clock.advance(50)
        if clock.t >= next_hb:
            f.feed("HB\n")
            next_hb = clock.t + 500_000
        if with_press and 6_000_000 <= clock.t < 6_400_000:
            pin.level = 0
        else:
            pin.level = 1
        f.process("")
    f.feed("STATUS\n")
    lines = [ln for ln in out.lines if not ln.startswith("B ")]
    writes = ["%d %d %d" % (i, t, d) for i, p in enumerate(pwms) for t, d in p.writes]
    return lines, writes, [ln for ln in out.lines if ln.startswith("B ")]


def test_with_a_program_in_control_a_press_changes_nothing_but_the_b_lines():
    lines0, writes0, b0 = _session_in_control(False)
    lines1, writes1, b1 = _session_in_control(True)
    assert b0 == [] and [ln.split()[2] for ln in b1] == ["1", "0"]
    assert sum(ln.startswith("I ") for ln in lines1) > 500
    assert lines1 == lines0 and writes1 == writes0  # IMU stream, switching and STATUS byte for byte
    assert all(d < FULL for w in writes1 for d in [int(w.split()[2])])


def test_a_line_every_5_s_keeps_the_test_light_away():
    """Every version of the app re-syncs the clock (TIME) every 5 s while connected: then a press never lights."""
    f, out, clock, pwms, pin = board(5)
    f.feed("HELLO\n")
    out.take()
    for k in range(12):  # a minute, pressing at every point of the 5 s gaps
        for _ in range(5):
            press(f, clock, pin, hold=40_000)
            release(f, clock, pin, hold=40_000)
            run_for(f, clock, 920_000, step=10_000)
            assert duties(pwms) == [0] * 5, k
        f.feed("TIME\n")
    assert all(ln.startswith(("B ", "T ")) for ln in out.take())


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
def test_a_bare_line_end_switches_the_light_off_without_a_reply(ending):
    """An empty line from a program counts for the test light only: off, and a program is here for 10 s. It is
    not dispatched, not answered, and does not feed the 1.5 s watchdog."""
    f, out, clock, pwms, pin = board(5, log=True)
    press(f, clock, pin)
    release(f, clock, pin)
    assert duties(pwms) == [FULL] * 5
    out.take()
    for p in pwms:
        p.writes.clear()
    last_rx = f.last_rx
    f.feed(ending)
    assert duties(pwms) == [0] * 5 and not f.emitters_on()
    assert [[d for _, d in p.writes] for p in pwms] == [[0]] * 5  # one switch-off
    assert out.take() == [] and f.last_rx == last_rx  # no reply, the watchdog not fed
    run_for(f, clock, HOST_IDLE - 200_000, step=10_000)
    press(f, clock, pin)  # within 10 s of the line end: a program is here
    assert duties(pwms) == [0] * 5
    release(f, clock, pin)
    run_for(f, clock, 300_000, step=10_000)
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5


def test_a_partial_line_leaves_the_light_on_and_the_120_s_limit_still_ends_it():
    f, out, clock, pwms, pin = board(5)
    press(f, clock, pin)
    release(f, clock, pin)
    f.feed("HEL")  # no line end yet
    assert duties(pwms) == [FULL] * 5
    run_for(f, clock, TIMEOUT - 200_000, step=100_000)
    assert duties(pwms) == [FULL] * 5
    run_for(f, clock, 300_000)
    assert duties(pwms) == [0] * 5


def test_binary_garbage_with_a_line_end_switches_the_light_off():
    f, out, clock, pwms, pin = board(5)
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5
    f.feed("\x00\xff\x07\x1b[2J\x7f\n")
    assert duties(pwms) == [0] * 5 and not f._test_on


def test_no_button_never_lights():
    clock = SimClock(1_000_000)
    pwms = [FakePWM() for _ in range(5)]
    f = fw.Firmware(pwms, None, None, clock, Out())
    run_for(f, clock, 2_000_000, step=1000)
    assert duties(pwms) == [0] * 5 and not f._test_on


def test_an_exception_in_step_while_lit_ends_with_everything_off():
    class FlakyPin(FakePin):
        broken = False

        def value(self, v=None):
            if self.broken:
                raise RuntimeError("gpio")
            return super().value(v)

    clock = SimClock(1_000_000)
    pwms = [FakePWM() for _ in range(5)]
    pin = FlakyPin(1)
    out = Out()
    f = fw.Firmware(pwms, pin, None, clock, out)
    press(f, clock, pin)
    assert duties(pwms) == [FULL] * 5
    out.take()
    pin.broken = True
    assert f.process("") is False
    assert duties(pwms) == [0] * 5 and not f._test_on and not f.emitters_on()
    lines = out.take()
    assert lines[0].startswith("E internal RuntimeError") and lines[1] == "L emitters-off exception"


def test_fault_while_lit_ends_with_everything_off():
    f, out, clock, pwms, pin = board(5)
    press(f, clock, pin)
    out.take()
    f.fault("test", RuntimeError("boom"))
    assert duties(pwms) == [0] * 5 and not f._test_on
    assert out.take() == ["E test RuntimeError: boom", "L emitters-off exception"]
