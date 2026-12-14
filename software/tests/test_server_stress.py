"""The stress check and lighter parts over the API (FEATURE_PLAN X5b; ``ohs.server.stress``), on a stand-in studio
whose scan's mesh is a closed box (a real scan's mesh is open until its holes are filled): the setting gates every
route, the job's answer is the engine's, the colour maps are per vertex with the mesh version, a changed mesh makes
them stale, the lighter part is a new file and the scan's mesh is untouched; refusals in words."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fea_shapes import box  # noqa: E402

from ohs.fea import Hold, Load, material, stress_check  # noqa: E402
from ohs.server.jobs import JobRunner  # noqa: E402
from ohs.server.protocol import ApiError  # noqa: E402
from ohs.server.stress import StressManager  # noqa: E402

V0, F0 = box((0, 0, 0), (60, 20, 12), n=3)
BODY = {"material": "pla", "holds": [{"point": [0, 10, 6]}],
        "loads": [{"point": [60, 10, 6], "force_n": 50.0, "direction": [0, 0, -1]}], "max_cubes": 4000}


class Processing:
    def __init__(self, tmp: Path):
        self.version = 3
        self.V, self.F = V0.copy(), F0.copy()
        self.dir = tmp / "result"
        self.dir.mkdir()

    def mesh_arrays(self, pid, sid):
        return self.version, self.V, self.F, None, None

    def scan(self, pid, sid):
        return SimpleNamespace(result_dir=self.dir)


@pytest.fixture
def st(tmp_path):
    jobs = JobRunner()
    s = SimpleNamespace(cfg=SimpleNamespace(process=SimpleNamespace(stress_check=True)), jobs=jobs,
                        processing=Processing(tmp_path),
                        projects=SimpleNamespace(scan_entry=lambda pid, sid: {"id": sid, "name": "Bracket 1"}))
    yield s
    jobs.shutdown()


def run(st, job):
    j = st.jobs.wait(job.id, timeout=300)
    assert j.state == "done", (j.state, j.error)
    return j.result


def test_off_in_the_settings_every_route_but_the_materials_says_how_to_turn_it_on(st):
    st.cfg.process.stress_check = False
    m = StressManager(st)
    assert {x["key"] for x in m.materials()["materials"]} >= {"pla", "petg", "alsi10mg", "316l", "ti64"}
    for call in (lambda: m.start("p", "s", BODY), lambda: m.get("p", "s"), lambda: m.face("p", "s", BODY["holds"][0]),
                 lambda: m.values_bin("p", "s", "von_mises"), lambda: m.lighten("p", "s", {}),
                 lambda: m.lighter("p", "s")):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.status == 409 and "Settings" in e.value.hint


def test_the_check_is_the_engines_and_its_maps_are_per_vertex(st):
    m = StressManager(st)
    ans = run(st, m.start("p", "s", BODY))
    ref = stress_check(V0, F0, material("pla"), [Hold((0, 10, 6))], [Load((60, 10, 6), 50.0, (0, 0, -1))],
                       max_cubes=4000)
    assert ans["version"] == 3 and ans["summary"]["max_von_mises_mpa"] == ref.summary["max_von_mises_mpa"]
    data, v = m.values_bin("p", "s", "von_mises")
    assert v == 3 and np.allclose(np.frombuffer(data, "<f4"), ref.von_mises, rtol=1e-5)
    sf = np.frombuffer(m.values_bin("p", "s", "safety")[0], "<f4")
    assert len(sf) == len(V0) and np.isfinite(sf).all() and sf.max() <= 1000.0
    faces = np.frombuffer(m.faces_bin("p", "s")[0], np.uint8)
    assert (faces == 1).sum() == ref.held_faces.sum() and (faces == 2).sum() == ref.pushed_faces.sum()
    assert m.get("p", "s")["stale"] is False
    with pytest.raises(ApiError) as e:
        m.values_bin("p", "s", "colour")
    assert e.value.status == 404


def test_a_changed_mesh_makes_the_check_stale(st):
    m = StressManager(st)
    run(st, m.start("p", "s", BODY))
    st.processing.version = 4
    assert m.get("p", "s")["stale"] is True
    for call in (lambda: m.values_bin("p", "s", "safety"), lambda: m.lighten("p", "s", {})):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.status == 409 and "again" in e.value.hint


def test_the_lighter_part_is_a_new_file_and_the_scan_is_untouched(st):
    m = StressManager(st)
    run(st, m.start("p", "s", BODY))
    ans = run(st, m.lighten("p", "s", {"skin_mm": 2.0, "cell_mm": 8.0, "wall_mm": 1.2, "target_safety": 2.0}))
    assert ans["file"] == "lighter.stl" and ans["summary"]["saved_pct"] > 10
    data, name = m.lighter_file("p", "s")
    assert name == "Bracket-1-lighter.stl" or name.endswith("-lighter.stl")
    assert len(data) == ans["bytes"] and len(data) == 84 + 50 * ((len(data) - 84) // 50)
    assert np.array_equal(st.processing.V, V0) and np.array_equal(st.processing.F, F0)
    assert m.lighter("p", "s")["summary"] == ans["summary"]


def test_a_picked_face_and_the_refusals(st):
    m = StressManager(st)
    f = m.face("p", "s", {"point": [60, 10, 6]})
    assert f["version"] == 3 and f["area_mm2"] == pytest.approx(20 * 12)
    bad = [({**BODY, "material": "gold"}, "No material"),
           ({**BODY, "holds": []}, "not held"),
           ({**BODY, "loads": [{"point": [60, 10, 6], "force_n": -5}]}, "force"),
           ({**BODY, "loads": [{"point": [60, 10], "force_n": 5}]}, "three numbers"),
           ({**BODY, "overrides": {"poisson": 0.7}}, "Poisson"),
           ({**BODY, "holds": [{"point": [0, 10, 6], "kind": "round"}]}, "flat")]
    for body, words in bad:
        with pytest.raises(ApiError) as e:
            m.start("p", "s", body)
        assert e.value.status == 422 and words in e.value.detail, (words, e.value.detail)
    with pytest.raises(ApiError) as e:
        m.get("p", "s")
    assert e.value.status == 404
    with pytest.raises(ApiError) as e:
        m.lighter("p", "s")
    assert e.value.status == 404


def test_an_open_mesh_fails_the_job_in_words(st):
    st.processing.F = F0[:-2]
    m = StressManager(st)
    j = st.jobs.wait(m.start("p", "s", BODY).id, timeout=60)
    assert j.state == "failed" and "not closed" in str(j.error)
