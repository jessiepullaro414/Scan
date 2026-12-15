"""The "Focus the lasers" step of Setup (FEATURE_PLAN X4m): one laser lit alone and steadily, the width of its line
read several times a second, while the builder turns that laser's lens until the line is as thin as it gets.

Why: the owner's four line lasers came out of focus (lines 11-14 px wide) and the Lasers step could hardly read them.
He focused all four in 20-70 s each with a scratch readout of :mod:`ohs.calib.laser_focus`; this step is that readout
inside the app. It needs no camera calibration (a builder focuses before calibrating): it reads the RAW left picture,
and every width is in pixels, scaled to a 1280-pixel-wide picture as
:class:`~ohs.calib.laser_focus.FocusTracker` gives them (the tracker's note says to keep the paper where it is).
Nothing is solved and nothing is saved to the calibration file.

:class:`FocusSession` is a device sink like :class:`~ohs.server.calibration.CalibrationSession` (``on_frame`` and the
others). :class:`~ohs.server.calibration.CalibrationManager` starts it for the kind ``"focus"`` (:func:`start`) and
ends it the way it ends every kind (``_end``: detach, stop, every laser off, the configured exposure back).

**One laser at a time.** The lasers are lit as in the Lasers step's one-at-a-time captures: the control board's
``set_emitters(v, h, 0, only=(channel,))`` for the laser's channel (``LasersConfig.channel_of``), at the Lasers
step's levels with the dots off, or the simulator's ``light``. :func:`light_function` refuses a command naming more
than one laser, and the step refuses to start where one laser cannot be lit alone: no control board, a firmware
older than 1.2.0, or lasers wired in pairs (``[lasers] own_channels`` false with a family of two).

**Phases**, changed only together with the lasers, under ``_emit_lock``: ``"dark"`` every laser off for a comparison
picture, ``"lit"`` the current laser on, ``"off"`` nothing lit (before the first laser, or the step ending). Each
change is a new *generation*. A picture is used only when it arrived at least :data:`SETTLE_S` after the change AND
its frame index is more than ``settle_frames`` past the newest index delivered at the change: a picture taken while
the laser was off or just switched is never measured (the camera delivers pictures late, by an unknown lag, so both
limits hold). A reading whose generation changed while it was measured (the user picked another laser) is dropped.

**The worker** (``ohs-calib-focus``) takes only the newest picture (a latest-only slot: pictures are never queued).
In ``"dark"`` the first usable picture becomes the comparison picture and the laser is lit again. In ``"lit"`` it
measures (:func:`ohs.calib.laser_focus.measure`, about 160 ms a picture at 1280 px) and feeds the tracker, which
keeps each laser's best whatever happens (a hand crossing the beam is a gap, never a new start). A new comparison
picture is taken when a laser is selected, after :data:`COMPARE_EVERY_S` of readings, when the lit picture's mean level moved
:data:`COMPARE_LEVEL_FRAC` from its level just after the last one, and after an exposure change; ``measure`` reads
the lit picture alone when the paper moved between the two. The live ``calib`` message (kind ``"focus"``) goes out
with every reading and otherwise at most :data:`LIVE_HZ`; the ``calib_left`` preview at most :data:`PREVIEW_HZ`.

**Exposure** (a real camera, as the Lasers step: ``camera.calib_exposure``): set at the start; one step shorter when
more than :data:`SATURATED_MAX` of the line's profiles are saturated (or the line is flooded), at most every
:data:`EXPOSURE_STEP_S`, never below :data:`EXPOSURE_FLOOR`. The manager's end puts the configured exposure back,
whatever way the step ends.

**Safety.** Every laser off on cancel, on finish and on a lost device (the manager's ``_end``), and, by the worker
itself before anything else, on any exception in the worker and after :data:`IDLE_S` without a request or a trigger
press; the step then ends itself through the manager with a notice. That end runs in a short thread of its own, as
it joins the worker. An off the board does not take is sent once more; every ending notice says "The lasers are
off." only when the board took the off, else that the app could not confirm it (:meth:`FocusSession.ending_text`).
While the step runs, the Device page cannot set the lasers (``Studio.set_emitters`` refuses). A frame index that
goes far back (the camera's counter started again) starts the settle count again. The lock order is CalibrationSession's: ``Studio._lock`` -> ``_emit_lock`` -> ``_lock``.

**At the end**, when any laser's best width is more than :data:`MOVED_FRAC` thinner than its first reading and the
calibration file has laser planes, :meth:`FocusSession.moved_notice` says to redo the laser calibration (a notice
only: the calibration file and its health are left alone).
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from datetime import datetime
from typing import Any, Callable

import numpy as np

from ohs.calib import laser_focus
from ohs.server import calib_guide as guide
from ohs.server.imaging import encode_jpeg
from ohs.server.protocol import ApiError, now_iso, preview_message
from ohs.server.util import LatestWorker, RateMeter, join_thread, safe_call

__all__ = ["FocusSession", "start", "light_function", "KIND"]

log = logging.getLogger(__name__)

KIND = "focus"
IDLE_S = 600.0  # no request and no trigger press for this long: every laser off, the step ends itself
SETTLE_S = 0.3  # a picture must arrive this long after a switch (and settle_frames later) to be used
SETTLE_FRAMES = {"camera": 3, "sim": 1}  # as the Lasers step's BURST_SETTLE_FRAMES
COMPARE_EVERY_S = 5.0  # a new comparison picture (lasers off) after this long of readings ...
COMPARE_LEVEL_FRAC = 0.20  # ... and when the lit picture's mean level moved this much
SATURATED_MAX = 0.05  # more of the line's profiles saturated than this: one exposure step shorter ...
EXPOSURE_STEP_S = 1.0  # ... at most this often ...
EXPOSURE_FLOOR = -8.0  # ... never shorter than this (the shortest of the Lasers step's range)
MOVED_FRAC = 0.10  # a best width this much thinner than the first reading: the laser calibration must be redone
LIVE_HZ = 10.0
PREVIEW_HZ = 9.0
PREVIEW_W = 640
_clock = time.monotonic  # the idle limit's clock (the tests run it forward)

TITLE = "Laser focusing"
GUIDANCE_TEXT = ("Lay a sheet of plain white paper flat and hold the scanner still, aimed at it from your usual "
                 "scanning distance, so that the lit laser draws its line across the paper. Keep the paper where it "
                 "is. Turn that laser's lens slowly until the line is as thin as it gets, then press Next laser or "
                 "the trigger.")
MOVED_NOTE = ("A laser's focus was changed, so its line may have moved a little. Redo the laser calibration before you "
              "scan.")
# the ending notices: "what happened", then OFF_TEXT only when the board took the off, else NOT_OFF_TEXT (ending_text)
OFF_TEXT = "The lasers are off."
NOT_OFF_TEXT = "The app could not confirm that the lasers are off: unplug the scanner's USB cable and look at it."
IDLE_WORDS = "Laser focusing ended by itself after 10 minutes without a press."
IDLE_AFTER_WORDS = " Start it again to go on."
FAILED_WORDS = "Laser focusing stopped because something went wrong inside the app."
FAILED_AFTER_WORDS = " Start it again; if it happens again, please report it."
FINISHED_WORDS = "Every laser has been focused and laser focusing is over."
BOARD_WORDS = "The control board did not take a laser switch, so laser focusing ended."
BOARD_AFTER_WORDS = " Check its USB cable, then start the step again."
CANCELLED_WORDS = "Laser focusing ended."
LOST_WORDS = "Laser focusing ended because the scanner stopped."
RUNNING_TEXT = "Laser focusing is already running."
LONG_PRESS_TEXT = "Press the trigger briefly for the next laser, or press Cancel in the app to stop focusing."
#: how the step ended itself (FocusSession.end_why) -> (level, what happened, what to do)
SELF_END = {"idle": ("info", IDLE_WORDS, IDLE_AFTER_WORDS), "board": ("warn", BOARD_WORDS, BOARD_AFTER_WORDS),
            "failed": ("error", FAILED_WORDS, FAILED_AFTER_WORDS)}
OFF_RETRY_S = 0.3  # an off the board did not take is sent once more after this long


class BoardError(RuntimeError):
    """The control board did not take a laser switch (the worker then ends the step: :data:`BOARD_WORDS`)."""


def _r(x: Any, nd: int = 2) -> float | None:
    return None if x is None or not np.isfinite(float(x)) else round(float(x), nd)


def _level(img: np.ndarray) -> float:
    """The picture's mean level (every 4th pixel each way is plenty)."""
    return float(np.asarray(img)[::4, ::4].mean())


# --------------------------------------------------------------------------- starting
def light_function(mgr: Any, source: str, cam: Any, lines: tuple[str, ...]) -> Callable[[tuple], None]:
    """``light(names)``: light the one laser ``names`` names alone, every other laser and the dots off; ``light(())``:
    every laser off; more than one name is refused (ValueError). It raises :class:`BoardError` when the control
    board did not take it. Raises an ApiError (409) where one laser cannot be lit alone."""
    if source == "sim":
        if cam is None or not hasattr(cam, "light") or not set(lines) <= set(getattr(cam, "laser_names", ())):
            raise ApiError(409, "The simulator cannot light these lasers one at a time.",
                           "Set Line lasers in Settings to the two or four lasers the simulator knows, or focus the "
                           "real scanner.")

        def light_sim(names: tuple) -> None:
            if len(names) > 1:
                raise ValueError("laser focusing lights one laser at a time")
            cam.light(tuple(names))

        return light_sim
    dev = mgr.st.devices
    lasers = mgr.st.cfg.lasers
    if not dev.has_pico:
        raise ApiError(409, "Laser focusing needs the control board (Pico or ESP32): it lights one laser at a time.",
                       "Connect the control board with its USB cable, then start the step again.")
    if not dev.pico_per_laser():
        raise ApiError(409, "The control board's firmware switches each pair of lasers together, so one laser cannot "
                            "be lit alone.", "Update the firmware to 1.2.0 (firmware/main.py), then start the step "
                                             "again.")
    channels = {n: lasers.channel_of(n) for n in lines}
    if None in channels.values() or (not lasers.own_channels and any(c in ("v2", "h2") for c in channels.values())):
        raise ApiError(409, "The settings say the lasers are wired in pairs, so one laser cannot be lit alone.",
                       "If each laser has its own wire to the control board, say so under Line lasers in Settings, "
                       "then start the step again.")
    v, h, _dots = mgr._levels("lasers")
    if not (v > 0 or h > 0):
        raise ApiError(409, "The lasers' level for calibrating is 0 %, so no laser can be lit.",
                       "Raise the lasers' level in Settings, then start the step again.")
    levels = (float(v), float(h), 0.0)  # the Lasers step's levels, the dots off

    def light(names: tuple) -> None:
        only = tuple(channels[n] for n in names)
        if len(only) > 1:
            raise ValueError("laser focusing lights one laser at a time")
        # every laser off is a plain all-off (levels 0, no ``only``): the board client keeps the levels "as set,
        # before only", and 100/100 kept there would light the lasers on a later partial or brightness change
        if not (dev.emitters_to(levels, only=only, quiet=True) if only else dev.emitters_to((0.0, 0.0, 0.0), quiet=True)):
            raise BoardError("the control board did not take the new levels")

    return light


def start(mgr: Any, target: str, calib: Any, source: str) -> "FocusSession":
    """Start laser focusing (under ``Studio._lock``; the manager has checked what every kind needs): the session
    attached, the short exposure set, every laser off and then the first configured laser lit alone."""
    st = mgr.st
    dev = st.devices
    lines = tuple(mgr.lines())
    light = None if source == "sim" else light_function(mgr, source, None, lines)  # refused before anything changes
    st.end_aim()  # the trigger's aim light off first
    if source == "sim":
        dev.set_sim_scene("calib_lasers")  # the virtual board with the line lasers
    s = None
    try:
        if light is None:
            light = light_function(mgr, source, dev.sim_camera(), lines)
        exposure = mgr._calib_exposure(KIND, source)
        s = FocusSession(
            target=target, lines=lines, hub=st.hub, light=light, notify=st.notify, on_change=mgr.publish,
            on_end=mgr.focus_ended, set_exposure=dev.set_camera_exposure if exposure is not None else None,
            exposure=exposure, settle_frames=SETTLE_FRAMES["sim" if source == "sim" else "camera"],
            has_planes=bool(calib is not None and getattr(calib, "lasers", None)),
            emitters=("Simulated line lasers, one at a time" if source == "sim"
                      else "One line laser at a time: Class 3R, never look into the beams"))
        s.start()
        dev.attach(s)
        mgr._exposure_on(s)
        s.select(lines[0])
    except BaseException:
        dev.detach()
        if s is not None:
            safe_call("stopping laser focusing", s.stop)
        safe_call("switching the lasers off", dev.emitters_off)
        if s is not None and s.exposure_controlled:
            dev.restore_exposure()
        if source == "sim":
            safe_call("switching the simulator back", lambda: dev.set_sim_scene("demo"))
        raise
    st.notify("info", f"{TITLE} started ({s.emitters})")
    return s


# --------------------------------------------------------------------------- the session
class FocusSession:
    """Laser focusing from start to its end (module docstring)."""

    kind = KIND

    def __init__(self, *, target: str, lines: tuple[str, ...], hub: Any, light: Callable[[tuple], None],
                 notify: Callable[[str, str], None], on_change: Callable[[], None],
                 on_end: Callable[["FocusSession", str], None], set_exposure: Callable[[float], bool] | None = None,
                 exposure: float | None = None, settle_frames: int = 3, has_planes: bool = False,
                 emitters: str = "") -> None:
        from ohs.app.live import LatestSlot

        self.target, self.lines, self.hub = target, tuple(lines), hub
        self._light, self._notify, self._on_change, self._on_end = light, notify, on_change, on_end
        self._set_exposure = set_exposure if exposure is not None else None
        self._exp = max(EXPOSURE_FLOOR, float(exposure)) if self._set_exposure is not None else None
        self._settle = max(1, int(settle_frames))
        self.has_planes = bool(has_planes)  # the calibration file has laser planes (for the notice at the end)
        self.emitters = emitters
        self.id = f"focus-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        self.started = now_iso()
        self.state = "focusing"  # then "finished" (Next on the last laser) or "stopped" (any other end)
        self.recording = None  # the manager's end looks for a folder of views: laser focusing keeps none
        self.result = None
        self._lock = threading.RLock()
        self._emit_lock = threading.RLock()
        self._slot = LatestSlot()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._preview: LatestWorker | None = None
        self._tracker = laser_focus.FocusTracker()
        self._summary = {n: {"first_px": None, "best_px": None, "last_px": None, "accepted": False, "readings": 0}
                         for n in self.lines}
        self._name: str | None = None  # the laser being focused
        self._phase = "off"
        self._gen = 0
        self._after_index = 1 << 62  # a picture is used only past this frame index ...
        self._after_t = float("inf")  # ... and arriving at or after this time (time.monotonic)
        self._seen_index = -1
        self._bg: np.ndarray | None = None  # the comparison picture (lasers off) of this generation
        self._bg_t = 0.0
        self._ref_level: float | None = None  # the lit picture's level just after the comparison picture
        self._t_exp: float | None = None
        self._t_touch = _clock()
        self._ending = False
        self.end_why: str | None = None  # why the worker ended the step: "idle", "board" or "failed" (SELF_END)
        self.off_confirmed = False  # the last every-laser-off was taken by the board (ending_text)
        self.rate = RateMeter()
        self._t_live = 0.0
        self._t_preview = 0.0
        self._preview_seq = 0

    # ------------------------------------------------------------------ status
    @property
    def active(self) -> bool:
        return self.state == "focusing"

    @property
    def exposure_controlled(self) -> bool:
        """Does this session set the camera's exposure (the manager puts the configured state back at its end)?"""
        return self._set_exposure is not None

    def to_dict(self) -> dict:
        """The ``calib_session`` fields of every kind, and ``focus``: the laser being focused and each laser's
        summary."""
        with self._lock:
            return {"state": self.state, "kind": KIND, "target": self.target, "id": self.id, "started": self.started,
                    "auto": False, "views": [], "target_views": [0, 0], "min_views": 0, "guidance": GUIDANCE_TEXT,
                    "emitters": self.emitters, "job_id": None, "result": None, "recording": None, "saved": None,
                    "lasers": list(self.lines), "one_at_a_time": True, "camera_exposure": self._exp,
                    "focus": {"laser": self._name, "lasers": self._lasers_summary(), "idle_limit_s": IDLE_S}}

    def _lasers_summary(self) -> list[dict]:
        with self._lock:
            return [{"name": n, "label": guide.line_label(n), "current": n == self._name, **dict(self._summary[n])}
                    for n in self.lines]

    def moved_notice(self) -> str | None:
        """The notice at the end when a laser's focus was changed and the calibration file has laser planes."""
        with self._lock:
            changed = [n for n, s in self._summary.items()
                       if s["first_px"] and s["best_px"] is not None and s["best_px"] < (1.0 - MOVED_FRAC) * s["first_px"]]
        if changed and self.has_planes:
            log.info("laser focusing: the focus of %s was changed (%s)", ", ".join(changed),
                     {n: self._summary[n] for n in changed})
            return MOVED_NOTE
        return None

    def thumb(self, index: int) -> bytes:
        raise ApiError(404, "Laser focusing keeps no pictures.", "Its readings are on the screen while it runs.")

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._preview = LatestWorker("ohs-calib-focus-preview", self._encode_preview)
        self._thread = threading.Thread(target=self._run, name="ohs-calib-focus", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the threads (the manager switches the lasers off and puts the exposure back after this)."""
        with self._lock:
            if self.state == "focusing":
                self.state = "stopped"
        self._stop.set()
        join_thread(self._thread, 10.0)
        if self._preview is not None:
            self._preview.close(timeout=3.0)

    def finish(self) -> None:
        """Next on the last laser: the step is over (the manager ends it)."""
        with self._lock:
            if self.state == "focusing":
                self.state = "finished"

    def touch(self) -> None:
        """A request or a trigger press: the idle limit starts again."""
        self._t_touch = _clock()

    def apply_exposure(self) -> None:
        """Send the step's short exposure (its start); nothing once the step has ended."""
        if self._set_exposure is None:
            return
        with self._emit_lock:
            if not self.active:
                return
            ok = safe_call("setting the camera exposure", lambda: self._set_exposure(self._exp)) is True
        log.info("camera exposure for laser focusing: %s%s", self._exp, "" if ok else " (not taken)")

    # ------------------------------------------------------------------ requests
    def select(self, name: str) -> None:
        """Focus laser ``name``: every laser off for a comparison picture, then ``name`` lit alone."""
        if name not in self.lines:
            raise ApiError(400, "This laser is not in the laser settings.", "Pick one of the lasers the step lists.")
        self.touch()
        try:
            ok = self._switch("dark", name)
        except Exception:
            log.exception("laser focusing: the %s laser could not be lit", name)
            self._all_off()
            raise ApiError(409, f"The {guide.line_label(name)} laser could not be switched on alone.",
                           "Check the USB cable of the control board (Pico or ESP32), then pick the laser again.") from None
        if not ok:
            raise ApiError(409, "Laser focusing has ended.", "Start it again in Setup.")

    def next_laser(self) -> bool:
        """Accept the laser being focused and go on to the next one; True when it was the last (the step is over)."""
        self.touch()
        with self._lock:
            name = self._name
            if name is not None:
                self._summary[name]["accepted"] = True
                self._tracker.accept(name)
        i = self.lines.index(name) if name in self.lines else -1
        if i + 1 >= len(self.lines):
            return True
        self.select(self.lines[i + 1])
        return False

    # ------------------------------------------------------------------ the lasers
    def _switch(self, phase: str, name: str, gen: int | None = None) -> bool:
        """Light ``name`` alone ("lit") or every laser off ("dark"), as a new generation; False (nothing sent) once
        the step is ending, or when ``gen`` is given and no longer current (the user picked another laser)."""
        with self._emit_lock:
            with self._lock:
                if self._ending or not self.active or self._stop.is_set() or (gen is not None and gen != self._gen):
                    return False
            self._light(() if phase == "dark" else (name,))
            with self._lock:
                self._gen += 1
                self._phase, self._name = phase, name
                self._after_index = self._seen_index + self._settle
                self._after_t = time.monotonic() + SETTLE_S
                if phase == "dark":
                    self._bg, self._ref_level = None, None
                else:  # the next comparison picture is due COMPARE_EVERY_S after its pictures are used again
                    self._bg_t = self._after_t
        return True

    def _all_off(self) -> bool:
        """Every laser off now (the worker's own end, a failed switch, the manager's end): sent again once after
        :data:`OFF_RETRY_S` when the board did not take it. True when the board took it (``off_confirmed``)."""
        with self._emit_lock:
            with self._lock:
                self._gen += 1
                self._phase = "off"
            ok = False
            for attempt in range(2):
                ok = safe_call("switching the lasers off", lambda: self._light(()) or True) is True
                if ok or attempt:
                    break
                time.sleep(OFF_RETRY_S)
            with self._lock:
                self.off_confirmed = ok
        if not ok:
            log.warning("laser focusing: the control board did not confirm the lasers off (sent twice)")
        return ok

    def switch_off(self) -> bool:
        """The manager's end: every laser off, confirmed (:meth:`_all_off`)."""
        return self._all_off()

    @property
    def ending(self) -> bool:
        """Has the worker ended the step (``end_why`` says why), whether or not the manager has ended it yet?"""
        with self._lock:
            return self._ending

    def ending_text(self, what: str, after: str = "") -> str:
        """An ending notice: ``what`` happened, whether the lasers are known to be off, then ``after``."""
        return f"{what} {OFF_TEXT if self.off_confirmed else NOT_OFF_TEXT}{after}"

    def _end_self(self, why: str) -> None:
        """The worker ends the step: every laser off here first, then the manager's end in a thread of its own."""
        with self._lock:
            if self._ending:
                return
            self._ending, self.end_why = True, why
        self._all_off()
        threading.Thread(target=lambda: safe_call("ending laser focusing", lambda: self._on_end(self, why)),
                         name="ohs-calib-focus-end", daemon=True).start()

    # ------------------------------------------------------------------ sink (device threads)
    def seed_imu(self, history: list) -> None:
        pass

    def on_imu(self, samples: list) -> None:
        pass

    def on_event(self, event: Any) -> None:
        pass

    def on_frame(self, frame: Any, t_recv: float) -> None:
        i = int(frame.index)
        with self._lock:
            if i < self._seen_index - 100:  # the camera's counter started again: so do the counters here
                log.info("laser focusing: frame index %d after %d, counting again", i, self._seen_index)
                self._seen_index = i
                if self._after_index < (1 << 62):  # a switch was made: its settle frames count from here
                    self._after_index = i + self._settle
            else:
                self._seen_index = max(self._seen_index, i)
        self._slot.put((frame, time.monotonic()))

    # ------------------------------------------------------------------ the worker
    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                if _clock() - self._t_touch > IDLE_S:
                    log.info("laser focusing: %.0f s without a request or a trigger press, ending it", IDLE_S)
                    self._end_self("idle")
                    return
                item = self._slot.take(timeout=0.1)
                if item is not None and not self._stop.is_set():
                    self._step(*item)
        except BoardError as e:
            log.warning("laser focusing: %s", e)
            self._end_self("board")
        except Exception:
            log.exception("laser focusing failed")
            self._end_self("failed")

    def _step(self, frame: Any, t_arrived: float) -> None:
        self.rate.tick()
        with self._lock:
            phase, name, gen, bg = self._phase, self._name, self._gen, self._bg
            usable = int(frame.index) > self._after_index and t_arrived >= self._after_t
        reading = out = None
        if usable and phase == "dark":
            with self._lock:
                if gen == self._gen:
                    self._bg = frame.left
            self._switch("lit", name, gen)
        elif usable and phase == "lit":
            if self._comparison_due(_level(frame.left)):
                self._switch("dark", name, gen)
            else:
                reading = laser_focus.measure(frame.left, bg)
                with self._lock:  # fed only when no switch came while it was measured (the user picked another laser)
                    if gen == self._gen:
                        out = self._tracker.update(name, reading, t=float(frame.t_host))
                        self._keep(name, out)
                if out is None:
                    reading = None
                else:
                    self._step_exposure(reading, name, gen)
        self._publish(frame, phase, name, reading, out)

    def _comparison_due(self, level: float) -> bool:
        with self._lock:
            if self._bg is None:
                return True
            if self._ref_level is None:
                self._ref_level = level
            old = time.monotonic() - self._bg_t > COMPARE_EVERY_S
            return old or abs(level / max(self._ref_level, 1.0) - 1.0) > COMPARE_LEVEL_FRAC

    def _keep(self, name: str, out: dict) -> None:
        """The laser's summary: its first reading (the tracker's first full window), best, last."""
        with self._lock:
            s = self._summary[name]
            s["readings"] += 1
            if out.get("width_px") is not None:
                s["last_px"] = out["width_px"]
            if out.get("best_px") is not None:
                if s["first_px"] is None:
                    s["first_px"] = out["width_px"]
                s["best_px"] = out["best_px"]

    def _step_exposure(self, reading: laser_focus.FocusReading, name: str, gen: int) -> None:
        """One step shorter when the line is saturated, then a new comparison picture at the new exposure."""
        if self._set_exposure is None or self._exp is None or self._exp <= EXPOSURE_FLOOR:
            return
        if not reading.flooded and (reading.saturated_share is None or reading.saturated_share <= SATURATED_MAX):
            return
        now = time.monotonic()
        if self._t_exp is not None and now - self._t_exp < EXPOSURE_STEP_S:
            return
        new = max(EXPOSURE_FLOOR, self._exp - 1.0)
        with self._emit_lock:
            with self._lock:
                if self._ending or not self.active or gen != self._gen:
                    return
            ok = safe_call("setting the camera exposure", lambda: self._set_exposure(new)) is True
        self._t_exp = now
        log.info("laser focusing: camera exposure %s -> %s (saturated %s)%s", self._exp, new,
                 reading.saturated_share, "" if ok else " (not taken)")
        if ok:
            self._exp = new
            self._switch("dark", name, gen)

    # ------------------------------------------------------------------ live message and preview
    def _publish(self, frame: Any, phase: str, name: str | None, reading: Any, out: dict | None) -> None:
        now = time.monotonic()
        if reading is not None or now - self._t_live >= 1.0 / LIVE_HZ - 0.004:
            self._t_live = now
            self.hub.publish_json(self._live(frame, phase, name, reading, out))
        hz = min(PREVIEW_HZ, float(self.hub.preview_hz()))
        if hz > 0 and now - self._t_preview >= 1.0 / hz - 0.004 and self._preview is not None:
            self._t_preview = now
            self._preview.submit(frame.left)

    def _live(self, frame: Any, phase: str, name: str | None, reading: Any, out: dict | None) -> dict:
        r = None
        if reading is not None and out is not None:
            r = {"found": bool(reading.found), "reason": reading.reason, "width_px": out.get("width_px"),
                 "best_px": out.get("best_px"), "verdict": out.get("verdict"), "text": out.get("text"),
                 "note": out.get("note"), "held": bool(out.get("held")), "restarted": out.get("restarted"),
                 "sharpness": _r(reading.sharpness, 1), "saturated_share": _r(reading.saturated_share, 3),
                 "flooded": bool(reading.flooded), "family": reading.family, "angle_deg": _r(reading.angle_deg),
                 "background_used": reading.background_used}
        h, w = np.asarray(frame.left).shape[:2]
        return {"type": "calib", "t": round(time.time(), 3), "kind": KIND, "state": self.state,
                "image_size": [int(w), int(h)], "fps": round(self.rate.value(), 2),
                "frame_t": round(float(frame.t_host), 4),
                "focus": {"laser": name, "label": guide.line_label(name) if name else None,
                          "phase": {"lit": "reading", "dark": "comparing"}.get(phase, "off"), "reading": r,
                          "camera_exposure": self._exp, "lasers": self._lasers_summary()}}

    def _encode_preview(self, img: np.ndarray) -> None:
        import cv2

        self._preview_seq += 1
        h, w = img.shape[:2]
        if w > PREVIEW_W:
            img = cv2.resize(img, (PREVIEW_W, max(1, int(round(h * PREVIEW_W / w)))), interpolation=cv2.INTER_AREA)
        ph, pw = img.shape[:2]
        self.hub.publish_binary("preview:calib_left",
                                preview_message("calib_left", encode_jpeg(img), pw, ph, self._preview_seq))
