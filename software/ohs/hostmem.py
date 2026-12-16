"""The computer's free memory, for those that size what they hold by it (the mesh worker's grid copies,
ohs.server.mesh_worker; the mesh model's bricks in the computer's memory, ohs.track.recon_tsdf, X4r-14). Moved
here from ohs.server.mesh_worker unchanged, so that the engine does not import from the server."""
from __future__ import annotations

import os

__all__ = ["available_bytes"]


def available_bytes() -> int | None:
    """The computer's free memory (Windows), or None where it is not asked for."""
    if os.name != "nt":
        return None
    import ctypes

    class _Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total_phys", ctypes.c_ulonglong),
                    ("avail_phys", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong),
                    ("avail_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                    ("avail_virtual", ctypes.c_ulonglong), ("avail_ext", ctypes.c_ulonglong)]

    s = _Status()
    s.length = ctypes.sizeof(_Status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return None
    except Exception:  # noqa: BLE001
        return None
    return int(s.avail_phys)
