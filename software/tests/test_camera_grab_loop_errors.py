"""StereoCamera robustness against a fake ``cv2.VideoCapture`` (never the real camera).

* An error in the grab thread that is not a cv2 error (the frame clock, the timing judge, numpy) ends the thread
  the way a lost camera does: ``read()`` raises the camera's error, the thread ends, nothing hangs silently.
* ``info``, ``set_exposure`` and ``set_gain`` never wait forever for a camera stuck in ``grab()``: they give up
  after the same bound as ``apply_exposure`` (made short here), ``info`` with the last known values and
  ``busy`` True, the setters with False, as ``apply_exposure`` does."""
from __future__ import annotations

import threading
import time

import cv2
import numpy as np
import pytest

from ohs.devices import camera as cam_mod
from ohs.devices.camera import CameraParams, StereoCamera

W, H = cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT
SMALL = dict(width=320, height=100, fps=60.0)


class FakeCapture:
    """A side-by-side camera that delivers a frame every 5 ms."""

    def __init__(self, index, api=cv2.CAP_ANY):
        self.index, self.api = index, api
        self.props = {W: 320.0, H: 100.0, cv2.CAP_PROP_FPS: 60.0,
                      cv2.CAP_PROP_FOURCC: float(cv2.VideoWriter_fourcc(*"MJPG"))}
        self.n = 0
        self.released = False

    def isOpened(self):
        return self.index == 0 and not self.released

    def set(self, prop, value):
        self.props[prop] = float(value)
        return True

    def get(self, prop):
        return self.props.get(prop, 0.0)

    def getBackendName(self):
        return "DSHOW"

    def grab(self):
        time.sleep(0.005)
        self.n += 1
        return True

    def retrieve(self):
        img = np.full((int(self.props[H]), int(self.props[W]), 3), 90, np.uint8)
        return True, img

    def release(self):
        self.released = True


@pytest.fixture
def fake_cv(monkeypatch):
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    return FakeCapture


def _read_until_error(cam: StereoCamera, seconds: float) -> BaseException | None:
    """Read frames until ``read()`` raises something other than a timeout, for at most ``seconds``."""
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        try:
            cam.read(timeout=0.1)
        except TimeoutError:
            continue
        except RuntimeError as e:
            return e
    return None


# --------------------------------------------------------------------------- an error in the grab thread
def test_an_error_in_the_frame_timing_is_reported_like_a_lost_camera(fake_cv, monkeypatch, caplog):
    class Breaks(cam_mod._WaitJudge):
        n = 0

        def arrival(self, *a, **k):
            type(self).n += 1
            if type(self).n == 40:  # well after the first frame: the camera is open and live by then
                raise ZeroDivisionError("a broken frame clock")
            return super().arrival(*a, **k)

    monkeypatch.setattr(cam_mod, "_WaitJudge", Breaks)
    cam = StereoCamera(CameraParams(backend="dshow", **SMALL))
    cam.open()
    try:
        err = _read_until_error(cam, 5.0)
        assert err is not None, "read() only timed out: the grab thread died without telling anyone"
        assert "camera 0" in str(err) and "ZeroDivisionError" in str(err)
        th = cam._thread
        assert th is not None
        th.join(2.0)
        assert not th.is_alive()  # the loop ended
        assert "a broken frame clock" in caplog.text and "Traceback" in caplog.text  # logged with the traceback
        with pytest.raises(RuntimeError):  # every later read says so too, as after a lost camera
            cam.read(timeout=0.1)
    finally:
        cam.close()


def test_an_error_in_numpy_ends_the_thread_with_the_error(fake_cv, monkeypatch):
    real = StereoCamera._make_frame
    calls = {"n": 0}

    def make_frame(self, index, t, imgs):
        calls["n"] += 1
        if calls["n"] == 30:
            raise MemoryError("no memory for the frame")
        return real(self, index, t, imgs)

    monkeypatch.setattr(StereoCamera, "_make_frame", make_frame)
    cam = StereoCamera(CameraParams(backend="dshow", **SMALL))
    cam.open()
    try:
        err = _read_until_error(cam, 5.0)
        assert err is not None and "MemoryError" in str(err)
    finally:
        cam.close()


# --------------------------------------------------------------------------- a camera stuck in grab()
def _call_within(fn, seconds: float):
    out: dict = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:  # noqa: BLE001  (handed to the test)
            out["error"] = e

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(seconds)
    assert not th.is_alive(), f"the call did not return within {seconds} s"
    if "error" in out:
        raise out["error"]
    return out.get("value")


def test_status_and_setters_do_not_wait_forever_for_a_stuck_grab(fake_cv, monkeypatch):
    monkeypatch.setattr(cam_mod, "_CAP_LOCK_TIMEOUT_S", 0.2, raising=False)
    cam = StereoCamera(CameraParams(backend="dshow", **SMALL))
    cam.open()
    try:
        cam.read(timeout=1.0)
        before = cam.info
        exposure0, gain0 = cam.params.exposure, cam.params.gain
        assert cam._cap_lock.acquire(timeout=5.0)  # the grab thread hangs inside grab()
        try:
            t0 = time.perf_counter()
            info = _call_within(lambda: cam.info, 5.0)
            assert info["busy"] is True
            assert set(before) <= set(info)  # every key it had
            for k in ("width", "height", "fps", "fourcc", "backend", "index"):
                assert info[k] == before[k]
            assert _call_within(lambda: cam.set_exposure(-6), 5.0) is False
            assert _call_within(lambda: cam.set_gain(3), 5.0) is False
            assert time.perf_counter() - t0 < 4.0
            # the values are kept for the next open, as before (set_exposure did that before sending)
            assert cam.params.exposure == -6.0 and cam.params.gain == 3.0
            assert (exposure0, gain0) != (-6.0, 3.0)
        finally:
            cam._cap_lock.release()
        assert cam.info["busy"] is False
        assert cam.set_exposure(-7) is True and cam.set_gain(2) is True
    finally:
        cam.close()


def test_a_healthy_camera_is_never_reported_busy(fake_cv):
    """The grab thread holds the camera only for a grab at a time: every status call gets it and says busy False."""
    cam = StereoCamera(CameraParams(backend="dshow", **SMALL))
    cam.open()
    try:
        cam.read(timeout=1.0)
        for _ in range(20):
            info = cam.info
            assert info["busy"] is False and info["width"] == 320
            time.sleep(0.003)
    finally:
        cam.close()
    assert cam.info["busy"] is False  # closed: nothing to wait for
