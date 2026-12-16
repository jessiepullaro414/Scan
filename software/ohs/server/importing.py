"""Import a scan made by another scanner (APP_API.md "Import a scan"): a mesh or a point cloud (PLY, OBJ or STL, as
Creality Scan, Revopoint, Einstar and the like export them) becomes a scan of the project, so the viewer, measuring,
aligning, the comparison with a CAD model, editing and the downloads work on it as on a scan made here.

**Upload** as a reference model's (:mod:`ohs.server.reference`, "Upload without multipart"): the file is the raw
request body of ``POST /api/projects/{pid}/scans/import?name=<the file's name>&unit=<auto|mm|cm|m|in>``, the name's
last part only, its extension says the format; the same limit (:data:`MAX_BYTES`, 100 MB), a larger body read to its
end and dropped (413).

**Units.** The engine works in mm. ``unit=mm|cm|m|in`` scales by that unit, whatever size it gives. ``auto`` takes the
file's numbers as mm only when its longest side is :data:`PLAUSIBLE_MM` in them; else it is not guessed: 422 with
``choose_unit: true``, saying how large the part is in each unit. The size in mm (``size_mm``, ``size_text``) and whether
the unit was assumed are kept in the scan's entry (``imported``) and said after every import, in the scan's notes and in
the report document.

**Cleaning, thin parts kept.** A part can be a fraction of a millimetre thick, so nothing here merges or removes
geometry by a distance: vertices are welded only where their numbers are exactly equal (an STL repeats each corner
per triangle; welding with a tolerance would join the two sides of a thin plate), and a face is dropped only when its
area is exactly zero (a line or a point). There is no limit that grows with the part's size: one stray point far away
would then take real small faces with it. Faces with a corner that is not a number, or that is not in the file, are
dropped, and so are points no face uses; each is counted by its own reason. Vertex colours of a PLY mesh are kept in
``result/mesh.ply``; an OBJ's, and a point cloud's, are not, which is said.

**A point cloud** (no faces) is meshed with :func:`ohs.track.export.poisson_mesh` at a detail near the cloud's own
point spacing, and the scan says ``points_only`` and ``cell_mm``; Poisson closes walls thinner than about two of its
cells, which the dialog says before the import and the notes after it, with the size. When no surface can be made the
import is refused, and so is a cloud of more than :data:`POINTS_MAX` points: nothing is thinned out silently. Measured
2026-12-15 on 4 threads: 400,000 points without normals 42 s and 0.9 GB, 1,000,000 with normals 44 s and 1.9 GB.

**On disk** as a merged scan's (``merged_from``): only ``result/`` (``mesh.ply``, ``mesh.stl``, ``mesh.obj`` when
``[process] export`` asks for it, a small ``report.json``), no recording; status ``processed``. Everything that makes
the mesh again from the frames, or merges the frames, refuses it with :data:`NO_RECORDING`. The files are made in
``<project>/.import/<token>`` and the scan is added in one step (:meth:`ohs.server.projects.ProjectStore.add_result_scan`):
a full disk leaves no half-made scan. Work folders a crash left are removed at the next start and the next import.
"""
from __future__ import annotations

import errno
import json
import logging
import math
import secrets
import shutil
import time
from pathlib import Path
from typing import Any, AsyncIterator

import numpy as np

from ohs.server.projects import IMPORTED_NO_RECORDING
from ohs.server.protocol import ApiError, jsonable
from ohs.server.reference import MAX_BYTES as REFERENCE_MAX_BYTES

__all__ = ["ImportManager", "MAX_BYTES", "NO_RECORDING", "SUFFIXES", "UNITS"]

log = logging.getLogger(__name__)

SUFFIXES = (".ply", ".obj", ".stl")
#: mm per unit of the file's numbers
UNITS: dict[str, float] = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}
UNIT_WORDS = {"mm": "millimetres", "cm": "centimetres", "m": "metres", "in": "inches"}
MAX_BYTES = REFERENCE_MAX_BYTES  # the same limit as a reference model's (module docstring)
#: unit=auto takes the numbers as mm when the part's longest side is this many of them; outside, the user is asked
PLAUSIBLE_MM = (10.0, 2000.0)
SIZE_MIN_MM, SIZE_MAX_MM = 1e-3, 1e7  # outside these the result is no part, whatever the unit
POINTS_MIN = 30  # a point cloud needs at least this many points to make a surface from
#: the most points a surface is made from: without normals (they are estimated and turned the same way), and with them
POINTS_MAX = {False: 400_000, True: 1_000_000}
LEFT_OVER_S = 3600.0  # a work folder this old is from a run that ended in the middle
POISSON_DEPTH = (8, 10)  # the Poisson grid's depth: from the point spacing, within these
NO_RECORDING = IMPORTED_NO_RECORDING  # the reason every step that needs a recording gives for an imported scan

_HINT_FORMAT = "Export the scan from the other scanner's software as PLY, OBJ or STL, and import that file."


def _bad(detail: str, hint: str = _HINT_FORMAT, **extra: Any) -> ApiError:
    return ApiError(422, detail, hint, extra=extra or None)


def _mm(x: float) -> str:
    """A length in mm for reading: "1,500", "40", "0.9", "0.04"."""
    return f"{x:,.0f}" if x >= 100 else f"{x:.3g}"


def size_words(size_mm: Any) -> str:
    return " × ".join(_mm(float(x)) for x in size_mm) + " mm"


def check_name(name: Any) -> tuple[str, str]:
    """``(the clean name, its extension)``: the name's last part only (never used as a path); 422 for another format."""
    from ohs.server.reference import clean_file_name

    try:
        clean = clean_file_name(name)
    except ApiError as e:
        raise _bad(e.detail) from None
    ext = Path(clean).suffix.lower()
    if ext not in SUFFIXES:
        what = f"a {ext[1:].upper()} file" if ext else "a file without an extension"
        raise _bad(f"The file “{clean}” is {what}: a scan can be imported from a PLY, OBJ or STL file only.")
    return clean, ext


def check_unit(unit: Any) -> str:
    u = str(unit or "auto").strip().lower()
    u = {"inch": "in", "inches": "in", "millimetres": "mm", "metres": "m", "centimetres": "cm"}.get(u, u)
    if u != "auto" and u not in UNITS:
        raise _bad("The unit the page sent is not one the app knows, so nothing was imported.",
                   "Choose Auto, mm, cm, m or inch, then import the file again.")
    return u


def read_geometry(path: Path, ext: str, label: str) -> dict:
    """The file's vertices, faces (``(0, 3)`` for a point cloud), normals and colours (None when it has none), in its
    own numbers. 422 in words for a file that cannot be read."""
    from ohs.track.export import _load_obj, _load_stl, load_ply

    try:
        if ext == ".ply":
            d = load_ply(path)
            V, F, N, C = d["vertices"], d["faces"], d["normals"], d["colors"]
            has_colors = C is not None
        elif ext == ".obj":
            V, F, N = _load_obj(path)
            C = None
            has_colors = _obj_has_colors(path)
        else:
            V, F = _load_stl(path)
            N = C = None
            has_colors = False
    except Exception:  # noqa: BLE001 (a broken file can fail anywhere in a reader)
        log.warning("import: %s could not be read as %s", label, ext, exc_info=True)
        raise _bad(f"The file “{label}” could not be read as a {ext[1:].upper()} file: it may be damaged, or saved in a form "
                   "the app does not read.") from None
    V = np.asarray(V, dtype=np.float64).reshape(-1, 3)
    F = np.zeros((0, 3), dtype=np.int64) if F is None else np.asarray(F, dtype=np.int64).reshape(-1, 3)
    N = None if N is None or len(N) != len(V) else np.asarray(N, dtype=np.float64).reshape(-1, 3)
    C = None if C is None or len(C) != len(V) else np.asarray(C, dtype=np.uint8).reshape(-1, 3)
    return {"V": V, "F": F, "N": N, "C": C, "has_colors": has_colors}


def _obj_has_colors(path: Path) -> bool:
    """Whether the first vertex line has a colour after its position (``v x y z r g b``)."""
    with open(path, encoding="ascii", errors="replace") as fh:
        for line in fh:
            if line.startswith("v "):
                return len(line.split()) >= 7
    return False


def clean_mesh(V: np.ndarray, F: np.ndarray, C: np.ndarray | None) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, dict]:
    """Weld exactly equal vertices, drop faces without area and what is not usable (module docstring, "Cleaning").
    ``(V, F, C, notes)`` in the file's own numbers; ``notes``: how many of each were dropped."""
    from ohs.mesh.topology import compact, face_areas

    n_in = len(F)
    inside = np.all((F >= 0) & (F < len(V)), axis=1)
    F = F[inside]
    finite = np.all(np.isfinite(V), axis=1)
    numbers = np.all(finite[F], axis=1)
    F = F[numbers]
    unused = int(finite.sum()) - len(np.unique(F.reshape(-1)))
    # exact weld: only identical numbers become one vertex (no distance, so the sides of a thin wall stay apart)
    U, first, inv = np.unique(V, axis=0, return_index=True, return_inverse=True)
    F = inv.reshape(-1)[F]
    C = C[first] if C is not None else None
    area = face_areas(U, F) if len(F) else np.zeros(0)
    good = area > 0  # exactly none: a sliver, however thin, is the file's own surface and stays
    F = F[good]
    V2, F2, idx = compact(U, F)
    C2 = C[idx] if C is not None else None
    notes = {"faces_in": n_in, "zero_area": int((~good).sum()), "outside": int((~inside).sum()),
             "not_numbers": int((~numbers).sum()), "unused_points": unused}
    return V2, F2, C2, notes


def pick_unit(size: float, unit: str, label: str) -> tuple[str, bool]:
    """``(unit, assumed)`` for a part whose longest side is ``size`` in the file's own numbers (module docstring,
    "Units"); 422 when the unit has to be chosen, or the size is no part's."""
    hint = "Check that this is the right file, then import it again."
    if unit != "auto":
        mm = size * UNITS[unit]
        if not (math.isfinite(mm) and SIZE_MIN_MM <= mm <= SIZE_MAX_MM):
            raise _bad(f"Read in {UNIT_WORDS[unit]}, the part in “{label}” would be {mm:.3g} mm long: far too "
                       f"{'large' if mm > 1 else 'small'} to be a part.", "Choose another unit, or check that this is the "
                       "right file.", choose_unit=True)
        return unit, False
    if not (math.isfinite(size) and size * UNITS["m"] >= SIZE_MIN_MM):
        raise _bad(f"The file “{label}” is far too small to be a part ({size:.3g} long in its own numbers): no unit makes a "
                   "part of it.", hint)
    if size > SIZE_MAX_MM:
        raise _bad(f"The file “{label}” is far too large to be a part ({size:.3g} long in its own numbers): no unit makes a "
                   "part of it.", hint)
    lo, hi = PLAUSIBLE_MM
    if lo <= size <= hi:
        return "mm", True
    each = ", ".join(f"{_mm(size * f)} mm if they are {UNIT_WORDS[u]}" for u, f in UNITS.items())
    raise _bad(f"The file “{label}” does not say its unit, and its size does not tell. The part's longest side is {each}.",
               "Choose the unit it was saved in, then press Import again.", choose_unit=True)


def mesh_points(P: np.ndarray, N: np.ndarray | None, label: str) -> tuple[np.ndarray, np.ndarray, float]:
    """A surface from a point cloud (mm): ``(V, F, cell_mm)``; 422 when none can be made."""
    from ohs.track.export import _median_spacing, poisson_mesh

    if len(P) < POINTS_MIN:
        raise _bad(f"The file “{label}” holds only {len(P)} points and no faces: too few to make a surface from.",
                   "Export the scan as a mesh (with faces) from the other scanner's software, and import that file.")
    most = POINTS_MAX[N is not None]
    if len(P) > most:
        raise _bad(f"The file “{label}” holds only points, {len(P):,} of them: more than the {most:,} the app can make a "
                   "surface from" + ("." if N is not None else " when the file has no directions (normals) for them."),
                   "Export the scan as a mesh (with faces) from the other scanner's software, which also keeps thin walls "
                   "best, or export it with fewer points.")
    try:
        extent = float(np.max(P.max(axis=0) - P.min(axis=0)))
        spacing = max(_median_spacing(P), 1e-9)
        depth = int(np.clip(math.ceil(math.log2(max(1.1 * extent / spacing, 2.0))), *POISSON_DEPTH))
        V, F, _ = poisson_mesh(P, N, depth=depth)
    except Exception:  # noqa: BLE001 (open3d missing, or a cloud Poisson cannot use)
        log.warning("import: no surface could be made from the points of %s", label, exc_info=True)
        raise _bad(f"The file “{label}” holds only points (no faces), and a surface could not be made from them.",
                   "Export the scan as a mesh (with faces) from the other scanner's software, and import that file.") from None
    if len(F) == 0:
        raise _bad(f"The file “{label}” holds only points (no faces), and the surface made from them came out empty.",
                   "Export the scan as a mesh (with faces) from the other scanner's software, and import that file.")
    return V, F, 1.1 * extent / 2 ** depth


class ImportManager:
    """``POST /api/projects/{pid}/scans/import`` (module docstring)."""

    def __init__(self, st: Any) -> None:
        self.st = st
        self.max_bytes = MAX_BYTES
        root = Path(st.projects.root)
        for d in root.iterdir() if root.is_dir() else ():
            self._clear_left_over(d / ".import")

    @staticmethod
    def _clear_left_over(folder: Path) -> None:
        """Remove the work folders a run that ended in the middle left in ``folder``, and ``folder`` when empty."""
        try:
            for d in list(folder.iterdir()) if folder.is_dir() else ():
                if time.time() - d.stat().st_mtime > LEFT_OVER_S:
                    shutil.rmtree(d, ignore_errors=True)
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError as e:
            log.info("import: %s could not be tidied: %s", folder, e)

    async def upload(self, pid: str, name: Any, unit: Any, length: str | None, chunks: AsyncIterator[bytes]) -> dict:
        import asyncio

        clean, ext = check_name(name)
        u = check_unit(unit)
        self.st.projects.get(pid)  # 404 before the body is kept
        limit = int(self.max_bytes)
        try:
            too_big = length is not None and int(length) > limit
        except ValueError:
            too_big = False
        buf = bytearray()
        n = 0
        async for c in chunks:
            n += len(c)
            if too_big or n > limit:  # read to the end and dropped: the client is not cut off mid-send
                too_big = True
                buf = bytearray()
                continue
            buf += c
        if too_big:
            raise ApiError(413, f"The file is larger than {limit / 2**20:g} MB, the most a scan to import may be.",
                           "Export it from the other scanner's software with fewer triangles, or as binary PLY or STL "
                           "rather than text.")
        if not buf:
            raise _bad("The file is empty.")
        return await asyncio.to_thread(self.add, pid, clean, ext, u, bytes(buf))

    def add(self, pid: str, clean: str, ext: str, unit: str, data: bytes) -> dict:
        """Read, clean and add the file as a new scan; returns the new ``Scan``."""
        from ohs.server.projects import report_summary

        work = self.st.projects.project_dir(pid) / ".import" / secrets.token_hex(5)
        res = work / "result"
        self._clear_left_over(work.parent)
        try:
            res.mkdir(parents=True)
            src = work / f"file{ext}"
            src.write_bytes(data)
            info, warnings = self._make(src, ext, clean, unit, res)
            src.unlink()
            report = {"source": f"Imported from {clean}", "imported": info,
                      "mesh": {"vertices": info["n_vertices"], "triangles": info["n_faces"], "empty": False},
                      "warnings": warnings}
            (res / "report.json").write_text(json.dumps(jsonable(report), indent=1), encoding="utf-8")
            with self.st._lock:
                scan = self.st.projects.add_result_scan(pid, Path(clean).stem.strip() or clean, res,
                                                        report=report_summary(report), imported=info)
        except OSError as e:
            log.warning("import of %s into %s failed: %s", clean, pid, e)
            raise ApiError(507 if e.errno == errno.ENOSPC else 500,
                           "The scan could not be saved, so nothing was imported."
                           + (" The disk is full." if e.errno == errno.ENOSPC else ""),
                           "Free some space on the disk the projects are on, then import the file again."
                           if e.errno == errno.ENOSPC else "Check that the disk the projects are on has room and can be "
                           "written to, then import the file again.") from None
        finally:
            shutil.rmtree(work, ignore_errors=True)
            self._clear_left_over(work.parent)
        log.info("imported %s (%s, %d triangles) into project %s as scan %s", clean, info["unit"], info["n_faces"], pid,
                 scan["id"])
        return scan

    def _make(self, src: Path, ext: str, label: str, unit: str, res: Path) -> tuple[dict, list[str]]:
        """Read ``src``, clean it, scale it to mm (meshing a point cloud) and write the result files into ``res``."""
        from ohs.track.export import _as_colors, _write_ply, save_mesh, write_stl

        g = read_geometry(src, ext, label)
        V, F, N, C = g["V"], g["F"], g["N"], g["C"]
        warnings: list[str] = []
        points_only = len(F) == 0
        if points_only:
            keep = np.all(np.isfinite(V), axis=1)
            if N is not None:
                keep &= np.all(np.isfinite(N), axis=1)
            V, N = V[keep], (N[keep] if N is not None else None)
            if N is not None and not np.all(np.linalg.norm(N, axis=1) > 0):  # some points without one: estimated
                N = None
            if not np.all(keep):
                warnings.append(f"{int((~keep).sum()):,} points whose position or direction is not a number were left out.")
            V, first = np.unique(V, axis=0, return_index=True)  # exact duplicates only
            N = N[first] if N is not None else None
            if not len(V):
                raise _bad(f"The file “{label}” holds no points and no faces: there is nothing to import.")
        else:
            V, F, C, notes = clean_mesh(V, F, C)
            if not len(F):
                raise _bad(f"The file “{label}” holds no usable faces: every triangle is a line or a point, or has a corner "
                           "that is not in the file.", "Check that this is the right file, then import it again.")
            why = [f"{notes[k]:,} {w}" for k, w in (("zero_area", "had no area (a line or a point)"),
                                                    ("outside", "pointed to points not in the file"),
                                                    ("not_numbers", "had a corner that is not a number")) if notes[k]]
            if why:
                n = notes["zero_area"] + notes["outside"] + notes["not_numbers"]
                warnings.append(f"{n:,} of the file's {notes['faces_in']:,} faces were left out: {', '.join(why)}.")
            if notes["unused_points"]:
                warnings.append(f"{notes['unused_points']:,} points that belong to no face were left out.")
        sides = V.max(axis=0) - V.min(axis=0)
        u, assumed = pick_unit(float(sides.max()), unit, label)
        size_mm = [round(float(x) * UNITS[u], 4) for x in sides]
        size_text = (f"The part is {size_words(size_mm)}, "
                     + (f"with the file's numbers read as {UNIT_WORDS[u]} (it does not say its unit). If that size is wrong, "
                        "import the file again and choose its unit." if assumed else
                        f"with the file's numbers read in {UNIT_WORDS[u]}, as chosen."))
        warnings.insert(0, size_text)
        V = V * UNITS[u]
        n_points = len(V)
        cell = None
        if g["has_colors"] and (points_only or C is None):
            warnings.append("The file's colours were not kept: the app keeps those of a PLY file with faces only.")
        if points_only:
            V, F, cell = mesh_points(V, None if N is None else N, label)
            C = None
            warnings.append(f"The file held only points ({n_points:,} of them, no faces): the surface was made from them "
                            f"at a detail of about {cell:.2g} mm, and surface far from the points was trimmed. Walls "
                            f"thinner than about {2 * cell:.2g} mm may have come out closed; import the scan as a mesh "
                            "(with faces) to keep them as they were.")
        info = {"file": label, "format": ext[1:], "unit": u, "unit_assumed": assumed, "points_only": points_only,
                "size_mm": size_mm, "size_text": size_text, "n_vertices": int(len(V)), "n_faces": int(len(F))}
        if points_only:
            info.update(n_points=int(n_points), cell_mm=float(f"{cell:.3g}"))
        mesh = res / "mesh.ply"
        if C is not None:  # the PLY writer keeps vertex colours (no other format has a place for them)
            _write_ply(mesh, V, F, None, _as_colors(C, len(V)))
        else:
            save_mesh(mesh, V, F)
        write_stl(res / "mesh.stl", V, F)
        if "obj" in self.st.processing._formats():
            save_mesh(res / "mesh.obj", V, F)
        return info, warnings
