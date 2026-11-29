"""The scanner measured on reference artefacts: the numbers the accuracy standards use.

``REV2_STUDY.md`` (section D, option D) and ``RESEARCH_PLAN.md`` 4.9.6: scans of a few home
artefacts (a precision ball, two balls on a carbon tube, a flat plate, gauge blocks or a stepped
block, a drilled plate, a long bar) turned into the quantities of VDI/VDE 2634 Part 3 and ISO
10360-13, each beside its reference, so that the scanner can be measured honestly and every later
hardware step shown to help or not. This *follows the method* of those documents; it is not a
claim of conformance to them (a home kit cannot make one).

**The quantities** (:func:`probing_form`, :func:`probing_size`, :func:`centre_distance`,
:func:`flatness`, :func:`step_height`, :func:`diameter`), each a :class:`Result`:

* probing form error (PForm.Sph): the band about a fitted sphere holding all its points (or 95 %),
  minus the ball's own form error;
* probing size error (PSize.Sph): the fitted diameter minus the ball's (with its coat);
* sphere spacing error (SD, DCC): the distance between two fitted sphere centres minus the bar's;
* length measurement error (E, EVol): the same over a long bar, two spheres or two targets (hole
  edges) far apart;
* flatness (DForm.Pla): the band about a fitted plane holding all its points, or 95 % (said which),
  minus the plate's own flatness;
* step height: the distance between two parallel fitted planes (a gauge block's top and the plate
  it stands on, or two steps of a block) minus the block's;
* diameter: a pin's or a hole's fitted diameter (a cylinder, or a hole's edge on the mesh) minus
  the pin gauge's value.

**Each result** has its measured value, the reference, the difference, the reference's own
uncertainty, the fit's ±, the two combined, and a plain verdict. Uncertainties of references are
taken as written on a certificate or estimated for calipers: an *expanded* uncertainty, about
95 % (k = 2). The fits' ± are 1σ (``ohs.measure.fit``), so they enter twice:
``U = sqrt(U_ref^2 + (2 sigma_fit)^2)``. A length reference is corrected to the scan's
temperature, ``L = L0 (1 + alpha (T - T0))`` (:class:`Expansion`, the formula and the coefficient
in the output), and the correction's own uncertainty, ``L0 sqrt((u_alpha (T - T0))^2 + (alpha
u_T)^2)``, joins ``U_ref``.

**The reference must resolve the error** (the study's rule, after Kalinowski et al. 2022: the
reference 5 to 10 times better than the scanner): when ``U_ref`` is not at least
:data:`RESOLVE_RATIO` (5) times smaller than the difference, the difference is not reported as a
number but as "within X", ``X = |difference| + U``: the error is no larger than that (about 95 %),
and the reference cannot say more. Given a ``limit_mm`` (a claimed maximum error) the verdict says
"passes" when ``|difference| + U`` is within it, "fails" when ``|difference| - U`` is beyond it,
and "cannot tell" between (the rule of ISO 14253-1).

**Several positions** (:func:`summarise`): as the standards do, the largest absolute error and the
spread (largest minus smallest), with the mean beside them, never the mean alone; "within" when any
position is.

**Shapes on a scan** (:func:`load_scan`, :func:`fit_shape`). A scan made by the app is read from its
result folder (``result/mesh.ply`` with each vertex's sigma and the filled faces, ``mesh.stl``,
``mesh.obj``, or the point cloud ``laser_points.ply``). A shape is found from a *seed* point and a
*radius*: the measured points within the radius of the seed (vertices only of filled faces, or
without a usable sigma, are not measured and are left out, counted). Then the points that belong to
the shape are kept: the shape is fitted (first on the half of the points nearest it, refitted until
that half stays the same, so that other surface in the region cannot carry the fit away), the points
farther from it than the *shell* are set aside and it is fitted again, until the kept points stay
the same. The shell is ``shell_mm`` when given,
else ``max(SHELL_MIN_MM, SHELL_SPREADS x the points' robust spread)`` (1.4826 x the median absolute
deviation of the distances): wide enough to keep the scan's noise and its tails, which are what the
form error measures, while the bar a ball is glued to, the table, or a gauge block on a plate fall
outside. **Nothing is dropped silently:** the result says how many points were set aside and why,
and warns when the form comes near twice the shell (the band could have been cut by it). The
standard's allowance for outliers (the ISPRS study dropped at most 3 %) is ``outlier_share``, 0 by
default: the points with the largest distances, only those beyond :data:`OUTLIER_SPREADS` robust
spreads, at most that share, counted. A hole's edge is found by the app's own Fit tool
(:func:`ohs.measure.fit_at`, "hole"), and a plane or a cylinder can be grown by it too
(``grow``).

**The ± of a fit on a scan.** The fits take the points as independent; on a scan neighbouring points
err together, so the ± are widened by ``sqrt(N_c)`` from the residuals' own correlation by distance
(:func:`ohs.measure.region.correlated_points`, as the Fit tool does). The fits weigh every point the
same (the scan's sigma holds bias terms that are very uneven on a small round feature,
``ohs.measure.region``, "Weights"); the noise is estimated from the residuals.

Every length is in mm, every temperature in °C. Records have ``to_dict()``; :func:`run` takes a
whole description (``tools/verify_scan.py``) and :func:`report_markdown` writes it up in the style
of ``VALIDATION.md``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ohs.measure.fit import CircleFit, CylinderFit, PlaneFit, SphereFit, fit_cylinder, fit_plane, fit_sphere, form_band
from ohs.measure.relate import PARALLEL_DEG, relate
from ohs.report import numbers as fmt

__all__ = ["Expansion", "Result", "Summary", "ScanData", "ShapeFit", "MATERIALS", "QUANTITIES", "RESOLVE_RATIO",
           "expansion", "probing_form", "probing_size", "centre_distance", "flatness", "step_height", "diameter",
           "summarise", "load_scan", "fit_shape", "run", "report_markdown", "FORMAT_VERSION"]

FORMAT_VERSION = 1  # of run()'s output
RESOLVE_RATIO = 5.0  # the reference's U must be at least this many times smaller than the difference to give a number
COVERAGE = 2.0  # a fit's 1σ times this is its 95 % (the references' U are taken as 95 %)
SHELL_MIN_MM = 0.5  # module docstring: the shell is at least this wide ...
SHELL_SPREADS = 8.0  # ... and at least this many robust spreads of the points' distances to the shape
SHELL_ROUNDS = 10  # fit and keep at most this many times
CORE_SHARE = 0.5  # the robust start fits the share of the region's points nearest the shape ...
CORE_ROUNDS = 10  # ... at most this many times
OUTLIER_SPREADS = 3.0  # an outlier (outlier_share) lies beyond this many robust spreads
FORM_NEAR_SHELL = 0.8  # a form band above this share of twice the shell: a warning that the shell may have cut it
MIN_POINTS = {"sphere": 20, "plane": 20, "cylinder": 30}
TEMPERATURE_U_C = 1.0  # the default uncertainty of the temperature difference, K (a room thermometer)

#: linear expansion coefficients at room temperature, 1/K: (alpha, its uncertainty). Handbook values
#: (rounded, not checked against a datasheet of the parts used): give ``alpha_per_k`` for a known material
MATERIALS: dict[str, tuple[float, float]] = {
    "steel": (11.5e-6, 1.0e-6),  # gauge blocks, bearing steel balls (52100 about 11.9)
    "stainless steel": (16.0e-6, 1.5e-6),
    "aluminium": (23.1e-6, 1.0e-6),
    "brass": (19.0e-6, 1.0e-6),
    "carbon": (0.0, 1.0e-6),  # pultruded carbon tube along its fibres: about -1 to +1 µm/m/K
    "invar": (1.2e-6, 0.5e-6),
    "glass": (9.0e-6, 1.0e-6),  # soda-lime float glass
    "granite": (6.5e-6, 2.0e-6),
    "ceramic": (3.2e-6, 0.5e-6),  # silicon nitride balls
}

#: what each quantity is called: (label, the standards' name)
QUANTITIES: dict[str, tuple[str, str]] = {
    "probing_form": ("Probing form error", "PForm.Sph"),
    "probing_size": ("Probing size error", "PSize.Sph"),
    "sphere_spacing": ("Sphere spacing error", "SD / DCC"),
    "length": ("Length measurement error", "E / EVol"),
    "flatness": ("Flatness (flat form) error", "DForm.Pla"),
    "step_height": ("Step height error", "a staircase, after Kersten"),
    "diameter": ("Diameter error", "against a pin gauge"),
}


def _finite(x, what: str, positive: bool = False, allow_zero: bool = True) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {x!r}") from None
    if not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number, got {x!r}")
    if positive and (v < 0 or (v == 0 and not allow_zero)):
        raise ValueError(f"{what} must be {'positive' if not allow_zero else 'zero or positive'}, got {v:g}")
    return v


# --------------------------------------------------------------------------- the temperature
@dataclass
class Expansion:
    """A reference length taken to the scan's temperature: ``L = L0 (1 + alpha (T - T0))``."""

    length0_mm: float  # as measured at measured_at_c
    material: str | None
    alpha_per_k: float
    alpha_u_per_k: float
    measured_at_c: float  # T0
    temperature_c: float  # T, during the scan
    temperature_u_c: float  # of T - T0
    length_mm: float  # L
    u_mm: float  # the correction's own uncertainty (about 95 %)

    @property
    def correction_mm(self) -> float:
        return self.length_mm - self.length0_mm

    def formula(self) -> str:
        """The formula with its numbers, as the report shows it."""
        what = f"{self.material}, " if self.material else ""
        return (f"L = L0 (1 + α (T − T0)) = {self.length0_mm:.4f} × (1 + {self.alpha_per_k * 1e6:.2f}e-6 × "
                f"({self.temperature_c:.1f} − {self.measured_at_c:.1f})) = {self.length_mm:.4f} mm "
                f"(α = {self.alpha_per_k * 1e6:.2f} ± {self.alpha_u_per_k * 1e6:.2f} µm/m/K, {what}"
                f"T known to ± {self.temperature_u_c:.1f} K: correction {self.correction_mm:+.4f} ± "
                f"{self.u_mm:.4f} mm)")

    def to_dict(self) -> dict:
        return {"length0_mm": self.length0_mm, "material": self.material, "alpha_per_k": self.alpha_per_k,
                "alpha_u_per_k": self.alpha_u_per_k, "measured_at_c": self.measured_at_c,
                "temperature_c": self.temperature_c, "temperature_u_c": self.temperature_u_c,
                "length_mm": self.length_mm, "correction_mm": self.correction_mm, "u_mm": self.u_mm,
                "formula": self.formula()}


def expansion(length0_mm: float, temperature_c: float, *, material: str | None = None, alpha_per_k: float | None = None,
              alpha_u_per_k: float | None = None, measured_at_c: float = 20.0,
              temperature_u_c: float = TEMPERATURE_U_C) -> Expansion:
    """The reference length ``length0_mm`` (measured at ``measured_at_c``) at the scan's
    ``temperature_c``. The coefficient is ``alpha_per_k`` when given, else the ``material``'s
    (:data:`MATERIALS`); its uncertainty ``alpha_u_per_k`` (default the material's, or 1e-6)."""
    L0 = _finite(length0_mm, "the reference length", positive=True, allow_zero=False)
    T = _finite(temperature_c, "the temperature")
    T0 = _finite(measured_at_c, "the temperature the reference was measured at")
    uT = _finite(temperature_u_c, "the temperature's uncertainty", positive=True)
    if alpha_per_k is None:
        if material is None:
            raise ValueError("an expansion needs a material or alpha_per_k")
        key = str(material).strip().lower()
        if key not in MATERIALS:
            raise ValueError(f"unknown material {material!r}: give alpha_per_k, or one of {', '.join(MATERIALS)}")
        a, au = MATERIALS[key]
    else:
        a, au = _finite(alpha_per_k, "alpha_per_k"), 1.0e-6
    if alpha_u_per_k is not None:
        au = _finite(alpha_u_per_k, "alpha_u_per_k", positive=True)
    dT = T - T0
    L = L0 * (1.0 + a * dT)
    u = L0 * math.hypot(au * dT, a * uT)
    return Expansion(L0, None if material is None else str(material), a, au, T0, T, uT, L, u)


# --------------------------------------------------------------------------- results
@dataclass
class Result:
    """One quantity at one position (one scan); see the module docstring."""

    quantity: str  # a key of QUANTITIES
    artefact: str
    position: str  # the scan's name
    measured_mm: float  # what the scan gives (a form band, a diameter, a distance)
    reference_mm: float  # what the artefact is (at the scan's temperature)
    reference_u_mm: float  # its expanded uncertainty (about 95 %), with the expansion's and the coat's
    fit_sigma_mm: float | None  # 1σ of measured_mm from the fits (None: a band has none)
    u_mm: float  # sqrt(reference_u^2 + (2 fit_sigma)^2): the difference's expanded uncertainty
    resolved: bool  # the reference resolves the difference (RESOLVE_RATIO)
    within_mm: float | None  # when not resolved: |difference| + u
    limit_mm: float | None = None
    conformity: str | None = None  # "passes", "fails", "cannot tell" (with a limit)
    notes: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)

    @property
    def difference_mm(self) -> float:
        return self.measured_mm - self.reference_mm

    @property
    def label(self) -> str:
        return QUANTITIES[self.quantity][0]

    def verdict(self) -> str:
        """The plain verdict: the error with its ±, or "within X" when the reference cannot resolve it."""
        d = self.difference_mm
        if self.resolved and self.u_mm == 0:
            s = f"error {fmt.length(d)} (the reference taken as exact, and a band has no ±)"
        elif self.resolved:
            s = f"error {fmt.pm(d, self.u_mm / COVERAGE)} (standard uncertainty; ± {fmt.small(self.u_mm)} mm at 95 %)"
        else:
            s = (f"within ± {fmt.small(self.within_mm)} mm: the reference (± {fmt.small(self.reference_u_mm)} mm) "
                 f"is too coarse to judge a difference of {fmt.small(abs(d))} mm")
        if self.conformity is not None:
            s += f"; {self.conformity} the limit of {fmt.small(self.limit_mm)} mm"
        return s

    def to_dict(self) -> dict:
        return {"quantity": self.quantity, "label": self.label, "standard": QUANTITIES[self.quantity][1],
                "artefact": self.artefact, "position": self.position, "measured_mm": self.measured_mm,
                "reference_mm": self.reference_mm, "difference_mm": self.difference_mm,
                "reference_u_mm": self.reference_u_mm, "fit_sigma_mm": self.fit_sigma_mm, "u_mm": self.u_mm,
                "resolved": self.resolved, "within_mm": self.within_mm, "limit_mm": self.limit_mm,
                "conformity": self.conformity, "verdict": self.verdict(), "notes": list(self.notes),
                "details": self.details}


def _result(quantity: str, artefact: str, position: str, measured: float, reference: float, reference_u: float,
            fit_sigma: float | None, limit_mm: float | None = None, notes=None, details=None) -> Result:
    """A :class:`Result` with the rule of the module docstring applied."""
    ru = _finite(reference_u, "the reference's uncertainty", positive=True)
    u = math.hypot(ru, COVERAGE * fit_sigma) if fit_sigma is not None else ru
    d = float(measured) - float(reference)
    resolved = RESOLVE_RATIO * ru <= abs(d)
    conformity = None
    if limit_mm is not None:
        lim = _finite(limit_mm, "limit_mm", positive=True, allow_zero=False)
        conformity = "passes" if abs(d) + u <= lim else "fails" if abs(d) - u > lim else "cannot tell against"
        limit_mm = lim
    return Result(quantity, artefact, position, float(measured), float(reference), ru,
                  None if fit_sigma is None else float(fit_sigma), float(u), bool(resolved),
                  None if resolved else abs(d) + u, limit_mm, conformity, list(notes or []), dict(details or {}))


def _fit_of(x):
    return x.fit if isinstance(x, ShapeFit) else x


def _shape_details(x) -> dict:
    return x.to_dict() if isinstance(x, ShapeFit) else {"fit": x.to_dict()}


def _shape_notes(x) -> list[str]:
    return list(x.notes) if isinstance(x, ShapeFit) else []


def _band_of(x, band: str) -> tuple[float, str]:
    if band not in ("all", "95"):
        raise ValueError(f"band must be 'all' or '95', got {band!r}")
    f = _fit_of(x)
    if isinstance(f, SphereFit):
        return (f.form_mm if band == "all" else f.form95_mm), band
    if not isinstance(x, ShapeFit) or x.residuals is None:
        raise ValueError("a flatness needs the plane's points (a ShapeFit)")
    return form_band(x.residuals, 1.0 if band == "all" else 0.95), band


def _band_words(band: str) -> str:
    return "the band holding all the points" if band == "all" else "the narrowest band holding 95 % of the points"


def probing_form(sphere, *, form_mm: float = 0.0, form_u_mm: float | None = None, band: str = "all",
                 artefact: str = "sphere", position: str = "", limit_mm: float | None = None) -> Result:
    """Probing form error: the band about the fitted sphere (``band`` "all" or "95") minus the
    ball's own form error ``form_mm`` (its sphericity, with a matt coat's unevenness in
    ``form_u_mm``, which defaults to ``form_mm``). ``sphere``: a :class:`ShapeFit` or a ``SphereFit``."""
    f = _fit_of(sphere)
    if not isinstance(f, SphereFit):
        raise ValueError("a probing form error needs a fitted sphere")
    measured, band = _band_of(sphere, band)
    ref = _finite(form_mm, "form_mm", positive=True)
    ru = ref if form_u_mm is None else _finite(form_u_mm, "form_u_mm", positive=True)
    notes = _shape_notes(sphere) + [f"Form taken as {_band_words(band)} about the fitted sphere; the sphere was seen "
                                    f"over a cap of {f.cap_deg:.0f}°."]
    if ref == 0 and ru == 0:
        notes.append("The ball's own form error and its coat's unevenness were not given: taken as exactly 0.")
    return _result("probing_form", artefact, position, measured, ref, ru, None, limit_mm, notes,
                   {**_shape_details(sphere), "band": band})


def probing_size(sphere, *, diameter_mm: float, diameter_u_mm: float, coat_mm: float = 0.0, coat_u_mm: float = 0.0,
                 expansion_: Expansion | None = None, artefact: str = "sphere", position: str = "",
                 limit_mm: float | None = None) -> Result:
    """Probing size error: the fitted diameter minus the ball's, its coat added (``diameter + 2
    coat``, the coat's uncertainty twice). With ``expansion_`` its length (the diameter) replaces
    ``diameter_mm``."""
    f = _fit_of(sphere)
    if not isinstance(f, SphereFit):
        raise ValueError("a probing size error needs a fitted sphere")
    D = _finite(diameter_mm, "diameter_mm", positive=True, allow_zero=False)
    Du = _finite(diameter_u_mm, "diameter_u_mm", positive=True)
    t = _finite(coat_mm, "coat_mm", positive=True)
    tu = _finite(coat_u_mm, "coat_u_mm", positive=True)
    notes = _shape_notes(sphere)
    expu = 0.0
    if expansion_ is not None:
        D, expu = expansion_.length_mm, expansion_.u_mm
        notes.append("Diameter at the scan's temperature: " + expansion_.formula() + ".")
    ref = D + 2.0 * t
    ru = math.sqrt(Du * Du + (2.0 * tu) ** 2 + expu * expu)
    if t:
        notes.append(f"The coat adds twice its thickness: {fmt.small(D)} + 2 × {fmt.small(t)} = {fmt.small(ref)} mm.")
    if f.cap_deg < 120.0:
        notes.append(f"Only {f.cap_deg:.0f}° of the ball was seen: its radius and its centre along the view are "
                     "strongly coupled, so the size is less certain than on a half ball.")
    return _result("probing_size", artefact, position, f.diameter_mm, ref, ru, f.diameter_sigma_mm, limit_mm, notes,
                   {**_shape_details(sphere), "coat_mm": t, "coat_u_mm": tu,
                    "expansion": None if expansion_ is None else expansion_.to_dict()})


def _centre_and_cov(x) -> tuple[np.ndarray, np.ndarray, str | None]:
    """A shape's centre and its 3 x 3 covariance (mm²), with a note where it is incomplete."""
    f = _fit_of(x)
    if isinstance(f, SphereFit):
        return f.center, f.covariance[:3, :3], None
    if isinstance(f, CircleFit):
        n = f.normal / np.linalg.norm(f.normal)
        cov = (f.center_sigma_mm ** 2 / 2.0) * (np.eye(3) - np.outer(n, n))
        return f.center, cov, "a hole's centre has no ± along its axis: that part of its error is left out"
    raise ValueError("a centre distance needs two spheres or two hole edges")


def centre_distance(a, b, *, length_mm: float, length_u_mm: float, expansion_: Expansion | None = None,
                    quantity: str = "sphere_spacing", artefact: str = "bar", position: str = "",
                    limit_mm: float | None = None) -> Result:
    """Sphere spacing error (``quantity`` "sphere_spacing") or length measurement error
    ("length"): the distance between the centres of ``a`` and ``b`` (fitted spheres, or hole
    edges as targets) minus the reference length (``expansion_`` takes it to the scan's
    temperature). The ± comes from both centres' covariances along the line between them."""
    if quantity not in ("sphere_spacing", "length"):
        raise ValueError(f"quantity must be 'sphere_spacing' or 'length', got {quantity!r}")
    ca, Ca, na = _centre_and_cov(a)
    cb, Cb, nb = _centre_and_cov(b)
    d = cb - ca
    dist = float(np.linalg.norm(d))
    if not dist > 0:
        raise ValueError("the two centres are at one place")
    e = d / dist
    sig = math.sqrt(max(float(e @ (Ca + Cb) @ e), 0.0))
    L0 = _finite(length_mm, "length_mm", positive=True, allow_zero=False)
    Lu = _finite(length_u_mm, "length_u_mm", positive=True)
    notes = _shape_notes(a) + _shape_notes(b)
    notes += sorted({n for n in (na, nb) if n})
    L, expu = L0, 0.0
    if expansion_ is not None:
        L, expu = expansion_.length_mm, expansion_.u_mm
        notes.append("Length at the scan's temperature: " + expansion_.formula() + ".")
    else:
        notes.append("No material given: the bar's expansion with the temperature is not taken into account.")
    return _result(quantity, artefact, position, dist, L, math.hypot(Lu, expu), sig, limit_mm, notes,
                   {"a": _shape_details(a), "b": _shape_details(b), "direction": [float(v) for v in e],
                    "expansion": None if expansion_ is None else expansion_.to_dict()})


def flatness(plane, *, flatness_mm: float = 0.0, flatness_u_mm: float | None = None, band: str = "all",
             artefact: str = "plate", position: str = "", limit_mm: float | None = None) -> Result:
    """Flatness error: the band about the fitted plane (``band`` "all" or "95": the result says
    which) minus the plate's own flatness ``flatness_mm`` (its grade; ``flatness_u_mm`` defaults
    to it). ``plane``: a :class:`ShapeFit` with its points' residuals."""
    if not isinstance(_fit_of(plane), PlaneFit):
        raise ValueError("a flatness needs a fitted plane")
    measured, band = _band_of(plane, band)
    ref = _finite(flatness_mm, "flatness_mm", positive=True)
    ru = ref if flatness_u_mm is None else _finite(flatness_u_mm, "flatness_u_mm", positive=True)
    notes = _shape_notes(plane) + [f"Flatness taken as {_band_words(band)} about the least-squares plane."]
    return _result("flatness", artefact, position, measured, ref, ru, None, limit_mm, notes,
                   {**_shape_details(plane), "band": band})


def step_height(top, base, *, height_mm: float, height_u_mm: float, expansion_: Expansion | None = None,
                artefact: str = "step", position: str = "", limit_mm: float | None = None) -> Result:
    """Step height error: the distance between two parallel fitted planes (within
    ``ohs.measure.relate.PARALLEL_DEG``, from the base's point to the top's, along their mean
    normal: :func:`ohs.measure.relate`) minus the block's height. A coat on both faces cancels."""
    ft, fb = _fit_of(top), _fit_of(base)
    if not (isinstance(ft, PlaneFit) and isinstance(fb, PlaneFit)):
        raise ValueError("a step height needs two fitted planes")
    rel = relate(fb, ft)
    dist = rel.get("distance")
    if dist is None:
        ang = rel.get("angle")
        raise ValueError(f"the two faces are not parallel (within {PARALLEL_DEG:g}°): {ang.value:.2f}° apart; "
                         "a step height needs parallel faces")
    H = _finite(height_mm, "height_mm", positive=True, allow_zero=False)
    Hu = _finite(height_u_mm, "height_u_mm", positive=True)
    notes = _shape_notes(top) + _shape_notes(base)
    expu = 0.0
    if expansion_ is not None:
        H, expu = expansion_.length_mm, expansion_.u_mm
        notes.append("Height at the scan's temperature: " + expansion_.formula() + ".")
    notes.append(f"The faces are {rel.get('angle').value:.2f}° apart; the height is measured from the base's centre "
                 "to the top's along their mean normal.")
    return _result("step_height", artefact, position, dist.value, H, math.hypot(Hu, expu), dist.sigma, limit_mm, notes,
                   {"top": _shape_details(top), "base": _shape_details(base),
                    "expansion": None if expansion_ is None else expansion_.to_dict()})


def diameter(shape, *, diameter_mm: float, diameter_u_mm: float, form: str, coat_mm: float = 0.0,
             coat_u_mm: float = 0.0, artefact: str = "hole", position: str = "", limit_mm: float | None = None) -> Result:
    """Diameter error of a pin (``form`` "pin": a boss, the coat adds twice its thickness) or a hole
    ("hole": the coat takes twice its thickness off): a fitted cylinder's or a hole edge's (circle)
    diameter minus the pin gauge's value."""
    f = _fit_of(shape)
    if not isinstance(f, (CylinderFit, CircleFit)):
        raise ValueError("a diameter needs a fitted cylinder or a hole's edge")
    if form not in ("pin", "hole"):
        raise ValueError(f"form must be 'pin' or 'hole', got {form!r}")
    D = _finite(diameter_mm, "diameter_mm", positive=True, allow_zero=False)
    Du = _finite(diameter_u_mm, "diameter_u_mm", positive=True)
    t = _finite(coat_mm, "coat_mm", positive=True)
    tu = _finite(coat_u_mm, "coat_u_mm", positive=True)
    ref = D + 2.0 * t if form == "pin" else D - 2.0 * t
    notes = _shape_notes(shape)
    if t:
        notes.append(f"The coat {'adds' if form == 'pin' else 'takes off'} twice its thickness: reference "
                     f"{fmt.small(ref)} mm.")
    if isinstance(f, CircleFit):
        notes.append("Read from the hole's edge on the mesh: a fused mesh rounds and shrinks small holes' edges.")
    return _result("diameter", artefact, position, f.diameter_mm, ref, math.hypot(Du, 2.0 * tu), f.diameter_sigma_mm,
                   limit_mm, notes, {**_shape_details(shape), "form": form, "coat_mm": t})


# --------------------------------------------------------------------------- several positions
@dataclass
class Summary:
    """One quantity of one artefact over its positions, as the standards report it."""

    quantity: str
    artefact: str
    n: int
    largest_abs_mm: float  # the largest |difference|
    spread_mm: float  # largest minus smallest difference
    mean_mm: float
    std_mm: float | None  # None with one position
    resolved: bool  # every position resolved
    within_mm: float | None  # not resolved: the largest |difference| + U over the positions
    positions: list[str]
    conformity: str | None = None  # with limits: "passes" when all pass, "fails" when any fails, else "cannot tell against"
    limit_mm: float | None = None

    @property
    def label(self) -> str:
        return QUANTITIES[self.quantity][0]

    def verdict(self) -> str:
        one = self.n == 1
        if self.resolved:
            s = (f"error {fmt.small(self.largest_abs_mm)} mm at the one position" if one else
                 f"largest error {fmt.small(self.largest_abs_mm)} mm, spread {fmt.small(self.spread_mm)} mm "
                 f"over {self.n} positions")
        else:
            s = (f"within ± {fmt.small(self.within_mm)} mm" + ("" if one else " at every position")
                 + ": the reference cannot resolve more")
        if self.conformity is not None:
            s += f"; {self.conformity} the limit of {fmt.small(self.limit_mm)} mm"
        return s

    def to_dict(self) -> dict:
        return {"quantity": self.quantity, "label": self.label, "standard": QUANTITIES[self.quantity][1],
                "artefact": self.artefact, "n": self.n, "largest_abs_mm": self.largest_abs_mm,
                "spread_mm": self.spread_mm, "mean_mm": self.mean_mm, "std_mm": self.std_mm,
                "resolved": self.resolved, "within_mm": self.within_mm, "positions": list(self.positions),
                "conformity": self.conformity, "limit_mm": self.limit_mm, "verdict": self.verdict()}


def summarise(results: list[Result]) -> list[Summary]:
    """One :class:`Summary` per quantity and artefact, in the order they first appear."""
    groups: dict[tuple[str, str], list[Result]] = {}
    for r in results:
        groups.setdefault((r.quantity, r.artefact), []).append(r)
    out = []
    for (q, a), rs in groups.items():
        d = np.array([r.difference_mm for r in rs])
        resolved = all(r.resolved for r in rs)
        within = None if resolved else max(abs(r.difference_mm) + r.u_mm for r in rs)
        conf, lim = None, None
        if all(r.conformity is not None for r in rs):
            lim = max(r.limit_mm for r in rs)
            cs = {r.conformity for r in rs}
            conf = "fails" if "fails" in cs else "passes" if cs == {"passes"} else "cannot tell against"
        out.append(Summary(q, a, len(rs), float(np.abs(d).max()), float(d.max() - d.min()), float(d.mean()),
                           float(d.std(ddof=1)) if len(rs) > 1 else None, resolved, within,
                           [r.position for r in rs], conf, lim))
    return out


# --------------------------------------------------------------------------- shapes on a scan
@dataclass
class ScanData:
    """A scan as the shapes are found on it: its points, which of them are measured, its faces."""

    name: str
    V: np.ndarray  # (N,3) mm
    F: np.ndarray | None  # (M,3), None for a point cloud
    sigma: np.ndarray | None
    filled: np.ndarray | None
    measured: np.ndarray  # (N,) bool: a vertex of a measured face (a mesh), a point with a usable sigma
    spacing_mm: float  # the median edge length (a mesh) or nearest-neighbour distance (a cloud)
    _tree: Any = field(default=None, repr=False)

    def tree(self):
        if self._tree is None:
            from scipy.spatial import cKDTree

            self._tree = cKDTree(self.V)
        return self._tree


def load_scan(path: str | Path, name: str | None = None) -> ScanData:
    """A scan from its file: a mesh (``mesh.ply`` from a result folder, with its sigma and filled
    faces; ``.stl``, ``.obj``) or a point cloud (a ``.ply`` without faces, e.g. ``laser_points.ply``)."""
    from ohs.mesh.confidence import SIGMA_NONE_MM
    from ohs.track.export import load_mesh, load_ply

    path = Path(path)
    if not path.is_file():
        raise ValueError(f"no scan file at {path}")
    suffix = path.suffix.lower()
    sigma = filled = None
    if suffix == ".ply":
        d = load_ply(path)
        V, F, sigma, filled = d["vertices"], d["faces"], d["quality"], d["filled"]
    elif suffix in (".stl", ".obj"):
        V, F, _ = load_mesh(path)
    else:
        raise ValueError(f"{path.name}: a scan must be a .ply, .stl or .obj file")
    V = np.asarray(V, dtype=np.float64).reshape(-1, 3)
    if len(V) == 0:
        raise ValueError(f"{path.name} has no points")
    ok = np.all(np.isfinite(V), axis=1)
    if sigma is not None:
        sigma = np.asarray(sigma, dtype=np.float64).reshape(-1)
        ok &= np.isfinite(sigma) & (sigma > 0) & (sigma < SIGMA_NONE_MM)
    if F is not None and len(F):
        F = np.asarray(F, dtype=np.int64).reshape(-1, 3)
        good_face = ok[F].all(axis=1)
        if filled is not None:
            good_face &= ~np.asarray(filled, dtype=bool).reshape(-1)
        measured = np.zeros(len(V), dtype=bool)
        measured[F[good_face].reshape(-1)] = True
        e = np.concatenate([np.linalg.norm(V[F[:, i]] - V[F[:, (i + 1) % 3]], axis=1) for i in range(3)])
        spacing = float(np.median(e[np.isfinite(e)]))
    else:
        F = None
        measured = ok
        from scipy.spatial import cKDTree

        Q = V[ok][:: max(1, int(ok.sum()) // 20000)]
        dd, _ = cKDTree(V[ok]).query(Q, k=2) if len(Q) > 1 else (np.zeros((1, 2)), None)
        spacing = float(np.median(dd[:, 1]))
    return ScanData(name or path.name, V, F, sigma, filled, measured, spacing)


@dataclass
class ShapeFit:
    """A shape found on a scan: the fit (± widened for points that err together), its points, and
    what was set aside."""

    kind: str  # "sphere", "plane", "cylinder" or "edge" (a hole's edge: a circle)
    fit: SphereFit | PlaneFit | CylinderFit | CircleFit
    n_region: int  # measured points within the radius of the seed (a grown region: its points)
    n_used: int
    residuals: np.ndarray | None  # of the points used (mm, signed), None for a hole's edge
    shell_mm: float | None
    correlated_points: float | None
    notes: list[str] = field(default_factory=list)
    set_aside: dict = field(default_factory=dict)  # why -> how many

    def to_dict(self) -> dict:
        return {"kind": self.kind, "fit": self.fit.to_dict(), "n_region": self.n_region, "n_used": self.n_used,
                "shell_mm": self.shell_mm, "correlated_points": self.correlated_points, "set_aside": dict(self.set_aside),
                "notes": list(self.notes)}


def _distances(kind: str, fit, P: np.ndarray) -> np.ndarray:
    if kind == "sphere":
        return np.linalg.norm(P - fit.center, axis=1) - fit.radius_mm
    if kind == "plane":
        return (P - fit.point) @ fit.normal
    q = P - fit.point
    t = q @ fit.axis
    return np.linalg.norm(q - t[:, None] * fit.axis, axis=1) - fit.radius_mm


def _fitter(kind: str) -> Callable:
    return {"sphere": fit_sphere, "plane": fit_plane, "cylinder": fit_cylinder}[kind]


def _robust_spread(r: np.ndarray) -> float:
    return 1.4826 * float(np.median(np.abs(r - np.median(r))))


def _widen(fit, k: float):
    """``fit`` with its ± values times ``k`` (and a sphere's covariance times ``k^2``)."""
    if isinstance(fit, SphereFit):
        return replace(fit, radius_sigma_mm=fit.radius_sigma_mm * k, center_sigma_mm=fit.center_sigma_mm * k,
                       center_view_sigma_mm=fit.center_view_sigma_mm * k, covariance=fit.covariance * (k * k))
    if isinstance(fit, PlaneFit):
        return replace(fit, normal_sigma_deg=fit.normal_sigma_deg * k, offset_sigma_mm=fit.offset_sigma_mm * k)
    return replace(fit, radius_sigma_mm=fit.radius_sigma_mm * k, axis_sigma_deg=fit.axis_sigma_deg * k,
                   point_sigma_mm=fit.point_sigma_mm * k)


def _keep_on_shape(kind: str, P: np.ndarray, shell_mm: float | None):
    """Fit, set aside the points beyond the shell, fit again, until the kept points stay the same.
    Returns ``(fit, keep mask, shell)``."""
    fitter = _fitter(kind)
    keep = np.ones(len(P), dtype=bool)
    fit = fitter(P)
    # a robust start: refit on the half of the points nearest the shape until that half stays the
    # same, so that a shape is found even where other surface (a table under a ball) is a large share
    # of the region; the shell below then decides on every point again
    for _ in range(CORE_ROUNDS):
        r = np.abs(_distances(kind, fit, P))
        core = r <= np.quantile(r, CORE_SHARE)
        if core.sum() < MIN_POINTS[kind] or np.array_equal(core, keep):
            break
        keep = core
        try:
            fit = fitter(P[keep])
        except ValueError:
            break
    shell = shell_mm
    for _ in range(SHELL_ROUNDS):
        r = _distances(kind, fit, P)
        shell = shell_mm if shell_mm is not None else max(SHELL_MIN_MM, SHELL_SPREADS * _robust_spread(r[keep]))
        new = np.abs(r) <= shell
        if new.sum() < MIN_POINTS[kind]:
            raise ValueError(f"only {int(new.sum())} points lie within {shell:.2f} mm of the fitted {kind}: the seed "
                             "and radius do not pick it out")
        if np.array_equal(new, keep):
            break
        keep = new
        fit = fitter(P[keep])
    return fit, keep, float(shell)


def fit_shape(scan: ScanData, kind: str, seed, radius_mm: float, *, shell_mm: float | None = None,
              outlier_share: float = 0.0, grow: bool = False) -> ShapeFit:
    """Find and fit one shape on ``scan`` (module docstring, "Shapes on a scan"). ``kind``:
    "sphere", "plane", "cylinder", or "edge" (a hole's edge on a mesh, the app's Fit tool).
    ``seed``: a point on or near the shape (mm, the scan's frame: as the viewer shows it);
    ``radius_mm``: how far from it the shape's points are taken. ``grow`` (plane, cylinder, on a
    mesh): grow the region from the face nearest the seed as the Fit tool does, instead."""
    if kind not in ("sphere", "plane", "cylinder", "edge"):
        raise ValueError(f"a shape's fit must be 'sphere', 'plane', 'cylinder' or 'edge', got {kind!r}")
    seed = np.asarray(seed, dtype=np.float64).reshape(-1)
    if seed.shape != (3,) or not np.all(np.isfinite(seed)):
        raise ValueError("seed must be a point [x, y, z] in mm")
    radius = _finite(radius_mm, "radius_mm", positive=True, allow_zero=False)
    share = _finite(outlier_share, "outlier_share", positive=True)
    if share > 0.1:
        raise ValueError(f"outlier_share must be at most 0.1 (10 %), got {share:g}; the standards allow a few per cent")
    if kind == "edge" or grow:
        return _fit_grown(scan, "hole" if kind == "edge" else kind, seed, radius)
    idx = np.asarray(scan.tree().query_ball_point(seed, radius), dtype=np.int64)
    idx = np.sort(idx)
    not_measured = int((~scan.measured[idx]).sum()) if len(idx) else 0
    idx = idx[scan.measured[idx]] if len(idx) else idx
    if len(idx) < MIN_POINTS[kind]:
        raise ValueError(f"only {len(idx)} measured points within {radius:g} mm of the seed {list(seed)}: "
                         f"a {kind} needs at least {MIN_POINTS[kind]}; check the seed and the radius")
    P = scan.V[idx]
    fit, keep, shell = _keep_on_shape(kind, P, shell_mm)
    notes, aside = [], {}
    n_region = len(idx)
    if not_measured:
        aside["not measured"] = not_measured
        notes.append(f"{fmt.whole(not_measured)} points within the radius are not measured (filled faces or no "
                     "sigma) and were left out.")
    off = int((~keep).sum())
    if off:
        aside["off the shape"] = off
        notes.append(f"{fmt.whole(off)} of {fmt.whole(n_region)} points in the region lie farther than "
                     f"{fmt.small(shell)} mm from the fitted {kind} (the bar, the table, glue or stray bits) and were "
                     "set aside.")
    r = _distances(kind, fit, P[keep])
    if share > 0:
        s = _robust_spread(r)
        order = np.argsort(-np.abs(r))
        n_max = int(math.floor(share * len(r)))
        cand = order[:n_max]
        cand = cand[np.abs(r[cand]) > OUTLIER_SPREADS * s]
        if len(cand):
            kidx = np.flatnonzero(keep)
            keep[kidx[cand]] = False
            fit = _fitter(kind)(P[keep])
            r = _distances(kind, fit, P[keep])
            aside["outliers"] = int(len(cand))
            notes.append(f"{len(cand)} outliers (beyond {OUTLIER_SPREADS:g} robust spreads, at most "
                         f"{share:.1%} allowed) were left out, as the standards allow.")
    from ohs.measure.region import correlated_points

    n_c = correlated_points(idx[keep], P[keep], r, scan.spacing_mm)
    fit = _widen(fit, math.sqrt(n_c))
    band = float(r.max() - r.min())
    if band > FORM_NEAR_SHELL * 2.0 * shell:
        notes.append(f"The points' band ({fmt.small(band)} mm) comes near twice the shell ({fmt.small(2 * shell)} mm): "
                     "the shell may have cut it; give a wider shell_mm.")
    return ShapeFit(kind, fit, n_region, int(keep.sum()), r, shell, float(n_c), notes, aside)


def _fit_grown(scan: ScanData, kind: str, seed: np.ndarray, radius: float) -> ShapeFit:
    """A plane, a cylinder or a hole's edge by the app's Fit tool (:func:`ohs.measure.fit_at`) from
    the measured face nearest the seed (within ``radius``)."""
    from ohs.measure.region import fit_at

    if scan.F is None:
        raise ValueError("a hole's edge and a grown region need a mesh, not a point cloud")
    F = scan.F
    good = scan.measured[F].all(axis=1)
    cent = scan.V[F].mean(axis=1)
    dist = np.linalg.norm(cent - seed, axis=1)
    dist[~good] = np.inf
    face = int(np.argmin(dist))
    if not dist[face] <= radius:
        raise ValueError(f"no measured face within {radius:g} mm of the seed {list(seed)}")
    rf = fit_at(scan.V, F, face, seed, kind, sigma=scan.sigma, filled=scan.filled)
    verts = np.unique(F[rf.faces].reshape(-1))
    res = None if kind == "hole" else _distances(kind, rf.fit, scan.V[verts])
    notes = [w if w.endswith(".") else w + "." for w in rf.warnings]
    return ShapeFit("edge" if kind == "hole" else kind, rf.fit, len(verts), len(rf.edge) if kind == "hole" else len(verts),
                    res, None, rf.correlated_points, notes, {})


# --------------------------------------------------------------------------- a whole description
KINDS = ("sphere", "ball_bar", "long_bar", "flat", "step", "pin", "hole")
_DEFAULT_FIT = {"sphere": "sphere", "flat": "plane", "pin": "cylinder", "hole": "edge"}


def _need(d: dict, key: str, where: str):
    if key not in d:
        raise ValueError(f"{where}: {key} is missing")
    return d[key]


def _expansion_of(a: dict, length: float, doc: dict, where: str) -> Expansion | None:
    if a.get("material") is None and a.get("alpha_per_k") is None:
        return None
    if "temperature_c" not in doc:
        raise ValueError(f"{where}: a material is given but the description has no temperature_c")
    return expansion(length, doc["temperature_c"], material=a.get("material"), alpha_per_k=a.get("alpha_per_k"),
                     alpha_u_per_k=a.get("alpha_u_per_k"), measured_at_c=a.get("measured_at_c", 20.0),
                     temperature_u_c=doc.get("temperature_u_c", TEMPERATURE_U_C))


def _shape_spec(spec: Any, where: str) -> dict:
    if not isinstance(spec, dict):
        raise ValueError(f"{where}: a shape is a table with seed and radius_mm")
    return spec


def _fit_spec(scan: ScanData, spec: dict, fit_kind: str, where: str) -> ShapeFit:
    kind = spec.get("fit", fit_kind)
    try:
        return fit_shape(scan, kind, _need(spec, "seed", where), _need(spec, "radius_mm", where),
                         shell_mm=spec.get("shell_mm"), outlier_share=spec.get("outlier_share", 0.0),
                         grow=bool(spec.get("grow", False)))
    except ValueError as e:
        raise ValueError(f"{where}: {e}") from None


def run(doc: dict, base_dir: str | Path = ".", loader: Callable[[Path, str], ScanData] | None = None) -> dict:
    """Every quantity of a description (the format is in ``tools/verify_scan.py``): fits the shapes
    of each scan, computes the results, summarises the positions. Returns plain JSON-able data
    (``format_version``, ``title``, ``temperature_c``, ``results``, ``summaries``, ``failures``,
    ``notes``). A shape that cannot be found is a failure (in words) for that scan, not a stop."""
    if not isinstance(doc, dict):
        raise ValueError("the description must be a table")
    arts = doc.get("artefacts")
    if not isinstance(arts, dict) or not arts:
        raise ValueError("the description has no [artefacts]")
    scans = doc.get("scans")
    if not isinstance(scans, list) or not scans:
        raise ValueError("the description has no [[scans]]")
    for name, a in arts.items():
        if not isinstance(a, dict) or a.get("kind") not in KINDS:
            raise ValueError(f"artefact {name}: kind must be one of {', '.join(KINDS)}")
        if a["kind"] in ("ball_bar", "long_bar"):
            ends = _need(a, "ends", f"artefact {name}")
            if not (isinstance(ends, list) and len(ends) == 2 and all(e in arts for e in ends)):
                raise ValueError(f"artefact {name}: ends must name two other artefacts (spheres or holes)")
            if any(arts[e].get("kind") not in ("sphere", "hole") for e in ends):
                raise ValueError(f"artefact {name}: its ends must be spheres or holes")
    load = loader or (lambda p, n: load_scan(p, n))
    base = Path(base_dir)
    results: list[Result] = []
    failures: list[dict] = []
    notes: list[str] = []
    limits = doc.get("limits", {}) or {}
    for k, s in enumerate(scans):
        pos = str(s.get("name") or f"scan {k + 1}")
        try:
            path = Path(_need(s, "file", f"scan {pos}"))
            scan = load(path if path.is_absolute() else base / path, pos)
        except ValueError as e:
            failures.append({"position": pos, "artefact": None, "why": str(e)})
            continue
        shapes = s.get("shapes", {}) or {}
        fitted: dict[str, ShapeFit] = {}
        for name, spec in shapes.items():
            if name not in arts:
                failures.append({"position": pos, "artefact": name, "why": f"no artefact called {name}"})
                continue
            a = arts[name]
            where = f"scan {pos}, {name}"
            try:
                if a["kind"] == "step":
                    spec = _shape_spec(spec, where)
                    top = _fit_spec(scan, _shape_spec(_need(spec, "top", where), where), "plane", where + " (top)")
                    bot = _fit_spec(scan, _shape_spec(_need(spec, "base", where), where), "plane", where + " (base)")
                    H = float(_need(a, "height_mm", f"artefact {name}"))
                    results.append(step_height(top, bot, height_mm=H, height_u_mm=_need(a, "height_u_mm", name),
                                               expansion_=_expansion_of(a, H, doc, name), artefact=name, position=pos,
                                               limit_mm=limits.get("step_height")))
                    continue
                if a["kind"] in ("ball_bar", "long_bar"):
                    raise ValueError("a bar has no shape of its own: give its ends' shapes")
                sf = _fit_spec(scan, _shape_spec(spec, where), _DEFAULT_FIT[a["kind"]], where)
                fitted[name] = sf
                if a["kind"] == "sphere":
                    results.append(probing_form(sf, form_mm=a.get("form_mm", 0.0), form_u_mm=a.get("form_u_mm"),
                                                band=a.get("band", "all"), artefact=name, position=pos,
                                                limit_mm=limits.get("probing_form")))
                    D = float(_need(a, "diameter_mm", f"artefact {name}"))
                    results.append(probing_size(sf, diameter_mm=D, diameter_u_mm=_need(a, "diameter_u_mm", name),
                                                coat_mm=a.get("coat_mm", 0.0), coat_u_mm=a.get("coat_u_mm", 0.0),
                                                expansion_=_expansion_of(a, D, doc, name), artefact=name, position=pos,
                                                limit_mm=limits.get("probing_size")))
                elif a["kind"] == "flat":
                    results.append(flatness(sf, flatness_mm=a.get("flatness_mm", 0.0),
                                            flatness_u_mm=a.get("flatness_u_mm"), band=a.get("band", "all"),
                                            artefact=name, position=pos, limit_mm=limits.get("flatness")))
                elif a["kind"] in ("pin", "hole") and "diameter_mm" in a:
                    results.append(diameter(sf, diameter_mm=a["diameter_mm"],
                                            diameter_u_mm=_need(a, "diameter_u_mm", name), form=a["kind"],
                                            coat_mm=a.get("coat_mm", 0.0), coat_u_mm=a.get("coat_u_mm", 0.0),
                                            artefact=name, position=pos, limit_mm=limits.get("diameter")))
            except ValueError as e:
                failures.append({"position": pos, "artefact": name, "why": str(e)})
        for name, a in arts.items():
            if a["kind"] not in ("ball_bar", "long_bar"):
                continue
            e1, e2 = a["ends"]
            if e1 not in fitted or e2 not in fitted:
                if e1 in shapes or e2 in shapes:
                    failures.append({"position": pos, "artefact": name,
                                     "why": "both ends must be found in the same scan"})
                continue
            q = "sphere_spacing" if a["kind"] == "ball_bar" else "length"
            try:
                L = float(_need(a, "length_mm", f"artefact {name}"))
                results.append(centre_distance(fitted[e1], fitted[e2], length_mm=L,
                                               length_u_mm=_need(a, "length_u_mm", name),
                                               expansion_=_expansion_of(a, L, doc, name), quantity=q, artefact=name,
                                               position=pos, limit_mm=limits.get(q)))
            except ValueError as e:
                failures.append({"position": pos, "artefact": name, "why": str(e)})
    if "temperature_c" not in doc:
        notes.append("No temperature was written down: no expansion is taken into account.")
    return {"format_version": FORMAT_VERSION, "title": str(doc.get("title", "Verification of the scanner")),
            "date": doc.get("date"), "scanner": doc.get("scanner"), "surface": doc.get("surface"),
            "temperature_c": doc.get("temperature_c"), "temperature_u_c": doc.get("temperature_u_c", TEMPERATURE_U_C),
            "resolve_ratio": RESOLVE_RATIO, "results": [r.to_dict() for r in results],
            "summaries": [s.to_dict() for s in summarise(results)], "failures": failures, "notes": notes}


# --------------------------------------------------------------------------- the write-up
def _mm(x: float | None, d: int = 3) -> str:
    return "–" if x is None else fmt.fixed(x, d)


def report_markdown(out: dict) -> str:
    """:func:`run`'s output as a section in the style of ``VALIDATION.md``."""
    date = f", {out['date']}" if out.get("date") else ""
    lines = [f"## {out['title']} (verification of the scanner{date})", ""]
    head = []
    if out.get("scanner"):
        head.append(f"Scanner: {out['scanner']}.")
    if out.get("surface"):
        head.append(f"Surface: {out['surface']}.")
    t = out.get("temperature_c")
    head.append(f"Temperature {t:.1f} °C (± {out.get('temperature_u_c', TEMPERATURE_U_C):.1f} K)." if t is not None
                else "No temperature written down.")
    head.append(f"Following the method of VDI/VDE 2634 Part 3 and ISO 10360-13 with home artefacts; not a claim of "
                f"conformance. References' ± are taken at about 95 %, the fits' at 1σ (twice that in U). A difference "
                f"the reference cannot resolve (its ± not {out['resolve_ratio']:g} times smaller) is given as "
                "\"within X\", never as a number.")
    lines += [" ".join(head), ""]
    res = out["results"]
    if res:
        lines += ["| quantity | artefact | position | measured | reference | error | U (95 %) | verdict |",
                  "|---|---|---|---|---|---|---|---|"]
        for r in res:
            err = _mm(r["difference_mm"]) if r["resolved"] else f"within ± {fmt.small(r['within_mm'])}"
            verdict = "resolved" if r["resolved"] else "reference too coarse"
            if r.get("conformity"):
                verdict += f"; {r['conformity']} {fmt.small(r['limit_mm'])}"
            lines.append(f"| {r['label']} ({r['standard']}) | {r['artefact']} | {r['position']} | "
                         f"{_mm(r['measured_mm'], 4)} | {_mm(r['reference_mm'], 4)} ± {fmt.small(r['reference_u_mm'])} | "
                         f"{err} | {fmt.small(r['u_mm'])} | {verdict} |")
        lines.append("")
    sums = out["summaries"]
    if sums:
        lines += ["Over the positions (the largest error and the spread, as the standards report them; mm):", "",
                  "| quantity | artefact | positions | largest error | spread | mean | verdict |",
                  "|---|---|---|---|---|---|---|"]
        for s in sums:
            big = _mm(s["largest_abs_mm"]) if s["resolved"] else f"within ± {fmt.small(s['within_mm'])}"
            spread = _mm(s["spread_mm"]) if s["n"] > 1 else "–"
            lines.append(f"| {s['label']} | {s['artefact']} | {s['n']} | {big} | {spread} | "
                         f"{_mm(s['mean_mm']) if s['resolved'] else '–'} | {s['verdict']} |")
        lines.append("")
    bullets = []
    for r in res:
        for n in dict.fromkeys(r["notes"]):
            bullets.append(f"- {r['artefact']}, {r['position']}: {n}")
    for f in out["failures"]:
        what = f"{f['artefact']}, " if f.get("artefact") else ""
        bullets.append(f"- **Not measured:** {what}{f['position']}: {f['why']}")
    bullets += [f"- {n}" for n in out["notes"]]
    if bullets:
        lines += list(dict.fromkeys(bullets)) + [""]
    lines += ["Limits: the references are only as good as their own measurement (calipers ± 0.02 to 0.03 mm); the "
              "fits' ± are statistical, widened for points that err together, and cannot see an error the whole "
              "shape shares; the positions are the ones scanned, not the whole working volume.", ""]
    return "\n".join(lines)
