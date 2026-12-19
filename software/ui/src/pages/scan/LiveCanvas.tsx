/**
 * The live 3D view. The mesh snapshot is copied into one growing BufferGeometry (capacity
 * doubles only when needed; otherwise the attributes are updated in place with update
 * ranges), so the scene graph is never rebuilt. Pose updates are read in the render loop
 * and smoothed; nothing here re-renders React per frame. After a stop the last live model stays
 * and can be turned; "Make mesh" of that scan then puts the tracked mesh in the live model's place
 * as soon as tracking is done, and the finished mesh when the job is, with the camera left where
 * it is (useFinishedMesh).
 */
import { Html, Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { RotateCcw } from "lucide-react";
import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import {
  Box3,
  BufferAttribute,
  BufferGeometry,
  DoubleSide,
  DynamicDrawUsage,
  Line as ThreeLine,
  LineBasicMaterial,
  Matrix4,
  Mesh,
  MeshMatcapMaterial,
  NeutralToneMapping,
  Quaternion,
  Sphere,
  Vector3,
  type Group,
  type Material,
} from "three";
import type { DecodedMesh } from "../../api/binary";
import { api } from "../../api/http";
import { scanMeshStage, versionedUrl } from "../../lib/scanMesh";
import { distanceZone } from "../../lib/tracking";
import { useScanJob } from "../../store/jobs";
import { useLive } from "../../store/live";
import { processKey, useProcess } from "../../store/process";
import { useProjects } from "../../store/projects";
import { useSession } from "../../store/session";
import { toast } from "../../store/toasts";
import { CameraRig } from "../../three/CameraRig";
import { ContextRecovery, useCanvasRecovery } from "../../three/ContextRecovery";
import { boundsOf, cvRotation, cvToThree, gridYUnder, matrixFromRowMajor } from "../../three/coords";
import { useUpsideDown } from "../../store/device";
import { clayMatcap, liveMeshMaterial, SRGB_TO_LINEAR } from "../../three/materials";
import { vertexNormals } from "../../three/normals";
import { ScannerGlyph } from "../../three/ScannerGlyph";
import { AxisGizmo, SceneGrid, StudioEnvironment, StudioLights, useThemeColors } from "../../three/Studio";
import { viewBus, type FrameSphere } from "../../three/viewBus";

/** Bounds of the current live model, shared with the camera rig (`sphere` in three.js coordinates; `sphereCv` and
 * `boxCv` in the world frame, kept so that the three.js ones follow when the cameras' setting is switched). */
const liveModel: { sphere: Sphere | null; sphereCv: Sphere | null; boxCv: Box3 | null } = { sphere: null, sphereCv: null, boxCv: null };

/** Sets the live model's bounds from its world-frame sphere (three.js's sphere follows the world group's turn). */
function setLiveSphere(s: Sphere | null): void {
  liveModel.sphereCv = s ? s.clone() : null;
  liveModel.sphere = s ? new Sphere(cvToThree(s.center), s.radius) : null;
}

/** Default view before any data: behind and above the first scanner pose, looking at the working range. */
const HOME_TARGET = new Vector3(0, 0, -260);
const HOME_TARGET_ARR: [number, number, number] = [0, 0, -260];
const HOME_SPHERE = new Sphere(HOME_TARGET.clone(), 230);
const HOME_DIR: [number, number, number] = [0.55, 0.62, 1];

// ------------------------------------------------------------------ geometry
class LiveGeometry {
  geometry = new BufferGeometry();
  private vCap = 0;
  private iCap = 0;

  update(m: DecodedMesh): BufferGeometry {
    const V = m.header.vertices;
    const T = m.header.triangles;
    if (V > this.vCap || T * 3 > this.iCap) {
      const old = this.geometry;
      this.vCap = Math.ceil(Math.max(V, 4096) * 1.6);
      this.iCap = Math.ceil(Math.max(T * 3, 12288) * 1.6);
      const g = new BufferGeometry();
      g.setAttribute("position", new BufferAttribute(new Float32Array(this.vCap * 3), 3).setUsage(DynamicDrawUsage));
      g.setAttribute("normal", new BufferAttribute(new Float32Array(this.vCap * 3), 3).setUsage(DynamicDrawUsage));
      g.setAttribute("color", new BufferAttribute(new Uint8Array(this.vCap * 4), 4, true).setUsage(DynamicDrawUsage));
      g.setIndex(new BufferAttribute(new Uint32Array(this.iCap), 1).setUsage(DynamicDrawUsage));
      this.geometry = g;
      old.dispose(); // frees the old GPU buffers
    }
    const g = this.geometry;
    const pos = g.getAttribute("position") as BufferAttribute;
    const nrm = g.getAttribute("normal") as BufferAttribute;
    const col = g.getAttribute("color") as BufferAttribute;
    const idx = g.getIndex() as BufferAttribute;

    (pos.array as Float32Array).set(m.positions);
    const nArr = nrm.array as Float32Array;
    if (hasNormals(m.normals, V)) nArr.set(m.normals);
    else vertexNormals(m.positions.subarray(0, V * 3), m.indices.subarray(0, T * 3), nArr.subarray(0, V * 3));
    const cArr = col.array as Uint8Array;
    const src = m.colors;
    for (let i = 0, n = V * 4; i < n; i += 4) {
      cArr[i] = SRGB_TO_LINEAR[src[i]];
      cArr[i + 1] = SRGB_TO_LINEAR[src[i + 1]];
      cArr[i + 2] = SRGB_TO_LINEAR[src[i + 2]];
      cArr[i + 3] = src[i + 3];
    }
    (idx.array as Uint32Array).set(m.indices);

    for (const [a, n] of [
      [pos, V * 3],
      [nrm, V * 3],
      [col, V * 4],
      [idx, T * 3],
    ] as const) {
      a.clearUpdateRanges();
      a.addUpdateRange(0, n);
      a.needsUpdate = true;
    }
    g.setDrawRange(0, T * 3);
    const b = boundsOf(m.positions, V);
    g.boundingBox = b ? b.box : new Box3();
    g.boundingSphere = b ? b.sphere : new Sphere();
    return g;
  }
}

function hasNormals(n: Float32Array, V: number): boolean {
  const step = Math.max(1, Math.floor(V / 64));
  for (let i = 0; i < V; i += step) {
    if (n[i * 3] !== 0 || n[i * 3 + 1] !== 0 || n[i * 3 + 2] !== 0) return true;
  }
  return false;
}

// ------------------------------------------------------------------ live mesh + auto framing
/** The auto-framing's state: `latest` as it is now; `kept` what a new canvas (a lost WebGL context, ContextRecovery.tsx) starts from. */
type FramingKeep = { latest: { current: Framing }; kept: { current: Framing | null } };
type Framing = { framed: boolean; follow: boolean; lastR: number };

function LiveMesh({ onBounds, framing }: { onBounds: (boxCv: Box3 | null) => void; framing: FramingKeep }) {
  const mesh = useRef<Mesh>(null);
  const geo = useMemo(() => new LiveGeometry(), []);
  const mat = useMemo(() => liveMeshMaterial(), []);
  const controls = useThree((s) => s.controls) as unknown as { addEventListener: (t: string, f: () => void) => void; removeEventListener: (t: string, f: () => void) => void } | null;
  const onBoundsRef = useRef(onBounds);
  onBoundsRef.current = onBounds;

  useEffect(() => {
    // a new canvas after a lost WebGL context goes on where the old one was (no framing again)
    let { framed, follow, lastR } = framing.kept.current ?? { framed: false, follow: true, lastR: 0 };
    const save = () => {
      framing.latest.current = { framed, follow, lastR };
    };
    save();
    // Auto-framing follows the growing model until the user actually moves the view
    // (a plain click on the canvas doesn't count).
    let dragging = false;
    const onStart = () => {
      dragging = true;
    };
    const onChange = () => {
      if (dragging) follow = false;
      save();
    };
    const onEnd = () => {
      dragging = false;
    };
    controls?.addEventListener("start", onStart);
    controls?.addEventListener("change", onChange);
    controls?.addEventListener("end", onEnd);
    /** Model bounds grown to include the scanner, so the operator sees both. */
    const withScanner = (s: Sphere): FrameSphere => {
      const pose = useLive.getState().pose;
      const c = cvToThree(s.center);
      if (!pose) return { center: [c.x, c.y, c.z], radius: s.radius };
      const p = cvToThree(new Vector3(pose.T[3], pose.T[7], pose.T[11]));
      const d = p.distanceTo(c);
      if (d + 60 <= s.radius) return { center: [c.x, c.y, c.z], radius: s.radius };
      const r = (d + 60 + s.radius) / 2;
      const center = c.clone().add(p.sub(c).setLength(r - s.radius));
      return { center: [center.x, center.y, center.z], radius: r };
    };

    const apply = (m: DecodedMesh | null, count: number) => {
      const obj = mesh.current;
      if (!obj) return;
      if (!m || m.header.triangles === 0 || count === 0) {
        obj.visible = false;
        if (count === 0) {
          setLiveSphere(null);
          liveModel.boxCv = null;
          framed = false;
          follow = true;
          lastR = 0;
          save();
          onBoundsRef.current(null);
        }
        return;
      }
      const g = geo.update(m);
      if (obj.geometry !== g) obj.geometry = g;
      obj.visible = true;
      const s = g.boundingSphere!;
      setLiveSphere(s);
      liveModel.boxCv = g.boundingBox!.clone();
      onBoundsRef.current(liveModel.boxCv);
      if (!framed) {
        framed = true;
        lastR = s.radius;
        viewBus.emit({ type: "frame", animate: true, direction: HOME_DIR, sphere: withScanner(s), margin: 0.92 });
      } else if (follow && s.radius > lastR * 1.25) {
        lastR = s.radius;
        viewBus.emit({ type: "frame", animate: true, sphere: withScanner(s), margin: 0.92 });
      }
      save();
    };
    const st = useLive.getState();
    apply(st.mesh, st.meshCount);
    const unsub = useLive.subscribe((s, p) => {
      if (s.mesh !== p.mesh || s.meshCount !== p.meshCount) apply(s.mesh, s.meshCount);
    });
    return () => {
      unsub();
      controls?.removeEventListener("start", onStart);
      controls?.removeEventListener("change", onChange);
      controls?.removeEventListener("end", onEnd);
    };
  }, [geo, controls, framing]);

  useEffect(
    () => () => {
      geo.geometry.dispose();
      mat.dispose();
    },
    [geo, mat],
  );

  return <mesh ref={mesh} material={mat} visible={false} />;
}

// ------------------------------------------------------------------ scanner, aim line, ghost, trail
/** The aim line's two ends, one array for good: drei's Line builds a new geometry for a new array. */
const AIM_LINE: [number, number, number][] = [[0, 0, 0], [0, 0, 1]];
const ZONE_COLOR = { none: "#8a929e", "too-close": "#f2564b", close: "#e5a83a", good: "#3fb950", far: "#e5a83a", "too-far": "#f2564b" } as const;

function LiveScanner() {
  const group = useRef<Group>(null);
  const aim = useRef<Group>(null);
  const dot = useRef<Mesh>(null);
  const c = useThemeColors();
  const weak = useSession((s) => s.status?.tracking.state === "weak");
  const zone = useSession((s) => distanceZone(s.status?.distance_mm, s.status?.too_close_mm));
  const tmp = useMemo(() => ({ m: new Matrix4(), p: new Vector3(), q: new Quaternion(), s: new Vector3() }), []);
  const cur = useMemo(() => ({ p: new Vector3(), q: new Quaternion(), init: false }), []);

  useFrame((_, dt) => {
    const g = group.current;
    if (!g) return;
    const { pose } = useLive.getState();
    const session = useSession.getState();
    const live = session.session?.state === "scanning" || session.session?.state === "paused";
    if (!pose || !pose.ok || !live) {
      g.visible = false;
      if (!pose) cur.init = false;
      return;
    }
    matrixFromRowMajor(pose.T, tmp.m).decompose(tmp.p, tmp.q, tmp.s);
    if (!cur.init || cur.p.distanceTo(tmp.p) > 350) {
      cur.p.copy(tmp.p);
      cur.q.copy(tmp.q);
      cur.init = true;
    } else {
      const a = 1 - Math.exp(-dt * 18);
      cur.p.lerp(tmp.p, a);
      cur.q.slerp(tmp.q, a);
    }
    g.position.copy(cur.p);
    g.quaternion.copy(cur.q);
    g.visible = true;
    const d = session.status?.distance_mm;
    if (aim.current && dot.current) {
      const ok = d !== null && d !== undefined && d > 0 && d < 1500;
      aim.current.visible = ok;
      dot.current.visible = ok;
      if (ok) {
        aim.current.scale.set(1, 1, d);
        dot.current.position.set(0, 0, d);
      }
    }
  });

  const color = weak ? "#e5a83a" : c.accent;
  return (
    <group ref={group} visible={false}>
      <ScannerGlyph color={color} opacity={0.95} />
      <group ref={aim}>
        <Line points={AIM_LINE} color={ZONE_COLOR[zone]} lineWidth={1.4} transparent opacity={0.75} dashed dashSize={0.02} gapSize={0.015} />
      </group>
      <mesh ref={dot}>
        <sphereGeometry args={[3.2, 16, 12]} />
        <meshBasicMaterial color={ZONE_COLOR[zone]} />
      </mesh>
    </group>
  );
}

function GhostScanner() {
  const ghost = useLive((s) => s.ghost);
  const lost = useSession((s) => s.status?.tracking.state === "lost");
  const live = useSession((s) => s.session?.state === "scanning" || s.session?.state === "paused");
  const group = useRef<Group>(null);
  const mats = useRef<Array<Material & { opacity: number }>>([]);
  const c = useThemeColors();
  // the label above the ghost as the view shows it: the scanner's -y is up, or down when the view is turned
  const turned = useUpsideDown();
  const matrix = useMemo(() => (ghost ? matrixFromRowMajor(ghost.T) : null), [ghost]);
  const visible = !!matrix && lost && live;

  useEffect(() => {
    mats.current = [];
    group.current?.traverse((o) => {
      const m = (o as unknown as { material?: Material & { opacity: number } }).material;
      if (m && "opacity" in m) {
        (m as Material & { userData: { base?: number } }).userData.base ??= m.opacity;
        mats.current.push(m);
      }
    });
  }, [visible]);

  useFrame(({ clock }) => {
    if (!visible) return;
    const k = 0.6 + 0.4 * Math.sin(clock.elapsedTime * 4);
    for (const m of mats.current) m.opacity = ((m.userData as { base?: number }).base ?? 1) * k;
  });

  if (!visible || !matrix) return null;
  return (
    <group ref={group} matrix={matrix} matrixAutoUpdate={false}>
      <ScannerGlyph color={c.ghost} opacity={0.9} dashed fillOpacity={0.12} />
      <Html position={turned ? [-30, 58, 0] : [30, -58, 0]} center zIndexRange={[20, 0]} className="html-label">
        <div className="flex animate-pop-in items-center gap-1.5 rounded-full border border-white/20 bg-[rgb(242_86_75/0.92)] px-3 py-1 text-xs font-semibold text-white shadow-lg">
          <RotateCcw size={13} strokeWidth={2.4} aria-hidden /> Return here
        </div>
      </Html>
    </group>
  );
}

/** The trail's points and the last pose it took, kept by LiveCanvas: a new canvas (a lost WebGL context) draws them again. */
type TrailKeep = { pts: { current: number[] }; lastAt: { current: number } };

function Trail({ visible, keep }: { visible: boolean; keep: TrailKeep }) {
  const N = 360;
  const color = useThemeColors().accent;
  const line = useMemo(() => {
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(new Float32Array(N * 3), 3).setUsage(DynamicDrawUsage));
    g.setAttribute("color", new BufferAttribute(new Float32Array(N * 4), 4).setUsage(DynamicDrawUsage));
    g.setDrawRange(0, 0);
    const m = new LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false });
    return new ThreeLine(g, m);
  }, []);
  const { pts, lastAt } = keep;
  const rgb = useMemo(() => {
    const v = parseInt(color.slice(1), 16);
    return [((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255];
  }, [color]);
  const draw = () => {
    const P = pts.current;
    const count = P.length / 3;
    const pos = line.geometry.getAttribute("position") as BufferAttribute;
    const col = line.geometry.getAttribute("color") as BufferAttribute;
    (pos.array as Float32Array).set(P);
    const ca = col.array as Float32Array;
    for (let i = 0; i < count; i++) {
      ca[i * 4] = rgb[0];
      ca[i * 4 + 1] = rgb[1];
      ca[i * 4 + 2] = rgb[2];
      ca[i * 4 + 3] = Math.pow(i / Math.max(1, count - 1), 1.6) * 0.75;
    }
    pos.needsUpdate = true;
    col.needsUpdate = true;
    line.geometry.setDrawRange(0, count);
    line.geometry.computeBoundingSphere();
  };
  // a new canvas: the trail so far
  useEffect(() => {
    if (pts.current.length) draw();
  }, [line]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(
    () =>
      useLive.subscribe((s, p) => {
        if (s.meshCount === 0 && p.meshCount !== 0) {
          pts.current = [];
          line.geometry.setDrawRange(0, 0);
        }
      }),
    [line],
  );
  useEffect(
    () => () => {
      line.geometry.dispose();
      (line.material as Material).dispose();
    },
    [line],
  );

  useFrame(() => {
    const pose = useLive.getState().pose;
    if (!pose) {
      if (pts.current.length) {
        pts.current = [];
        line.geometry.setDrawRange(0, 0);
      }
      return;
    }
    if (!pose.ok || pose.at === lastAt.current) return;
    lastAt.current = pose.at;
    const x = pose.T[3],
      y = pose.T[7],
      z = pose.T[11];
    const P = pts.current;
    const n = P.length;
    if (n >= 3) {
      const dx = x - P[n - 3],
        dy = y - P[n - 2],
        dz = z - P[n - 1];
      if (dx * dx + dy * dy + dz * dz < 9) return; // < 3 mm: skip
    }
    P.push(x, y, z);
    if (P.length > N * 3) P.splice(0, P.length - N * 3);
    draw();
  });

  return <primitive object={line} visible={visible} />;
}

// ------------------------------------------------------------------ the finished mesh (plan F4)
/**
 * After a stop, "Make mesh" of that scan puts its mesh (result/mesh.ply) in place of the live
 * model, without moving the camera, twice: the tracked mesh as soon as the job's Track stage is
 * done (lib/scanMesh.ts; the later stages improve it), and the finished mesh when the job is done.
 * A job that fails or is cancelled before that leaves the live model; after it, the tracked mesh.
 * A new scan (or "New scan") drops it.
 */
function useFinishedMesh(): BufferGeometry | null {
  const last = useSession((s) => s.lastStopped);
  const job = useScanJob(last?.scan.id);
  const meshUrl = useProjects((s) => (last ? s.details[last.projectId]?.scans.find((x) => x.id === last.scan.id)?.result?.mesh_url : undefined));
  const proc = useProcess((s) => (last ? s.entries[processKey(last.projectId, last.scan.id)]?.state : undefined));
  const [shown, setShown] = useState<{ sid: string; jobId: string; finished: boolean; geometry: BufferGeometry } | null>(null);
  const shownRef = useRef(shown);
  const show = (next: typeof shown) => {
    if (shownRef.current && shownRef.current.geometry !== next?.geometry) shownRef.current.geometry.dispose();
    shownRef.current = next;
    setShown(next);
  };
  const stage = scanMeshStage(job, proc);
  // what to put on screen: nothing new while the live model stays; the tracked mesh once; the finished one once
  const want = job && stage !== "live" ? `${job.id}:${stage}` : null;
  const procRef = useRef(proc);
  procRef.current = proc;
  const pid = last?.projectId ?? null;
  const sid = last?.scan.id ?? null;

  useEffect(() => {
    if (!pid || !sid || !want || !job) return;
    const finished = stage === "finished";
    const cur = shownRef.current;
    if (cur && cur.sid === sid && cur.jobId === job.id && (cur.finished || !finished)) return;
    const ctrl = new AbortController();
    const jobId = job.id;
    const current = procRef.current?.current;
    const url = versionedUrl(current?.mesh_url || meshUrl || api.fileUrl(pid, sid, "mesh.ply"), current?.version);
    api
      .fetchBinary(url, undefined, ctrl.signal)
      .then(async (buf) => {
        const { plyGeometry, readPly } = await import("../../three/ply"); // the PLY reader only when needed
        if (!ctrl.signal.aborted) show({ sid, jobId, finished, geometry: plyGeometry(readPly(buf)) });
      })
      .catch((e: unknown) => {
        if ((e as { name?: string }).name === "AbortError") return;
        // what is on screen stays; the post-scan card's "Open result" still opens the mesh
        toast.error(finished ? "Couldn't show the finished mesh here" : "Couldn't show the mesh so far here", e);
      });
    return () => ctrl.abort();
  }, [pid, sid, want, meshUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  // dropped with its scan (a new scan, "New scan") and when the view closes
  useEffect(() => {
    if (shownRef.current && shownRef.current.sid !== sid) show(null);
  }, [sid]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(
    () => () => {
      shownRef.current?.geometry.dispose();
      shownRef.current = null;
    },
    [],
  );

  return shown && shown.sid === sid ? shown.geometry : null;
}

function FinishedMesh({ geometry, onBounds }: { geometry: BufferGeometry; onBounds: (boxCv: Box3 | null) => void }) {
  const mat = useMemo(() => new MeshMatcapMaterial({ matcap: clayMatcap(), side: DoubleSide }), []);
  useEffect(() => () => mat.dispose(), [mat]);
  useEffect(() => {
    // "F" frames this mesh now; the grid moves under it; the camera stays where it is
    const s = geometry.boundingSphere;
    if (s) setLiveSphere(s);
    liveModel.boxCv = geometry.boundingBox?.clone() ?? null;
    onBounds(liveModel.boxCv);
  }, [geometry]); // eslint-disable-line react-hooks/exhaustive-deps
  return <mesh geometry={geometry} material={mat} />;
}

// ------------------------------------------------------------------ canvas
function Scene({
  showGrid,
  showTrail,
  finishedHolder,
  framing,
  trail,
}: {
  showGrid: boolean;
  showTrail: boolean;
  /** The finished mesh (FinishedMeshKeeper, outside the Canvas). */
  finishedHolder: FinishedHolder;
  framing: FramingKeep;
  trail: TrailKeep;
}) {
  const finished = useSyncExternalStore(finishedHolder.subscribe, finishedHolder.get);
  const [gridY, setGridY] = useState(-110);
  const lastGrid = useRef(-110);
  const turned = useUpsideDown(); // cameras mounted upside down: the view turns about its line of sight
  const onBounds = (boxCv: Box3 | null) => {
    // Grid just under the model: three.js min y = −(OpenCV max y) (OpenCV min y for cameras mounted upside down).
    const y = boxCv ? gridYUnder(boxCv.min.y, boxCv.max.y, 1) : -110;
    if (Math.abs(y - lastGrid.current) > 3) {
      lastGrid.current = y;
      setGridY(y);
    }
  };
  // the setting switched with a model shown: the floor and the sphere "F" frames follow the turned world at once,
  // and the view frames the model from the usual side, as the viewer pages do (not on the first render)
  const lastTurned = useRef(turned);
  useEffect(() => {
    if (lastTurned.current === turned) return;
    lastTurned.current = turned;
    setLiveSphere(liveModel.sphereCv);
    onBounds(liveModel.boxCv);
    const s = liveModel.sphere;
    if (s) viewBus.emit({ type: "frame", animate: false, direction: HOME_DIR, sphere: { center: [s.center.x, s.center.y, s.center.z], radius: s.radius }, margin: 0.92 });
  }, [turned]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <StudioEnvironment intensity={0.5} />
      <StudioLights />
      <OrbitControls
        makeDefault
        target={HOME_TARGET_ARR}
        enableDamping
        dampingFactor={0.12}
        zoomToCursor
        screenSpacePanning
        minDistance={20}
        maxDistance={9000}
      />
      <CameraRig getBounds={() => liveModel.sphere ?? HOME_SPHERE} defaultDirection={HOME_DIR} />
      <group rotation={cvRotation(turned)}>
        <group visible={!finished}>
          <LiveMesh onBounds={onBounds} framing={framing} />
        </group>
        {finished ? <FinishedMesh geometry={finished} onBounds={onBounds} /> : null}
        <LiveScanner />
        <GhostScanner />
        <Trail visible={showTrail} keep={trail} />
      </group>
      {showGrid ? <SceneGrid y={gridY} /> : null}
      <AxisGizmo margin={[62, 62]} />
    </>
  );
}

/** The finished mesh as useFinishedMesh has it, handed to the Scene without rendering the Canvas around it. */
type FinishedHolder = { get: () => BufferGeometry | null; set: (g: BufferGeometry | null) => void; subscribe: (fn: () => void) => () => void };

function finishedHolder(): FinishedHolder {
  let value: BufferGeometry | null = null;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    set: (g) => {
      if (g === value) return;
      value = g;
      for (const fn of [...listeners]) fn();
    },
    subscribe: (fn) => {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
  };
}

/**
 * Holds the finished mesh outside the Canvas (a new canvas after a lost WebGL context does not download it again) and
 * in a component of its own: its stores' changes (job progress) render this, not the Canvas.
 */
function FinishedMeshKeeper({ holder }: { holder: FinishedHolder }) {
  const finished = useFinishedMesh();
  useLayoutEffect(() => holder.set(finished), [holder, finished]);
  return null;
}

/** Memoised: the page around it renders for reasons that do not concern the 3D view. */
export const LiveCanvas = memo(function LiveCanvas({ showGrid, showTrail }: { showGrid: boolean; showTrail: boolean }) {
  const finished = useMemo(finishedHolder, []);
  // what lives in the scene but must outlast a new canvas after a lost WebGL context (ContextRecovery.tsx)
  const framing = useMemo<FramingKeep>(() => ({ latest: { current: { framed: false, follow: true, lastR: 0 } }, kept: { current: null } }), []);
  const trail = useMemo<TrailKeep>(() => ({ pts: { current: [] }, lastAt: { current: 0 } }), []);
  const recovery = useCanvasRecovery(() => {
    framing.kept.current = { ...framing.latest.current };
  });
  return (
    <div className="absolute inset-0" role="img" aria-label="Live 3D model of the scan">
      <FinishedMeshKeeper holder={finished} />
      <Canvas
        key={recovery.key}
        dpr={[1, 2]}
        gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
        camera={{ fov: 40, near: 2, far: 60000, position: [330, 380, 340] }}
        onCreated={({ gl }) => {
          gl.toneMapping = NeutralToneMapping;
          gl.setClearColor(0x000000, 0);
        }}
      >
        <ContextRecovery recovery={recovery}>
          <Scene showGrid={showGrid} showTrail={showTrail} finishedHolder={finished} framing={framing} trail={trail} />
        </ContextRecovery>
      </Canvas>
    </div>
  );
});
