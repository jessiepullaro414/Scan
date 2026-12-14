"""The board link must survive a busy app (2026-12-13).

With busy Python threads in the same process, every ctypes call of pyserial's ``read()`` gives up the
interpreter lock and waits whole Windows timer ticks to get it back: the reader fell behind the IMU
stream, replies came late, the driver's receive queue filled and the host's write timed out. So:

* the reader only calls ``read()`` with bytes waiting, with exactly that count, and otherwise waits
  about 2 ms (no spinning, stops promptly);
* a transport without ``in_waiting`` behaves as before (``read(1)``, blocking in the transport);
* while ``Pico`` holds a real (pyserial) port open, the process runs with a 1 ms Windows timer and a
  1 ms switch interval, counted over open boards and undone on close, a failed open or a lost link;
* the real port is asked for a 64 KiB receive queue (a refusal is ignored).

No real port is ever opened: ``serial.Serial`` is replaced by stand-ins, ``winmm`` by a recorder.
"""
import sys
import threading
import time

import pytest
import serial

import ohs.devices.pico as pico_mod
from ohs.devices.pico import Pico, PicoParams
from test_devices_pico import SimPico


# --------------------------------------------------------------------------- the reader
class StrictPort:
    """``in_waiting`` is what ``read()`` returns at once; a ``read()`` with nothing waiting, or with a
    count other than the one ``in_waiting`` last reported, is noted as a fault (and returns at once)."""

    timeout = 0.05

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buf = bytearray()
        self.looks = 0
        self.last_waiting = 0
        self.reads: list[int] = []
        self.faults: list[str] = []

    def push(self, data: bytes) -> None:
        with self._lock:
            self._buf += data

    @property
    def in_waiting(self) -> int:
        with self._lock:
            self.looks += 1
            self.last_waiting = len(self._buf)
            return self.last_waiting

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            self.reads.append(size)
            if not self._buf:
                self.faults.append(f"read({size}) with nothing waiting")
                return b""
            if size != self.last_waiting:
                self.faults.append(f"read({size}) while {self.last_waiting} were waiting")
            out = bytes(self._buf[:size])
            del self._buf[:size]
            return out

    def write(self, data: bytes) -> int:
        return len(data)

    def close(self) -> None:
        pass


class PlainPort:
    """No ``in_waiting``: ``read(n)`` blocks up to its timeout, as before."""

    timeout = 0.05

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._buf = bytearray()
        self.reads: list[int] = []

    def push(self, data: bytes) -> None:
        with self._cond:
            self._buf += data
            self._cond.notify_all()

    def read(self, size: int = 1) -> bytes:
        with self._cond:
            self.reads.append(size)
            if not self._buf:
                self._cond.wait(self.timeout)
            out = bytes(self._buf[:size])
            del self._buf[:size]
            return out

    def write(self, data: bytes) -> int:
        return len(data)

    def close(self) -> None:
        pass


def _start_reader(port):
    """The real ``Pico._read_loop`` on ``port``; returns (pico, thread, the lines it dispatched)."""
    pico = Pico(PicoParams(), transport=port)
    got: list[str] = []
    pico._dispatch = lambda line, t_rx: got.append(line)
    pico._connected = True
    th = threading.Thread(target=pico._read_loop, name="test-reader", daemon=True)
    th.start()
    return pico, th, got


def _wait(cond, timeout: float = 2.0) -> None:
    t0 = time.perf_counter()
    while not cond():
        assert time.perf_counter() - t0 < timeout, "condition not reached"
        time.sleep(0.005)


def test_reader_reads_only_what_is_waiting_and_lines_arrive_whole():
    port = StrictPort()
    pico, th, got = _start_reader(port)
    try:
        for piece in (b"B 1", b"00 1\r\nB 2", b"00 0\r", b"\nC 300 2950\r\n"):
            time.sleep(0.02)
            port.push(piece)
        _wait(lambda: len(got) == 3)
        assert got == ["B 100 1", "B 200 0", "C 300 2950"]
        assert port.faults == []
        assert port.reads and all(n > 0 for n in port.reads)
    finally:
        pico._stop.set()
        th.join(timeout=1.0)


def test_reader_does_not_spin_and_stops_promptly_with_nothing_waiting():
    port = StrictPort()
    pico, th, got = _start_reader(port)
    try:
        time.sleep(0.2)
        looks = port.looks
    finally:
        t0 = time.perf_counter()
        pico._stop.set()
        th.join(timeout=1.0)
        stop_s = time.perf_counter() - t0
    assert port.faults == [] and port.reads == []
    assert 5 <= looks < 400, looks  # ~2 ms apart: about 100; a busy loop would be tens of thousands
    assert not th.is_alive() and stop_s < 0.1, stop_s
    assert pico.connected  # nothing went wrong


def test_transport_without_in_waiting_behaves_as_before():
    port = PlainPort()
    pico, th, got = _start_reader(port)
    try:
        time.sleep(0.03)
        port.push(b"B 5 1\r\nB 6")
        time.sleep(0.03)
        port.push(b" 0\r\n")
        _wait(lambda: len(got) == 2)
        assert got == ["B 5 1", "B 6 0"]
        assert set(port.reads) == {1}  # one byte at a time, blocking in the transport, as before
    finally:
        pico._stop.set()
        th.join(timeout=1.0)
    assert not th.is_alive()


class LateTimeSim(SimPico):
    """Every TIME reply reaches the host 3 ms after the request (a slow USB answer), not within the write:
    later than the reader's wake-up on the send, so only looking again at once takes it in time."""

    def _device_write(self, s: str) -> None:
        self.port.push(s.replace("\n", "\r\n").encode("ascii"), 0.003 if s.startswith("T ") else 0.0)


def test_a_due_reply_is_taken_at_once_not_after_a_poll(monkeypatch):
    """The clock sync pairs a reply's reception time with its send time: while a reply is due the reader
    must look without pausing. With a 20 ms pause a reply that comes 3 ms after the send would be taken
    about 20 ms late; looking at once takes it at about 3 ms."""
    monkeypatch.setattr(pico_mod, "_IDLE_POLL_S", 0.02)
    s = LateTimeSim()
    try:
        with Pico(PicoParams(), transport=s.port) as pico:
            rtts = [pico.sync_clock(8)[1] for _ in range(3)]
    finally:
        s.close()
    assert min(rtts) < 10e-3, rtts


def _looks_over(port: StrictPort, seconds: float) -> int:
    n0 = port.looks
    time.sleep(seconds)
    return port.looks - n0


def test_look_at_once_ends_about_20_ms_after_the_send_and_not_for_a_stale_command():
    port = StrictPort()  # never answers
    pico, th, got = _start_reader(port)
    try:
        time.sleep(0.02)
        pico._t_tx = time.perf_counter()
        pico._pending = ("T ", "TIME")  # a command was just sent; its reply is due
        pico._kick.set()
        time.sleep(0.05)  # past the 20 ms of looking at once
        later = _looks_over(port, 0.25)
        assert later < 400, later  # back to ~2 ms looks; a busy loop would be tens of thousands
        pico._t_tx = time.perf_counter() - 1.0  # a stale command, still pending
        pico._kick.set()
        stale = _looks_over(port, 0.25)
        assert stale < 400, stale
        pico._t_tx = time.perf_counter()  # recent, but already answered (the reply waits in the queue)
        pico._replies.put(("T 1", 0.0))
        pico._kick.set()
        answered = _looks_over(port, 0.25)
        assert answered < 400, answered
        assert port.faults == []
    finally:
        pico._stop.set()
        pico._kick.set()
        th.join(timeout=1.0)


def test_a_sent_line_wakes_the_idle_reader_early(monkeypatch):
    monkeypatch.setattr(pico_mod, "_IDLE_POLL_S", 5.0)  # without the wake-up the reader would sleep 5 s
    port = StrictPort()
    pico, th, got = _start_reader(port)
    try:
        time.sleep(0.05)  # the reader is in its long pause now
        port.push(b"B 7 1\r\n")
        t0 = time.perf_counter()
        pico._send("HB")
        _wait(lambda: got == ["B 7 1"], timeout=1.0)
        assert time.perf_counter() - t0 < 0.5
    finally:
        pico._stop.set()
        pico._kick.set()
        th.join(timeout=1.0)
    assert not th.is_alive()


# --------------------------------------------------------------------------- finer timing for a real port
class FakeWinmm:
    def __init__(self, fail: bool = False, ret: int = 0) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail = fail
        self.ret = ret

    def timeBeginPeriod(self, ms: int) -> int:  # noqa: N802 (the Windows name)
        self.calls.append(("begin", ms))
        if self.fail:
            raise OSError("timeBeginPeriod refused")
        return self.ret

    def timeEndPeriod(self, ms: int) -> int:  # noqa: N802
        self.calls.append(("end", ms))
        if self.fail:
            raise OSError("timeEndPeriod refused")
        return 0


class FakeKernel32:
    """Records ``SetProcessInformation(process, class, &PROCESS_POWER_THROTTLING_STATE, size)``."""

    HANDLE = -1  # what GetCurrentProcess() returns: a pseudo handle

    def __init__(self, ret: int = 1, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self.ret = ret
        self.fail = fail

    def GetCurrentProcess(self):  # noqa: N802
        return self.HANDLE

    def SetProcessInformation(self, process, info_class, info, size):  # noqa: N802
        st = getattr(info, "_obj", info)  # a ctypes.byref(...) of the structure
        self.calls.append((process, info_class, st.Version, st.ControlMask, st.StateMask, size))
        if self.fail:
            raise OSError("SetProcessInformation refused")
        return self.ret


ASK = (FakeKernel32.HANDLE, 4, 1, 0x4, 0, 12)  # ProcessPowerThrottling: IGNORE_TIMER_RESOLUTION off
HAND_BACK = (FakeKernel32.HANDLE, 4, 1, 0, 0, 12)  # back to the system's choice


class Wrapped:
    """A stand-in for ``serial.Serial``: the simulator's port, plus ``set_buffer_size`` when asked for."""

    def __init__(self, inner, *, buffer: str | None = None) -> None:
        self._inner = inner
        self.buffer_calls: list[dict] = []
        if buffer == "ok":
            self.set_buffer_size = lambda **kw: self.buffer_calls.append(kw)
        elif buffer == "refuse":
            def refuse(**kw):
                self.buffer_calls.append(kw)
                raise serial.SerialException("SetupComm failed")
            self.set_buffer_size = refuse

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.fixture
def winmm(monkeypatch):
    keep = sys.getswitchinterval()
    fake = FakeWinmm()
    fake.k32 = FakeKernel32()
    monkeypatch.setattr(pico_mod, "_FINE_TIMING", pico_mod._FineTiming(winmm=fake, kernel32=fake.k32))
    yield fake
    sys.setswitchinterval(keep)


@pytest.fixture
def sims():
    made: list[SimPico] = []

    def make() -> SimPico:
        s = SimPico()
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def _serial_from(monkeypatch, *ports):
    """``serial.Serial(...)`` hands out these stand-ins in turn (never a real port)."""
    left = list(ports)
    opened: list[tuple] = []

    def fake_serial(*args, **kwargs):
        opened.append((args, kwargs))
        return left.pop(0)

    monkeypatch.setattr(serial, "Serial", fake_serial)
    return opened


def test_fine_timing_on_a_real_open_and_off_on_close(monkeypatch, winmm, sims):
    keep = sys.getswitchinterval()
    s = sims()
    opened = _serial_from(monkeypatch, Wrapped(s.port))
    pico = Pico(PicoParams(port="COM_TEST"))
    pico.open()
    try:
        assert len(opened) == 1
        assert winmm.calls == [("begin", 1)]
        assert sys.getswitchinterval() <= 0.001 + 1e-9
        assert sys.getswitchinterval() <= keep + 1e-9
    finally:
        pico.close()
    assert winmm.calls == [("begin", 1), ("end", 1)]
    assert sys.getswitchinterval() == pytest.approx(keep)


def test_fine_timing_balanced_over_two_boards_and_repeated_opens(monkeypatch, winmm, sims):
    keep = sys.getswitchinterval()
    a, b, c = sims(), sims(), sims()
    _serial_from(monkeypatch, Wrapped(a.port), Wrapped(b.port), Wrapped(c.port))
    p1, p2 = Pico(PicoParams(port="COM_A")), Pico(PicoParams(port="COM_B"))
    p1.open()
    p2.open()
    assert winmm.calls == [("begin", 1)]  # counted: one period for both boards
    p1.close()
    assert winmm.calls == [("begin", 1)] and sys.getswitchinterval() <= 0.001 + 1e-9
    p1.close()  # a second close changes nothing
    p2.close()
    assert winmm.calls == [("begin", 1), ("end", 1)]
    assert sys.getswitchinterval() == pytest.approx(keep)
    p3 = Pico(PicoParams(port="COM_C"))
    p3.open()
    p3.close()
    assert winmm.calls == [("begin", 1), ("end", 1), ("begin", 1), ("end", 1)]
    assert sys.getswitchinterval() == pytest.approx(keep)


def test_fine_timing_undone_on_a_failed_open(monkeypatch, winmm):
    keep = sys.getswitchinterval()

    class Silent:  # nothing answers (e.g. no firmware)
        timeout = 0.05
        in_waiting = 0

        def read(self, n: int = 1) -> bytes:
            return b""

        def write(self, data: bytes) -> int:
            return len(data)

        def close(self) -> None:
            pass

    class BadPort(Silent):  # opens, then fails on the first call
        def reset_input_buffer(self) -> None:
            raise serial.SerialException("ClearCommError failed")

    _serial_from(monkeypatch, Silent(), BadPort())
    with pytest.raises(ConnectionError, match="no HELLO reply"):
        Pico(PicoParams(port="COM_TEST", timeout_s=0.1)).open()
    assert winmm.calls == [("begin", 1), ("end", 1)]
    assert sys.getswitchinterval() == pytest.approx(keep)
    with pytest.raises(serial.SerialException, match="ClearCommError"):
        Pico(PicoParams(port="COM_TEST")).open()
    assert winmm.calls == [("begin", 1), ("end", 1)] * 2
    assert sys.getswitchinterval() == pytest.approx(keep)


def test_fine_timing_undone_after_a_lost_connection(monkeypatch, winmm, sims):
    keep = sys.getswitchinterval()
    s = sims()
    _serial_from(monkeypatch, Wrapped(s.port))
    pico = Pico(PicoParams(port="COM_TEST"))
    pico.open()
    s.port.unplug()
    _wait(lambda: not pico.connected)
    _wait(lambda: len(winmm.calls) == 2)
    assert winmm.calls == [("begin", 1), ("end", 1)]
    assert sys.getswitchinterval() == pytest.approx(keep)
    pico.close()
    assert winmm.calls == [("begin", 1), ("end", 1)]  # not twice


def test_a_failing_winmm_changes_nothing_else(monkeypatch, sims):
    keep = sys.getswitchinterval()
    fake = FakeWinmm(fail=True)
    monkeypatch.setattr(pico_mod, "_FINE_TIMING", pico_mod._FineTiming(winmm=fake, kernel32=FakeKernel32()))
    try:
        s = sims()
        _serial_from(monkeypatch, Wrapped(s.port))
        with Pico(PicoParams(port="COM_TEST")) as pico:
            assert pico.connected and pico.status()["emit"] == (0, 0, 0)
            assert sys.getswitchinterval() <= 0.001 + 1e-9
        assert fake.calls == [("begin", 1)]  # no end for a period that was never set
        assert sys.getswitchinterval() == pytest.approx(keep)
    finally:
        sys.setswitchinterval(keep)


def test_injected_transport_leaves_the_timing_alone(winmm, sims):
    keep = sys.getswitchinterval()
    s = sims()
    with Pico(PicoParams(), transport=s.port) as pico:
        assert pico.connected
        assert sys.getswitchinterval() == pytest.approx(keep)
    assert winmm.calls == [] and winmm.k32.calls == []
    assert sys.getswitchinterval() == pytest.approx(keep)


def test_a_port_that_does_not_open_never_begins_the_timing(monkeypatch, winmm):
    keep = sys.getswitchinterval()

    def no_port(*args, **kwargs):
        raise serial.SerialException("could not open port 'COM_TEST'")

    monkeypatch.setattr(serial, "Serial", no_port)
    with pytest.raises(serial.SerialException, match="could not open"):
        Pico(PicoParams(port="COM_TEST")).open()
    assert winmm.calls == [] and winmm.k32.calls == []
    assert sys.getswitchinterval() == pytest.approx(keep)


def test_a_refused_timer_is_never_ended(monkeypatch, sims):
    """timeBeginPeriod returns TIMERR_NOCANDO (97) when it refuses: no timeEndPeriod for it later."""
    keep = sys.getswitchinterval()
    fake = FakeWinmm(ret=97)
    monkeypatch.setattr(pico_mod, "_FINE_TIMING", pico_mod._FineTiming(winmm=fake, kernel32=FakeKernel32()))
    try:
        s = sims()
        _serial_from(monkeypatch, Wrapped(s.port))
        with Pico(PicoParams(port="COM_TEST")) as pico:
            assert pico.connected
        assert fake.calls == [("begin", 1)]
        assert sys.getswitchinterval() == pytest.approx(keep)
    finally:
        sys.setswitchinterval(keep)


# --------------------------------------------------------------------------- the timer request kept when hidden
def test_timer_resolution_kept_when_hidden_and_handed_back(monkeypatch, winmm, sims):
    s = sims()
    _serial_from(monkeypatch, Wrapped(s.port))
    with Pico(PicoParams(port="COM_TEST")) as pico:
        assert winmm.k32.calls == [ASK]
        assert pico.connected
    assert winmm.k32.calls == [ASK, HAND_BACK]
    assert winmm.calls == [("begin", 1), ("end", 1)]


@pytest.mark.parametrize("k32", [FakeKernel32(ret=0), FakeKernel32(fail=True)], ids=["returns-0", "raises"])
def test_a_failing_kernel32_changes_nothing_else(monkeypatch, sims, k32):
    keep = sys.getswitchinterval()
    k32.calls.clear()
    fake = FakeWinmm()
    monkeypatch.setattr(pico_mod, "_FINE_TIMING", pico_mod._FineTiming(winmm=fake, kernel32=k32))
    try:
        s = sims()
        _serial_from(monkeypatch, Wrapped(s.port))
        with Pico(PicoParams(port="COM_TEST")) as pico:
            assert pico.connected and pico.status()["emit"] == (0, 0, 0)
            assert sys.getswitchinterval() <= 0.001 + 1e-9
        assert k32.calls == [ASK]  # not handed back: it was never taken
        assert fake.calls == [("begin", 1), ("end", 1)]
        assert sys.getswitchinterval() == pytest.approx(keep)
    finally:
        sys.setswitchinterval(keep)


def test_no_kernel32_call_without_winmm():
    """Not on Windows (no winmm): kernel32 is never touched; the switch interval still is, and put back."""
    keep = sys.getswitchinterval()
    k32 = FakeKernel32()
    fine = pico_mod._FineTiming(winmm=None, kernel32=k32)
    fine._get_winmm = lambda: None
    try:
        fine.begin()
        assert sys.getswitchinterval() <= 0.001 + 1e-9
        fine.end()
        assert k32.calls == []
        assert sys.getswitchinterval() == pytest.approx(keep)
    finally:
        sys.setswitchinterval(keep)


# --------------------------------------------------------------------------- a larger receive queue
WANT_QUEUES = {"rx_size": 65536, "tx_size": 4096}  # pyserial 3.5 makes tx = rx when tx_size is not given


def test_receive_queue_asked_for_and_a_refusal_ignored(monkeypatch, winmm, sims):
    a, b, c = sims(), sims(), sims()
    ok, refuse, without = Wrapped(a.port, buffer="ok"), Wrapped(b.port, buffer="refuse"), Wrapped(c.port)
    _serial_from(monkeypatch, ok, refuse, without)
    with Pico(PicoParams(port="COM_A")) as pico:
        assert pico.connected
    assert ok.buffer_calls == [WANT_QUEUES]
    with Pico(PicoParams(port="COM_B")) as pico:  # the driver refuses: ignored, the open goes on
        assert pico.connected and pico.status()["emit"] == (0, 0, 0)
    assert refuse.buffer_calls == [WANT_QUEUES]
    assert winmm.calls == [("begin", 1), ("end", 1)] * 2  # balanced through the refusal too
    with Pico(PicoParams(port="COM_C")) as pico:  # a port without set_buffer_size
        assert pico.connected
