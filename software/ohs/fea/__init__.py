"""A stress check, and lighter parts for 3D printing (FEATURE_PLAN X5). Off unless asked for.

* :func:`stress_check` (:mod:`ohs.fea.stress`): von Mises stress, displacement and safety factor per vertex of a
  closed mesh, held at some faces and pushed at others, on cubes (:mod:`ohs.fea.voxelize`) solved as linear-elastic
  bricks (:mod:`ohs.fea.hexfem`).
* :func:`lighten` (:mod:`ohs.fea.lattice`): the same part with a solid skin and a gyroid lattice inside, solid where
  the stress needs it, checked again; a new closed mesh (:mod:`ohs.fea.surface_nets`).
* :data:`MATERIALS`, :func:`material` (:mod:`ohs.fea.materials`): typical values for printed plastics and metals.

numpy and scipy only. Estimates, and the answers say so.
"""
from __future__ import annotations

from ohs.fea.lattice import LightResult, lighten
from ohs.fea.materials import MATERIALS, Material, material
from ohs.fea.stress import Hold, Load, StressRefused, StressResult, stress_check

__all__ = ["stress_check", "lighten", "Hold", "Load", "StressResult", "LightResult", "StressRefused", "MATERIALS",
           "Material", "material"]
