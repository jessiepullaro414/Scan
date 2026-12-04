"""ohs.align.many: which links of the pose graph over several scans are kept (review SR6 F2).

Open3D's global optimisation hands back the graph with the uncertain links it pruned taken out, so its
edges are no longer one for one with the links given. A link that does not fit the others must be the
one said to be left out, whatever its place among the links.
"""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("open3d")

from ohs import geometry as G  # noqa: E402
from ohs.align import many  # noqa: E402


def _graph(bad_first: bool):
    """Four scans at one place, a chain (0,1), (1,2), (2,3) that says so, and two loop links: (0,2) puts scan 2
    20 mm off (it does not fit), (1,3) fits. ``bad_first``: the bad link comes first in the links' order."""
    T = [np.eye(4) for _ in range(4)]
    eye = np.eye(4)
    bad = G.make_se3(np.eye(3), [20.0, 0.0, 0.0])
    order = [(0, 1), (0, 2), (1, 2), (1, 3), (2, 3)] if bad_first else [(0, 1), (1, 2), (1, 3), (2, 3), (0, 2)]
    links = {k: (bad if k == (0, 2) else eye) for k in order}
    info = {k: 1000.0 * np.eye(6) for k in order}
    tree = {(0, 1), (1, 2), (2, 3)}
    return T, links, info, tree


@pytest.mark.parametrize("bad_first", [True, False])
def test_the_link_that_does_not_fit_is_the_one_left_out(bad_first):
    T, links, info, tree = _graph(bad_first)
    out, kept = many._pose_graph(T, links, info, tree)
    assert (0, 2) not in kept, kept
    assert {(0, 1), (1, 2), (2, 3), (1, 3)} <= kept, kept
    assert all(X is not None and np.all(np.isfinite(X)) for X in out)
    # the bad link was pruned, so the poses are the chain's: all four scans where they were
    for X in out:
        assert np.allclose(X, np.eye(4), atol=1e-6), X
