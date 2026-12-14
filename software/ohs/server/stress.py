"""The stress check and lighter parts over the API (FEATURE_PLAN X5b; APP_API.md "Stress check and lighter parts").

Off unless the setting is on (``[process] stress_check``, the Settings page's "Stress check and lighter parts"):
every route but the materials list answers 409 with the words to turn it on. With it on, nothing of the scan
changes: the check is kept in memory with the mesh version it ran on, its colour maps are per-vertex binaries like
the deviation map's, and the lighter part is a new STL file in the scan's ``result/`` folder (``lighter.stl``),
written again by each run.

* ``GET  /api/stress/materials``: the table of materials (:data:`ohs.fea.MATERIALS`).
* ``POST .../stress/face``: the face a picked point grows to (``{"point", "kind", "radius_mm"}``): its triangles and
  area, so the viewer can draw it before a run.
* ``POST .../stress``: a job (``stress_check``) running :func:`ohs.fea.stress_check` on the current mesh. Body:
  ``{"material", "overrides": {E_mpa, poisson, yield_mpa, density_g_cm3}, "holds": [{"point", "kind",
  "radius_mm"}], "loads": [{"point", "force_n", "direction", "kind", "radius_mm"}], "max_cubes"}``.
* ``GET  .../stress``: the last check's answer (``summary``, ``version``, ``stale`` when the mesh changed since), or
  404 before one.
* ``GET  .../stress/{von_mises|safety|displacement}.bin``: per vertex, little-endian float32 (MPa; yield over
  stress, at most :data:`SAFETY_CAP`; mm), with ``X-OHS-Mesh-Version``. 409 when the mesh changed since the check.
* ``GET  .../stress/faces.bin``: per face, a byte: 0, 1 held, 2 pushed.
* ``POST .../stress/lighten``: a job (``stress_lighten``) running :func:`ohs.fea.lighten` on the last check. Body:
  ``{"skin_mm", "cell_mm", "wall_mm", "target_safety"}``. Writes ``result/lighter.stl``.
* ``GET  .../stress/lighter``: the last lighter part's answer; ``GET .../stress/lighter.stl`` the file.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np

from ohs.server.protocol import ApiError

#: the largest safety factor sent (an unstressed vertex has none: it is sent as this)
SAFETY_CAP = 1000.0
#: what a body may ask for
MAX_PICKS = 16
MAX_FORCE_N = 1e7
MAX_CUBES_ASKED = 400_000

_OFF = ("The stress check is off in the settings.",
        "Turn on \"Stress check and lighter parts\" in Settings to use it.")


@dataclass
class _Check:
    version: int
    result: Any  # ohs.fea.StressResult
    material: Any
    body: dict


def _bad(detail: str, hint: str) -> ApiError:
    return ApiError(422, detail, hint)


def _vec(x: Any, what: str) -> list[float]:
    if not isinstance(x, (list, tuple)) or len(x) != 3:
        raise _bad(f"The {what} must be three numbers.", "Pick it on the part again.")
    out = []
    for v in x:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise _bad(f"The {what} must be three numbers.", "Pick it on the part again.")
        out.append(float(v))
    return out


def _num(x: Any, what: str, lo: float = 0.0, hi: float = float("inf"), required: bool = True) -> float | None:
    if x is None and not required:
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
        raise _bad(f"The {what} must be a number.", f"Give the {what} as a number.")
    v = float(x)
    if not lo < v <= hi:
        raise _bad(f"The {what} must be above {lo:g}" + (f" and at most {hi:g}." if math.isfinite(hi) else "."),
                   f"Change the {what}.")
    return v


def _pick(d: Any, what: str) -> dict:
    if not isinstance(d, Mapping):
        raise _bad(f"A {what} must name a point on the part.", "Pick the face again.")
    kind = d.get("kind", "flat")
    if kind not in ("flat", "smooth"):
        raise _bad(f"A {what}'s face is 'flat' or 'smooth'.", "Choose one of the two.")
    return {"point": tuple(_vec(d.get("point"), "point")), "kind": kind,
            "radius_mm": _num(d.get("radius_mm"), "radius", required=False)}


class StressManager:
    def __init__(self, st: Any) -> None:
        self.st = st
        self._lock = threading.Lock()
        self._checks: dict[tuple[str, str], _Check] = {}
        self._light: dict[tuple[str, str], dict] = {}

    # ------------------------------------------------------------------ helpers
    def enabled(self) -> bool:
        return bool(getattr(self.st.cfg.process, "stress_check", False))

    def _need_on(self) -> None:
        if not self.enabled():
            raise ApiError(409, *_OFF)

    def _mesh(self, pid: str, sid: str):
        v, V, F, _, _ = self.st.processing.mesh_arrays(pid, sid)
        return int(v), np.asarray(V, np.float64), np.asarray(F, np.int64)

    def _check(self, pid: str, sid: str, fresh: bool = True) -> _Check:
        with self._lock:
            c = self._checks.get((pid, sid))
        if c is None:
            raise ApiError(404, "This scan has no stress check yet.", "Run the stress check first.")
        if fresh:
            v, _, _ = self._mesh(pid, sid)
            if v != c.version:
                raise ApiError(409, "The mesh has changed since the stress check.", "Run the stress check again.")
        return c

    @staticmethod
    def _engine_words(e: Exception) -> ApiError:
        from ohs.fea import StressRefused

        if isinstance(e, StressRefused):
            return ApiError(422, e.detail, e.hint)
        return ApiError(422, "The check could not use these values.", "Change them and try again.")

    @staticmethod
    def _progress(ctx: Any, lo: float = 0.0, hi: float = 1.0):
        def say(f: float, m: str) -> None:
            ctx.check()
            ctx.progress(lo + (hi - lo) * float(f), m)

        return say

    # ------------------------------------------------------------------ routes
    @staticmethod
    def materials() -> dict:
        from ohs.fea import MATERIALS

        return {"materials": [m.as_dict() for m in MATERIALS.values()]}

    def face(self, pid: str, sid: str, body: Mapping[str, Any]) -> dict:
        from ohs.fea.regions import grow_face
        from ohs.mesh.topology import face_normals

        self._need_on()
        p = _pick(body, "face")
        v, V, F = self._mesh(pid, sid)
        m = grow_face(V, F, p["point"], p["kind"], radius_mm=p["radius_mm"])
        _, A = face_normals(V, F[m])
        return {"version": v, "faces": np.flatnonzero(m).tolist(), "area_mm2": round(float(A.sum()), 2)}

    def start(self, pid: str, sid: str, body: Mapping[str, Any]) -> Any:
        from ohs.fea import Hold, Load, material

        self._need_on()
        key = body.get("material")
        ov = body.get("overrides") or {}
        if not isinstance(ov, Mapping):
            raise _bad("The material's values must be named numbers.", "Change them and try again.")
        words = {"E_mpa": "stiffness", "yield_mpa": "yield strength", "density_g_cm3": "density"}
        changed = {k: _num(ov.get(k), w, required=False) for k, w in words.items()}
        if ov.get("poisson") is not None:
            changed["poisson"] = _num(ov.get("poisson"), "Poisson's ratio", lo=-1e-12, hi=0.4999)
        from ohs.fea import MATERIALS

        if key not in MATERIALS:
            raise _bad("No material by that name.", "Choose one from the list: " + ", ".join(MATERIALS) + ".")
        mat = material(str(key), **changed)
        holds_in, loads_in = body.get("holds") or [], body.get("loads") or []
        if not isinstance(holds_in, list) or not isinstance(loads_in, list):
            raise _bad("Held and pushed faces must be lists.", "Pick the faces again.")
        if len(holds_in) > MAX_PICKS or len(loads_in) > MAX_PICKS:
            raise _bad(f"At most {MAX_PICKS} held and {MAX_PICKS} pushed faces.", "Pick fewer, larger faces.")
        holds = [Hold(**_pick(h, "held face")) for h in holds_in]
        loads = []
        for ld in loads_in:
            p = _pick(ld, "pushed face")
            f = _num(ld.get("force_n") if isinstance(ld, Mapping) else None, "force", hi=MAX_FORCE_N)
            d = ld.get("direction")
            loads.append(Load(force_n=f, direction=None if d is None else tuple(_vec(d, "direction")), **p))
        cubes = body.get("max_cubes")
        cubes = int(_num(cubes, "number of cubes", lo=500, hi=MAX_CUBES_ASKED)) if cubes is not None else None
        v, V, F = self._mesh(pid, sid)
        from ohs.fea import stress_check

        if not holds:
            raise _bad("The part is not held anywhere.", "Pick at least one face where it is held.")
        if not loads:
            raise _bad("Nothing pushes on the part.", "Pick at least one face where it is pushed, with a force.")
        plain = {"material": mat.as_dict(), "holds": holds_in, "loads": loads_in, "max_cubes": cubes}

        def run(ctx: Any) -> dict:
            kw = {} if cubes is None else {"max_cubes": cubes}
            try:
                r = stress_check(V, F, mat, holds, loads, progress=self._progress(ctx), **kw)
            except ValueError as e:
                raise self._engine_words(e) from e
            with self._lock:
                self._checks[(pid, sid)] = _Check(v, r, mat, plain)
                self._light.pop((pid, sid), None)
            return {"project_id": pid, "scan_id": sid, "version": v, "summary": r.summary}

        return self.st.jobs.submit("stress_check", run, message="Queued: stress check",
                                   meta={"project_id": pid, "scan_id": sid})

    def get(self, pid: str, sid: str) -> dict:
        self._need_on()
        c = self._check(pid, sid, fresh=False)
        v, _, _ = self._mesh(pid, sid)
        return {"version": c.version, "stale": v != c.version, "summary": c.result.summary, "request": c.body}

    def values_bin(self, pid: str, sid: str, which: str) -> tuple[bytes, int]:
        self._need_on()
        c = self._check(pid, sid)
        r = c.result
        if which == "von_mises":
            a = r.von_mises
        elif which == "safety":
            a = np.minimum(np.where(np.isfinite(r.safety), r.safety, SAFETY_CAP), SAFETY_CAP)
        elif which == "displacement":
            a = np.linalg.norm(r.displacement, axis=1)
        else:
            raise ApiError(404, f"There is no stress map called \"{which}\".",
                           "Ask for von_mises, safety or displacement.")
        return np.asarray(a, "<f4").tobytes(), c.version

    def faces_bin(self, pid: str, sid: str) -> tuple[bytes, int]:
        self._need_on()
        c = self._check(pid, sid)
        out = np.zeros(len(c.result.held_faces), np.uint8)
        out[c.result.held_faces] = 1
        out[c.result.pushed_faces] = 2
        return out.tobytes(), c.version

    def lighten(self, pid: str, sid: str, body: Mapping[str, Any]) -> Any:
        from ohs.fea import lighten
        from ohs.track.export import write_stl

        self._need_on()
        c = self._check(pid, sid)
        opts = {"skin_mm": _num(body.get("skin_mm", 2.0), "skin", hi=50.0),
                "cell_mm": _num(body.get("cell_mm", 8.0), "cell size", hi=100.0),
                "wall_mm": _num(body.get("wall_mm", 1.0), "wall", hi=20.0),
                "target_safety": _num(body.get("target_safety", 2.0), "target safety factor", hi=100.0)}
        _, V, F = self._mesh(pid, sid)
        sp = self.st.processing.scan(pid, sid)
        out = sp.result_dir / "lighter.stl"

        def run(ctx: Any) -> dict:
            try:
                L = lighten(V, F, c.result, c.material, progress=self._progress(ctx, 0.0, 0.95), **opts)
            except ValueError as e:
                raise self._engine_words(e) from e
            ctx.check()
            ctx.progress(0.96, "writing the STL file")
            tmp = out.with_name(".lighter-writing.stl")
            write_stl(tmp, L.V, L.F)
            tmp.replace(out)
            ans = {"version": c.version, "summary": L.summary, "options": opts, "file": out.name,
                   "bytes": out.stat().st_size}
            with self._lock:
                self._light[(pid, sid)] = ans
            return {"project_id": pid, "scan_id": sid, **ans}

        return self.st.jobs.submit("stress_lighten", run, message="Queued: make it lighter",
                                   meta={"project_id": pid, "scan_id": sid})

    def lighter(self, pid: str, sid: str) -> dict:
        self._need_on()
        with self._lock:
            a = self._light.get((pid, sid))
        if a is None:
            raise ApiError(404, "This scan has no lighter part yet.", "Run \"Make it lighter\" first.")
        return a

    def lighter_file(self, pid: str, sid: str) -> tuple[bytes, str]:
        from ohs.server.cad import _file_stem

        self.lighter(pid, sid)
        p = self.st.processing.scan(pid, sid).result_dir / "lighter.stl"
        if not p.is_file():
            raise ApiError(404, "The lighter part's file is not there any more.", "Run \"Make it lighter\" again.")
        scan = self.st.projects.scan_entry(pid, sid)
        return p.read_bytes(), _file_stem(scan.get("name") or scan.get("id")) + "-lighter.stl"
