/**
 * The stress check's state (FEATURE_PLAN X5b; APP_API.md "Stress check and lighter parts"; StressPanel.tsx shows it,
 * StressMarks.tsx draws it): the printed materials and the one chosen (its values changed by hand), the held and pushed
 * faces picked on the part (each click asked of the engine, which grows it to the face it lies on), the check as a job
 * with its progress and Cancel (the jobs store, kept fresh by the engine's `job` messages), its answer, the colour map of
 * the "Stress" shading (one read per check and map, checked against the mesh on screen like the deviation map), and
 * "Make it lighter" as a second job with its answer and file.
 *
 * Only while the setting is on (`allowed`): off, nothing is asked of the engine. The engine keeps the last check in its
 * memory: the viewer opened again reads it back with the faces it was asked for.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { BufferGeometry } from "three";
import { api, describeError } from "../../api/http";
import type { Job, LightAnswer, StressBody, StressCheckResult, StressCheckView, StressMaterial, StressOverrides, StressQuantity, StressSummary } from "../../api/types";
import { meanNormal } from "../../lib/check";
import { regionTriangles } from "../../lib/fits";
import {
  bodyKey,
  canAdd,
  directionVector,
  LIGHTEN_DEFAULTS,
  latticeProblem,
  lightenBody,
  newPick,
  pickName,
  picksProblem,
  restoreRequest,
  scaleMax,
  stressBody,
  type LightenForm,
  type MaterialField,
  type PickRole,
  type StressPaint,
  type StressPick,
} from "../../lib/stress";
import { isActive, jobScanRef, useJobs } from "../../store/jobs";
import type { StressMark } from "./StressMarks";

type Vec3 = [number, number, number];
export type Said = { detail: string; hint: string | null };

/** The face the engine grew a pick to, on the mesh on screen. */
type PickFace = { key: string; busy: boolean; tris: Uint32Array | null; area: number | null; push: Vec3 | null; error: Said | null };

export type StressMapState = { phase: "idle" } | { phase: "loading" } | { phase: "ready" } | { phase: "unavailable"; message: string };

export type StressCheck = { summary: StressSummary; version: number; stale: boolean };

export type StressTool = {
  materials: StressMaterial[] | null;
  materialsError: Said | null;
  material: StressMaterial | null;
  setMaterial: (key: string) => void;
  edits: StressOverrides;
  setEdit: (field: MaterialField, value: number | undefined) => void;
  picks: StressPick[];
  face: (id: number) => PickFace | null;
  name: (p: StressPick) => string;
  /** The kind of face the next click adds. */
  role: PickRole;
  setRole: (r: PickRole) => void;
  addPick: (p: Vec3) => void;
  updatePick: (id: number, patch: Partial<Pick<StressPick, "kind" | "radius_mm" | "force_n" | "direction">>) => void;
  removePick: (id: number) => void;
  clearPicks: () => void;
  /** What stops a run, in words (null: it can run). */
  problem: string | null;
  run: () => void;
  starting: boolean;
  /** The check running for this scan, if any. */
  job: Job | null;
  runError: Said | null;
  runNote: string | null;
  check: StressCheck | null;
  /** The faces or the material changed since the check shown was run. */
  changed: boolean;
  quantity: StressQuantity;
  setQuantity: (q: StressQuantity) => void;
  map: StressMapState;
  paint: StressPaint | null;
  light: LightenForm;
  setLight: (field: keyof LightenForm, value: number) => void;
  lightProblem: string | null;
  runLight: () => void;
  lightStarting: boolean;
  lightJob: Job | null;
  lightError: Said | null;
  lightNote: string | null;
  lighter: LightAnswer | null;
  /** The marks of the 3D view (the faces picked). */
  marks: StressMark[];
  /** The 3D view takes clicks. */
  picking: boolean;
};

const said = (e: unknown): Said => describeError(e);

/** The newest active job of `kind` for this scan (a check started before the page was opened again, or in another window). */
function useRunning(kind: string, pid: string, sid: string): string | null {
  return useJobs((s) => {
    for (const j of Object.values(s.jobs)) {
      if (j.kind !== kind || !isActive(j)) continue;
      const ref = jobScanRef(j);
      if (ref && ref.pid === pid && ref.sid === sid) return j.id;
    }
    return null;
  });
}

/** Keep the job the engine answered with, unless its `job` message already came (then it is newer). */
function keepJob(job: Job): void {
  if (!useJobs.getState().jobs[job.id]) useJobs.getState().upsert(job);
}

export function useStressTool({
  pid,
  sid,
  allowed,
  on,
  geometry,
  meshVersion,
  mapOn,
  onReload,
  onChecked,
}: {
  pid: string;
  sid: string;
  /** The setting is on. */
  allowed: boolean;
  /** The tool is on (clicks add faces). */
  on: boolean;
  geometry: BufferGeometry | null;
  meshVersion: number | null;
  /** The "Stress" shading is chosen. */
  mapOn: boolean;
  /** Read the mesh again (it changed since it was loaded). */
  onReload: () => void;
  /** A check just finished: the page shows its map. */
  onChecked: () => void;
}): StressTool {
  const [materials, setMaterials] = useState<StressMaterial[] | null>(null);
  const [materialsError, setMaterialsError] = useState<Said | null>(null);
  const [materialKey, setMaterialKey] = useState("pla");
  const [edits, setEdits] = useState<StressOverrides>({});
  const [picks, setPicks] = useState<StressPick[]>([]);
  const [faces, setFaces] = useState<Record<number, PickFace>>({});
  const [role, setRole] = useState<PickRole>("hold");
  const [jobId, setJobId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [runError, setRunError] = useState<Said | null>(null);
  const [runNote, setRunNote] = useState<string | null>(null);
  const [check, setCheck] = useState<{ summary: StressSummary; version: number; seq: number } | null>(null);
  const [ranKey, setRanKey] = useState<string | null>(null);
  const [quantity, setQuantity] = useState<StressQuantity>("von_mises");
  const [light, setLightForm] = useState<LightenForm>(LIGHTEN_DEFAULTS);
  const [lightJobId, setLightJobId] = useState<string | null>(null);
  const [lightStarting, setLightStarting] = useState(false);
  const [lightError, setLightError] = useState<Said | null>(null);
  const [lightNote, setLightNote] = useState<string | null>(null);
  const [lighter, setLighter] = useState<LightAnswer | null>(null);
  /** The body of the check this window started last (its key is the answer's, once it ends). */
  const sent = useRef<{ jobId: string; key: string } | null>(null);
  const seq = useRef(0);
  const restored = useRef<StressCheckView | null>(null);

  // another scan: nothing carried over
  useEffect(() => {
    setPicks([]);
    setFaces({});
    setCheck(null);
    setRanKey(null);
    setJobId(null);
    setLightJobId(null);
    setLighter(null);
    setRunError(null);
    setRunNote(null);
    setLightError(null);
    setLightNote(null);
    restored.current = null;
  }, [pid, sid]);

  // ---------------------------------------------------------------- the materials (always answered by the engine)
  useEffect(() => {
    if (!allowed || materials) return;
    let live = true;
    api
      .stressMaterials()
      .then((r) => {
        if (live) {
          setMaterials(r.materials);
          setMaterialsError(null);
        }
      })
      .catch((e: unknown) => {
        if (live) setMaterialsError(said(e));
      });
    return () => {
      live = false;
    };
  }, [allowed, materials]);
  const material = materials?.find((m) => m.key === materialKey) ?? materials?.[0] ?? null;

  // ---------------------------------------------------------------- the check and the lighter part the engine kept
  useEffect(() => {
    if (!allowed) return;
    let live = true;
    api
      .stressCheck(pid, sid)
      .then((v) => {
        if (!live) return;
        restored.current = v;
        setCheck((c) => c ?? { summary: v.summary, version: v.version, seq: ++seq.current });
      })
      .catch(() => {
        /* none yet (404), or the setting was turned off meanwhile (409) */
      });
    api
      .lighter(pid, sid)
      .then((a) => {
        if (live) setLighter((l) => l ?? a);
      })
      .catch(() => {
        /* none yet */
      });
    return () => {
      live = false;
    };
  }, [allowed, pid, sid]);
  // the faces it was asked for, once the materials are read (only into an empty list)
  const picksRef = useRef(picks);
  picksRef.current = picks;
  useEffect(() => {
    const v = restored.current;
    if (!v || !materials) return;
    restored.current = null;
    if (picksRef.current.length) return;
    const r = restoreRequest(v.request, materials);
    const m = materials.find((x) => x.key === r.material);
    if (m) setMaterialKey(r.material);
    setEdits(r.edits);
    setPicks(r.picks);
    setRole("load");
    if (r.exact && m) setRanKey(bodyKey(stressBody(m, r.edits, r.picks)));
  }, [materials, check]);

  // ---------------------------------------------------------------- the faces of the picks
  const geomId = geometry?.uuid ?? "";
  const asked = useRef(new Map<number, string>());
  useEffect(() => {
    if (!allowed || !geometry?.index) return;
    const g = geometry;
    for (const p of picks) {
      const key = `${geomId}|${meshVersion}|${p.point.join(",")}|${p.kind}|${p.radius_mm}|${p.role === "load" ? p.direction : ""}`;
      if (asked.current.get(p.id) === key) continue;
      asked.current.set(p.id, key);
      const prev = faces[p.id];
      // only the direction changed: the face is the same, its arrow turns
      const sameFace = prev && prev.tris && prev.key.split("|").slice(0, 5).join("|") === key.split("|").slice(0, 5).join("|");
      if (sameFace) {
        setFaces((f) => ({ ...f, [p.id]: { ...prev, key, push: pushOf(p, prev.tris, g) } }));
        continue;
      }
      setFaces((f) => ({ ...f, [p.id]: { key, busy: true, tris: null, area: null, push: null, error: null } }));
      const body = p.radius_mm !== null && p.radius_mm > 0 ? { point: p.point, kind: p.kind, radius_mm: p.radius_mm } : { point: p.point, kind: p.kind };
      api
        .stressFace(pid, sid, body)
        .then((r) => {
          if (asked.current.get(p.id) !== key) return; // asked again since
          if (meshVersion !== null && r.version !== meshVersion) {
            setFaces((f) => ({ ...f, [p.id]: { key, busy: false, tris: null, area: null, push: null, error: { detail: "The mesh changed since it was loaded.", hint: "The viewer is reloading it." } } }));
            onReload();
            return;
          }
          let tris: Uint32Array;
          try {
            tris = regionTriangles(r.faces, g.index!.array, (g.userData.faceOfTri as Uint32Array | null | undefined) ?? null, g.userData.faceCount as number | undefined);
          } catch {
            setFaces((f) => ({ ...f, [p.id]: { key, busy: false, tris: null, area: r.area_mm2, push: null, error: { detail: "The face is for another version of the mesh.", hint: "Reload the mesh, then pick it again." } } }));
            return;
          }
          setFaces((f) => ({ ...f, [p.id]: { key, busy: false, tris, area: r.area_mm2, push: pushOf(p, tris, g), error: null } }));
        })
        .catch((e: unknown) => {
          if (asked.current.get(p.id) !== key) return;
          setFaces((f) => ({ ...f, [p.id]: { key, busy: false, tris: null, area: null, push: null, error: said(e) } }));
        });
    }
  }, [allowed, picks, geometry, geomId, meshVersion, pid, sid]); // eslint-disable-line react-hooks/exhaustive-deps

  const addPick = useCallback(
    (point: Vec3) => {
      setPicks((cur) => {
        if (!canAdd(cur, role)) return cur;
        const p = newPick(cur, role, point);
        return [...cur, p];
      });
      // the first held face picked: the next click pushes
      if (role === "hold" && !picks.some((p) => p.role === "load")) setRole("load");
    },
    [role, picks],
  );
  const updatePick = useCallback<StressTool["updatePick"]>((id, patch) => setPicks((cur) => cur.map((p) => (p.id === id ? { ...p, ...patch } : p))), []);
  const removePick = useCallback((id: number) => {
    asked.current.delete(id);
    setPicks((cur) => cur.filter((p) => p.id !== id));
  }, []);
  const clearPicks = useCallback(() => {
    asked.current.clear();
    setPicks([]);
    setFaces({});
    setRole("hold");
  }, []);

  // ---------------------------------------------------------------- the check as a job
  const running = useRunning("stress_check", pid, sid);
  const activeId = jobId ?? running;
  const job = useJobs((s) => (activeId ? (s.jobs[activeId] ?? null) : null));
  const body: StressBody | null = material ? stressBody(material, edits, picks) : null;
  const key = body ? bodyKey(body) : null;
  const busyFaces = picks.some((p) => faces[p.id]?.busy);
  const faceError = picks.map((p) => faces[p.id]?.error).find(Boolean) ?? null;
  const problem = !material
    ? "The materials are not read yet."
    : (picksProblem(picks) ?? (busyFaces ? "The faces are still being found." : faceError ? "A face could not be found: remove it or pick it again." : null));

  const run = useCallback(() => {
    if (!body || problem || starting || (job && isActive(job))) return;
    setStarting(true);
    setRunError(null);
    setRunNote(null);
    const k = bodyKey(body);
    api
      .startStress(pid, sid, body)
      .then((j) => {
        keepJob(j);
        sent.current = { jobId: j.id, key: k };
        setJobId(j.id);
      })
      .catch((e: unknown) => setRunError(said(e)))
      .finally(() => setStarting(false));
  }, [body, problem, starting, job, pid, sid]);

  const seen = useRef<string | null>(null);
  const checkedRef = useRef(onChecked);
  checkedRef.current = onChecked;
  useEffect(() => {
    if (!job || isActive(job) || seen.current === job.id) return;
    seen.current = job.id;
    setJobId(null);
    if (job.state === "done" && job.result) {
      const r = job.result as unknown as StressCheckResult;
      setCheck({ summary: r.summary, version: r.version, seq: ++seq.current });
      setRanKey(sent.current?.jobId === job.id ? sent.current.key : null);
      setLighter(null); // the engine forgets the lighter part of an earlier check
      setRunError(null);
      checkedRef.current();
    } else if (job.state === "failed") setRunError({ detail: job.error || job.message || "The stress check failed.", hint: null });
    else if (job.state === "cancelled") setRunNote("Stopped. The check shown before stays.");
  }, [job]);

  // ---------------------------------------------------------------- the colour map
  const [map, setMap] = useState<StressMapState>({ phase: "idle" });
  const cache = useRef(new Map<string, Float32Array>());
  const [values, setValues] = useState<{ key: string; values: Float32Array } | null>(null);
  const stale = !!check && meshVersion !== null && check.version !== meshVersion;
  const mapKey = check && geometry ? `${check.seq}|${check.version}|${quantity}|${geometry.uuid}` : null;
  useEffect(() => {
    if (!allowed || !mapOn || !check || !geometry || !mapKey) {
      setMap({ phase: "idle" });
      return;
    }
    if (stale) {
      setMap({ phase: "unavailable", message: "The mesh has changed since the stress check. Run it again" });
      return;
    }
    const kept = cache.current.get(mapKey);
    if (kept) {
      setValues({ key: mapKey, values: kept });
      setMap({ phase: "ready" });
      return;
    }
    const ctrl = new AbortController();
    setMap({ phase: "loading" });
    api
      .stressMap(pid, sid, quantity, ctrl.signal)
      .then((m) => {
        if (ctrl.signal.aborted) return;
        if (m.values.length !== geometry.getAttribute("position").count || m.version !== check.version || (meshVersion !== null && m.version !== meshVersion)) {
          setMap({ phase: "unavailable", message: "The map doesn't fit the mesh on screen: it changed since the check. Run the check again" });
          return;
        }
        if (cache.current.size > 6) cache.current.clear();
        cache.current.set(mapKey, m.values);
        setValues({ key: mapKey, values: m.values });
        setMap({ phase: "ready" });
      })
      .catch((e: unknown) => {
        if ((e as { name?: string }).name === "AbortError" || ctrl.signal.aborted) return;
        const d = said(e);
        setMap({ phase: "unavailable", message: `Couldn't read the map. ${d.detail}${d.hint ? ` ${d.hint}` : ""}`.replace(/[.\s]+$/, "") });
      });
    return () => ctrl.abort();
  }, [allowed, mapOn, mapKey, stale, pid, sid]); // eslint-disable-line react-hooks/exhaustive-deps
  const shownValues = map.phase === "ready" && values && values.key === mapKey ? values.values : null;
  const target = light.target_safety;
  const paint = useMemo<StressPaint | null>(() => (shownValues ? { quantity, values: shownValues, max: scaleMax(shownValues), target } : null), [shownValues, quantity, target]);

  // ---------------------------------------------------------------- Make it lighter
  const lightRunning = useRunning("stress_lighten", pid, sid);
  const lightActiveId = lightJobId ?? lightRunning;
  const lightJob = useJobs((s) => (lightActiveId ? (s.jobs[lightActiveId] ?? null) : null));
  const lightProblem = !check ? "Run the stress check first." : stale ? "The mesh has changed since the stress check. Run it again first." : latticeProblem(light);
  const runLight = useCallback(() => {
    if (lightProblem || lightStarting || (lightJob && isActive(lightJob))) return;
    setLightStarting(true);
    setLightError(null);
    setLightNote(null);
    api
      .startLighten(pid, sid, lightenBody(light))
      .then((j) => {
        keepJob(j);
        setLightJobId(j.id);
      })
      .catch((e: unknown) => setLightError(said(e)))
      .finally(() => setLightStarting(false));
  }, [lightProblem, lightStarting, lightJob, pid, sid, light]);
  const lightSeen = useRef<string | null>(null);
  useEffect(() => {
    if (!lightJob || isActive(lightJob) || lightSeen.current === lightJob.id) return;
    lightSeen.current = lightJob.id;
    setLightJobId(null);
    if (lightJob.state === "done" && lightJob.result) {
      const r = lightJob.result as unknown as LightAnswer;
      setLighter({ version: r.version, summary: r.summary, options: r.options, file: r.file, bytes: r.bytes });
      setLightError(null);
    } else if (lightJob.state === "failed") setLightError({ detail: lightJob.error || lightJob.message || "Making it lighter failed.", hint: null });
    else if (lightJob.state === "cancelled") setLightNote("Stopped. No new file was written.");
  }, [lightJob]);

  // ---------------------------------------------------------------- the view
  const marks = useMemo<StressMark[]>(
    () =>
      picks.map((p) => {
        const f = faces[p.id];
        const name = pickName(picks, p);
        return {
          id: p.id,
          role: p.role,
          label: p.role === "load" ? `${name} · ${fmtForce(p.force_n)}` : name,
          point: p.point,
          tris: f && f.key.startsWith(`${geomId}|`) ? f.tris : null,
          push: f?.push ?? null,
          busy: !!f?.busy,
        };
      }),
    [picks, faces, geomId],
  );

  const checkView = useMemo<StressCheck | null>(() => (check ? { summary: check.summary, version: check.version, stale } : null), [check, stale]);
  return {
    materials,
    materialsError,
    material,
    setMaterial: (k) => {
      setMaterialKey(k);
      setEdits({});
    },
    edits,
    setEdit: (field, value) => setEdits((e) => ({ ...e, [field]: value })),
    picks,
    face: (id) => faces[id] ?? null,
    name: (p) => pickName(picks, p),
    role,
    setRole,
    addPick,
    updatePick,
    removePick,
    clearPicks,
    problem,
    run,
    starting,
    job: job && isActive(job) ? job : null,
    runError,
    runNote,
    check: checkView,
    changed: !!check && !!key && ranKey !== null && key !== ranKey,
    quantity,
    setQuantity,
    map,
    paint,
    light,
    setLight: (field, value) => setLightForm((f) => ({ ...f, [field]: value })),
    lightProblem,
    runLight,
    lightStarting,
    lightJob: lightJob && isActive(lightJob) ? lightJob : null,
    lightError,
    lightNote,
    lighter,
    marks,
    picking: allowed && on && !(job && isActive(job)),
  };
}

/** "100 N", "1.5 kN". */
export function fmtForce(n: number): string {
  return n >= 1000 ? `${Number((n / 1000).toFixed(2))} kN` : `${Number(n.toFixed(1))} N`;
}

/** Which way a pushed face's arrow points: into the face (against its mean normal) or along the axis chosen. */
function pushOf(p: StressPick, tris: Uint32Array | null, g: BufferGeometry): Vec3 | null {
  if (p.role !== "load") return null;
  const d = directionVector(p.direction);
  if (d) return d;
  if (!tris || !tris.length) return null;
  const n = meanNormal(tris, g.getAttribute("position").array, g.getAttribute("normal")?.array ?? null);
  return n ? [-n[0], -n[1], -n[2]] : null;
}
