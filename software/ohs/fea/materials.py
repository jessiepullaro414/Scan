"""Typical values for printed materials (FEATURE_PLAN X5).

These are round, typical values from datasheets and published tests of printed parts, not guarantees. Printed
plastic is weaker across its layers than along them (often half as strong or less); the values here are along the
layers. Printed metal (laser powder bed) is given as built, before any heat treatment. Every value can be changed by
the caller: :func:`material` takes overrides.

Units: stiffness ``E_mpa`` and ``yield_mpa`` in MPa (N/mm²), ``density_g_cm3`` in g/cm³.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True)
class Material:
    key: str
    name: str
    process: str  # "plastic" or "metal"
    E_mpa: float
    poisson: float
    yield_mpa: float
    density_g_cm3: float
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


MATERIALS: dict[str, Material] = {m.key: m for m in (
    Material("pla", "PLA (printed)", "plastic", 3500.0, 0.36, 50.0, 1.24,
             "Along the layers. Across them often half as strong."),
    Material("petg", "PETG (printed)", "plastic", 2100.0, 0.38, 45.0, 1.27,
             "Along the layers. Across them often half as strong."),
    Material("abs", "ABS (printed)", "plastic", 2200.0, 0.35, 38.0, 1.04,
             "Along the layers. Across them often half as strong."),
    Material("pa12", "Nylon 12 (SLS or MJF)", "plastic", 1700.0, 0.39, 48.0, 1.01,
             "Powder-bed nylon is nearly as strong in every direction."),
    Material("alsi10mg", "AlSi10Mg (laser powder bed)", "metal", 70000.0, 0.33, 230.0, 2.67,
             "As built, before heat treatment."),
    Material("316l", "Stainless steel 316L (laser powder bed)", "metal", 193000.0, 0.30, 470.0, 7.99,
             "As built, before heat treatment."),
    Material("ti64", "Ti-6Al-4V (laser powder bed)", "metal", 114000.0, 0.34, 950.0, 4.43,
             "As built, before heat treatment."),
)}


def material(key: str, **overrides) -> Material:
    """The material ``key`` of :data:`MATERIALS`, with any field given in ``overrides`` changed (``E_mpa``,
    ``poisson``, ``yield_mpa``, ``density_g_cm3``). Raises ``ValueError`` in words for an unknown key or a value out
    of range."""
    if key not in MATERIALS:
        raise ValueError(f"No material called {key!r}. Choose one of: {', '.join(MATERIALS)}.")
    m = replace(MATERIALS[key], **{k: float(v) for k, v in overrides.items() if v is not None})
    if not m.E_mpa > 0 or not m.yield_mpa > 0 or not m.density_g_cm3 > 0:
        raise ValueError("Stiffness, yield strength and density must be above zero.")
    if not 0.0 <= m.poisson < 0.5:
        raise ValueError("Poisson's ratio must be at least 0 and under 0.5.")
    return m
