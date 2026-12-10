"""A section written as a DXF drawing at 1:1 in mm (FEATURE_PLAN I1): our own small writer.

It writes a :class:`~ohs.mesh.section.Section` (:mod:`ohs.mesh.section`): each line of the cut in
the plane's own 2D coordinates (``u`` to the right, ``v`` up, mm), nothing else.

**The version: DXF R12, ASCII** (``$ACADVER AC1009``). It is the version every CAD and CAM
program reads, old and new, because it needs no object handles, classes or dictionaries: a header,
the line types, the layers and the entities are the whole file. Newer versions (R2000 and later)
can only be read reliably when that whole object structure is right as well, which a writer of a
few lines cannot promise and the tests here could not show. What R12 lacks is a units variable:
the header still declares millimetres, as ``$INSUNITS 4`` (millimetres, what R2000 and later and
FreeCAD, LibreCAD and others read) and ``$MEASUREMENT 1`` (metric); an R12-only reader skips both
and takes the numbers as they are, which are millimetres at 1:1.

**Entities.** Each stretch of a line (:meth:`~ohs.mesh.section.SectionLine.stretches`) is one
``POLYLINE`` (with its ``VERTEX`` entities and a ``SEQEND``), on layer :data:`LAYER_MEASURED`
(continuous) or :data:`LAYER_NOT_MEASURED` (dashed, red): where the cut runs over faces that hole
filling made up. A closed line over one kind of face is one closed polyline (flag 70 = 1); a closed
line with both kinds is several open polylines that meet end to end. R12's ``POLYLINE`` rather
than ``LWPOLYLINE``, which only came with R14. The vertices' z is 0: the drawing is the plane.

**Fitted sections** (FEATURE_PLAN X2, :mod:`ohs.mesh.section_fit`): with ``fitted=``, the lines,
arcs and circles found are written as R12's own ``LINE``, ``ARC`` and ``CIRCLE`` entities on layer
:data:`LAYER_FITTED` (blue); the stretches kept as measured stay polylines on
:data:`LAYER_MEASURED`, the not-measured ones on :data:`LAYER_NOT_MEASURED`, as above. An ``ARC``
runs counter-clockwise from its start angle to its end angle (degrees, from the drawing's x axis);
an arc the line runs clockwise is written with its ends swapped. A fit may smooth over detail
smaller than its line's ``detail_mm``, so the whole cut as measured is written as well, on layer
:data:`LAYER_CUT` (continuous, grey): every stretch as the plain file's polyline, same points and Z;
hide FITTED and the file shows exactly the plain download. The fit's tolerance and detail sentence
(``tolerance_text`` of the cut's longest line) come first as DXF comments (group code 999), which
readers skip. Without ``fitted`` the file is byte for byte what it was before.

**A row of sections** (:func:`dxf_row_text`, :func:`ohs.mesh.section_fit.section_row`): one file,
every cut in the plane's own 2D axes (which all cuts share) with its distance along the normal as
Z: the polylines' elevation and vertices, the lines' ends and the arcs' and circles' centres. The
entities keep the default extrusion (0, 0, 1), so Z is a plain height and no arbitrary-axis
algorithm is needed to read them. A cut that misses the part adds nothing.

**Numbers** are written with 9 decimals (a nanometre), trailing zeros dropped; the same section
gives a byte-identical file (no time stamp, no handles). The file is plain ASCII with ``\\n`` line
ends.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

__all__ = ["dxf_text", "write_dxf", "dxf_row_text", "write_dxf_row", "LAYER_MEASURED", "LAYER_NOT_MEASURED",
           "LAYER_FITTED", "LAYER_CUT", "DXF_VERSION"]

DXF_VERSION = "AC1009"  # R12
LAYER_MEASURED = "MEASURED"
LAYER_NOT_MEASURED = "NOT_MEASURED"
LAYER_FITTED = "FITTED"  # lines, arcs and circles fitted to the cut (only with fitted=)
LAYER_CUT = "CUT"  # the whole cut as measured, beside the fit (only with fitted=)
_DASH_MM = (2.0, -1.0)  # the dashed line type: 2 mm dash, 1 mm gap
_LAYERS = (("0", 7, "CONTINUOUS"), (LAYER_MEASURED, 7, "CONTINUOUS"), (LAYER_NOT_MEASURED, 1, "DASHED"))
_LAYERS_FITTED = _LAYERS + ((LAYER_FITTED, 5, "CONTINUOUS"), (LAYER_CUT, 8, "CONTINUOUS"))
_COMMENT_CHARS = 180  # a 999 comment line is at most this long (readers cut long ones near 190)


def _num(x) -> str:
    """A number with up to 9 decimals, trailing zeros dropped (``12.5``, ``3.0``, never ``-0.0``)."""
    s = f"{float(x):.9f}".rstrip("0")
    s = s + "0" if s.endswith(".") else s
    return "0.0" if s == "-0.0" else s


class _Out:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, code: int, value) -> None:
        self.lines.append(f"{code:>3}")
        self.lines.append(value if isinstance(value, str) else _num(value) if isinstance(value, float) else str(value))

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _header(w: _Out, bbox, z=(0.0, 0.0)) -> None:
    w(0, "SECTION")
    w(2, "HEADER")
    w(9, "$ACADVER")
    w(1, DXF_VERSION)
    w(9, "$INSUNITS")
    w(70, 4)  # millimetres
    w(9, "$MEASUREMENT")
    w(70, 1)  # metric
    lo = (0.0, 0.0) if bbox is None else (float(bbox[0]), float(bbox[1]))
    hi = (0.0, 0.0) if bbox is None else (float(bbox[2]), float(bbox[3]))
    for name, (x, y), zz in (("$EXTMIN", lo, z[0]), ("$EXTMAX", hi, z[1])):
        w(9, name)
        w(10, x)
        w(20, y)
        w(30, float(zz))
    w(0, "ENDSEC")


def _tables(w: _Out, layers=_LAYERS) -> None:
    w(0, "SECTION")
    w(2, "TABLES")
    w(0, "TABLE")
    w(2, "LTYPE")
    w(70, 2)
    for name, text, pattern in (("CONTINUOUS", "Solid line", ()), ("DASHED", "Dashed __ __ __", _DASH_MM)):
        w(0, "LTYPE")
        w(2, name)
        w(70, 0)
        w(3, text)
        w(72, 65)
        w(73, len(pattern))
        w(40, float(sum(abs(p) for p in pattern)))
        for p in pattern:
            w(49, float(p))
    w(0, "ENDTAB")
    w(0, "TABLE")
    w(2, "LAYER")
    w(70, len(layers))
    for name, color, ltype in layers:
        w(0, "LAYER")
        w(2, name)
        w(70, 0)
        w(62, color)
        w(6, ltype)
    w(0, "ENDTAB")
    w(0, "ENDSEC")


def _polyline(w: _Out, layer: str, P, closed: bool, z: float = 0.0) -> None:
    z = float(z)
    w(0, "POLYLINE")
    w(8, layer)
    w(66, 1)  # vertices follow
    w(10, 0.0)
    w(20, 0.0)
    w(30, z)  # the elevation
    w(70, 1 if closed else 0)
    for x, y in P:
        w(0, "VERTEX")
        w(8, layer)
        w(10, float(x))
        w(20, float(y))
        w(30, z)
    w(0, "SEQEND")
    w(8, layer)


def _xyz(w: _Out, base: int, p, z: float) -> None:
    w(base, float(p[0]))
    w(base + 10, float(p[1]))
    w(base + 20, float(z))


def _fitted(w: _Out, fitted, z: float) -> None:
    """The pieces of a fitted section (:class:`ohs.mesh.section_fit.FittedSection`) at height ``z``."""
    for fl in fitted.lines:
        for p in fl.pieces:
            if p.kind == "line":
                w(0, "LINE")
                w(8, LAYER_FITTED)
                _xyz(w, 10, p.start, z)
                _xyz(w, 11, p.end, z)
            elif p.kind == "circle":
                w(0, "CIRCLE")
                w(8, LAYER_FITTED)
                _xyz(w, 10, p.center, z)
                w(40, float(p.radius_mm))
            elif p.kind == "arc":
                a0, a1 = (p.start_deg, p.end_deg) if p.ccw else (p.end_deg, p.start_deg)
                w(0, "ARC")
                w(8, LAYER_FITTED)
                _xyz(w, 10, p.center, z)
                w(40, float(p.radius_mm))
                w(50, float(a0) % 360.0)
                w(51, float(a1) % 360.0)
            else:
                _polyline(w, LAYER_NOT_MEASURED if p.kind == "not_measured" else LAYER_MEASURED, p.points, p.closed, z)


def _cut(w: _Out, section, z: float) -> None:
    """The whole cut as measured, on :data:`LAYER_CUT`: the plain file's polylines."""
    for ln in section.lines:
        for P, _filled, closed in ln.stretches():
            _polyline(w, LAYER_CUT, P, closed, z)


def _comments(w: _Out, fits) -> None:
    """The fit's tolerance and promised detail as 999 comments before the first section: the
    sentence of the longest fitted line (and how many lines have another)."""
    lines = [fl for fs in fits for fl in fs.lines]
    w(999, "OpenHandScan fitted section. Layer FITTED: lines, arcs and circles fitted to the cut; "
           "layer CUT: the cut as measured.")
    if not lines:
        return
    main = max(lines, key=lambda fl: fl.n_points)
    text = f"Tolerance {main.tolerance_text}."
    if main.detail_mm > 0:
        text += f" Promised detail: {main.detail_mm:.2g} mm high, {main.detail_width_mm:.2g} mm wide."
    others = sum(fl.tolerance_text != main.tolerance_text for fl in lines)
    if others:
        text += f" (Of the cut's longest line; {others} other lines have their own.)"
    words, line = text.split(), ""
    for word in words:  # ASCII, at most _COMMENT_CHARS a line
        word = word.encode("ascii", "replace").decode("ascii")
        if line and len(line) + 1 + len(word) > _COMMENT_CHARS:
            w(999, line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        w(999, line)


def _check_fitted(section, fitted) -> None:
    if len(fitted.lines) != len(section.lines) or any(
            fl.n_points != len(ln.points) for fl, ln in zip(fitted.lines, section.lines)):
        raise ValueError("the fitted section does not belong to this section (its lines differ)")


def dxf_text(section, *, fitted=None) -> str:
    """The section as DXF R12 text (module docstring). ``fitted``: the section's
    :func:`~ohs.mesh.section_fit.fit_section`, to write its lines, arcs and circles as such; without
    it the text is as it always was."""
    if fitted is not None:
        _check_fitted(section, fitted)
    w = _Out()
    if fitted is not None:
        _comments(w, [fitted])
    _header(w, section.bbox)
    _tables(w, _LAYERS if fitted is None else _LAYERS_FITTED)
    w(0, "SECTION")
    w(2, "BLOCKS")
    w(0, "ENDSEC")
    w(0, "SECTION")
    w(2, "ENTITIES")
    if fitted is None:
        for ln in section.lines:
            for P, filled, closed in ln.stretches():
                _polyline(w, LAYER_NOT_MEASURED if filled else LAYER_MEASURED, P, closed)
    else:
        _cut(w, section, 0.0)
        _fitted(w, fitted, 0.0)
    w(0, "ENDSEC")
    w(0, "EOF")
    return w.text()


def dxf_row_text(row, *, fitted=None) -> str:
    """A row of sections (:class:`~ohs.mesh.section_fit.SectionRow`) as one DXF R12 text: each cut
    in the plane's 2D axes at Z = its offset (module docstring). ``fitted``: the row's
    :func:`~ohs.mesh.section_fit.fit_row`, one per cut, to write lines, arcs and circles."""
    cuts = list(row.cuts)
    if fitted is not None:
        fitted = list(fitted)
        if len(fitted) != len(cuts):
            raise ValueError(f"{len(fitted)} fitted sections for {len(cuts)} cuts")
        for c, fs in zip(cuts, fitted):
            _check_fitted(c.section, fs)
    present = [c for c in cuts if c.section.lines]
    if present:
        B = np.array([c.section.bbox for c in present])
        bbox = np.concatenate([B[:, :2].min(axis=0), B[:, 2:].max(axis=0)])
        z = (min(c.offset_mm for c in present), max(c.offset_mm for c in present))
    else:
        bbox, z = None, (0.0, 0.0)
    w = _Out()
    if fitted is not None:
        _comments(w, fitted)
    _header(w, bbox, z)
    _tables(w, _LAYERS if fitted is None else _LAYERS_FITTED)
    w(0, "SECTION")
    w(2, "BLOCKS")
    w(0, "ENDSEC")
    w(0, "SECTION")
    w(2, "ENTITIES")
    for k, c in enumerate(cuts):
        if fitted is None:
            for ln in c.section.lines:
                for P, filled, closed in ln.stretches():
                    _polyline(w, LAYER_NOT_MEASURED if filled else LAYER_MEASURED, P, closed, c.offset_mm)
        else:
            _cut(w, c.section, c.offset_mm)
            _fitted(w, fitted[k], c.offset_mm)
    w(0, "ENDSEC")
    w(0, "EOF")
    return w.text()


def write_dxf(path, section, *, fitted=None) -> Path:
    """Write :func:`dxf_text` to ``path`` (ASCII); returns the path."""
    path = Path(path)
    path.write_bytes(dxf_text(section, fitted=fitted).encode("ascii"))
    return path


def write_dxf_row(path, row, *, fitted=None) -> Path:
    """Write :func:`dxf_row_text` to ``path`` (ASCII); returns the path."""
    path = Path(path)
    path.write_bytes(dxf_row_text(row, fitted=fitted).encode("ascii"))
    return path
