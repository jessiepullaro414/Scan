/**
 * The result viewer's 3D view: the processed mesh (clay matcap, studio PBR, normals or the
 * confidence map with the sigma under the cursor, the deviation map with the move under it, the Lasers
 * shading with the distance to the laser points under it), an optional wireframe overlay and laser point
 * cloud, the two-click distance tool, the fitted shapes (FitTool.tsx), the Check panel's picked area
 * (CheckMark.tsx), the part's axes when it has a coordinate system (PartAxes.tsx) and the Section tool's plane,
 * cut and three clicked points (SectionMarks.tsx; hiding the front is the model's clipping), and the comparison with a
 * reference (the "Against the reference" shading with the deviation under the cursor, the reference as a faint ghost,
 * the area picked in the Compare panel: ReferenceMark.tsx), the Flush tool's two clicks and the stations along the seam
 * (FlushMarks.tsx), the stress check's picked faces and its colour map with the value under the cursor (StressMarks.tsx,
 * three/stress.ts; FEATURE_PLAN X5b), and pictures of the view for the report (ViewCapture.tsx). Renders on demand (no
 * work while the view is still).
 */
import { Bvh, Html, Line, OrbitControls } from "@react-three/drei";
import { Canvas, useThree } from "@react-three/fiber";
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import {
  DoubleSide,
  type Group,
  MeshBasicMaterial,
  MeshMatcapMaterial,
  MeshNormalMaterial,
  MeshStandardMaterial,
  NeutralToneMapping,
  Plane,
  Raycaster,
  Sphere,
  Triangle,
  Vector2,
  Vector3,
  type BufferGeometry,
  type Material,
  type Mesh,
} from "three";
import { useUi } from "../../store/ui";
import { CameraRig } from "../../three/CameraRig";
import { ContextRecovery, useCanvasRecovery } from "../../three/ContextRecovery";
import type { FitKind, FlushAnswer, PartFrameView, SectionAnswer, SectionPlane } from "../../api/types";
import { deviationReadout, interpolateMove } from "../../lib/deviation";
import { laserReadout } from "../../lib/lasers";
import { referenceReadout, stateAt, STATE_OFF_REFERENCE } from "../../lib/reference";
import { stressReadout, type PickRole, type StressPaint } from "../../lib/stress";
import { applyConfidenceColors, confidenceMaterial, filledGeometry, filledMaterial, SIGMA_NONE_MM, sigmaOf } from "../../three/confidence";
import { cvRotation, cvToThree, gridYUnder, matrixFromRowMajor } from "../../three/coords";
import { clipNormal } from "../../lib/upsideDown";
import { useUpsideDown } from "../../store/device";
import { applyDeviationColors, deviationOf } from "../../three/deviation";
import { applyLaserColors, laserValuesOf } from "../../three/lasers";
import { applyStressColors } from "../../three/stress";
import { clayMatcap } from "../../three/materials";
import { AxisGizmo, SceneGrid, StudioEnvironment, StudioLights, useThemeColors } from "../../three/Studio";
import { CheckMark } from "./CheckMark";
import { FitTool, type FitItem } from "./FitTool";
import { PartAxes } from "./PartAxes";
import { useSurfacePick } from "./picking";
import { SectionMarks } from "./SectionMarks";
import { FlushMarks } from "./FlushMarks";
import { StressMarks, type StressMark } from "./StressMarks";
import { ViewCapture, type CaptureMark } from "./ViewCapture";
import { ReferenceMark, type ReferenceLit } from "./ReferenceMark";
import { refDeviationOf, applyReferenceColors } from "./referenceShading";
import type { CheckLit } from "./useCheck";

export type Shading = "clay" | "studio" | "normals" | "confidence" | "deviation" | "lasers" | "reference" | "stress";

/** The shadings that paint a per-vertex map into the geometry's colours (the rest need none). */
const isMap = (s: Shading) => s === "confidence" || s === "deviation" || s === "lasers" || s === "reference" || s === "stress";
export type Vec3 = [number, number, number];
export type Measurement = { id: number; a: Vec3; b: Vec3 };
const NO_MARKS: CaptureMark[] = [];

/** The default view direction of the result views (three.js coordinates). */
export const VIEW_DIR: [number, number, number] = [0.42, 0.5, 1];

const tuple = (v: Vector3): Vec3 => [v.x, v.y, v.z];

/**
 * How the raycast tree splits its boxes: three-mesh-bvh's CENTER (the value of its constant, the
 * library is not a direct dependency). drei's default, SAH, takes about five times as long to
 * build and froze the page for seconds on a large mesh; the hits and the time per ray are the same.
 * The tree is built `indirect` (a list of the triangles of its own): the mesh's index keeps the
 * file's order, so a hit's `faceIndex` is the file's triangle, which the Fit tool sends to the
 * engine, and the fits' regions index the same triangles. Measured on 845k triangles: the same build
 * time (about 420 ms in Node), 4 bytes per triangle, about 1 µs more per ray.
 */
export const BVH_SPLIT_CENTER = 0;

/** The surface material of the result views (also used by the Process page). */
export function useMaterial(shading: Shading): Material {
  const mat = useMemo(() => {
    const common = { side: DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 };
    if (shading === "normals") return new MeshNormalMaterial(common);
    if (shading === "studio") return new MeshStandardMaterial({ ...common, color: "#a9afb8", roughness: 0.5, metalness: 0.08, envMapIntensity: 0.85 });
    if (isMap(shading)) return confidenceMaterial(); // vertex colours, no-value parts (alpha 0) striped
    return new MeshMatcapMaterial({ ...common, matcap: clayMatcap() });
  }, [shading]);
  useEffect(() => () => mat.dispose(), [mat]);
  return mat;
}

/** "light" / "dark": the confidence and deviation maps' steps follow the theme. */
export function useTheme(): "light" | "dark" {
  return useUi((s) => s.theme) === "light" ? "light" : "dark";
}

/**
 * The mesh with the chosen shading and an optional wireframe overlay. `clip` (the Section tool's plane, in the scan's
 * frame) hides the part on the side its normal points to: three.js clipping on the model's own materials, so the
 * geometry is never rebuilt; moving the plane only changes the clipping plane's numbers (no shader is compiled again,
 * except once when the clipping is switched on or off).
 */
export function Model({
  geometry,
  shading,
  wireframe,
  meshRef,
  clip = null,
  referenceLimit = 0.3,
  stress = null,
}: {
  geometry: BufferGeometry;
  shading: Shading;
  wireframe: boolean;
  meshRef?: RefObject<Mesh | null>;
  clip?: { point: ArrayLike<number>; normal: ArrayLike<number> } | null;
  /** "Against the reference": the strongest colour at ± this (mm; the tolerance). */
  referenceLimit?: number;
  /** The "Stress" shading's map (FEATURE_PLAN X5b): its values, scale and target. */
  stress?: StressPaint | null;
}) {
  const theme = useTheme();
  const deviationLimit = useUi((s) => s.deviationLimit);
  const laserLimit = useUi((s) => s.laserLimit);
  const limit = shading === "lasers" ? laserLimit : shading === "reference" ? referenceLimit : deviationLimit;
  // the confidence map needs the mesh's sigmas, the deviation map its moves, the Lasers shading its
  // distances to the laser points, "Against the reference" the comparison; a mesh without them shows clay
  const map = useMemo(
    () =>
      shading === "confidence"
        ? applyConfidenceColors(geometry, theme)
        : shading === "deviation"
          ? applyDeviationColors(geometry, theme, limit)
          : shading === "lasers"
            ? applyLaserColors(geometry, theme, limit)
            : shading === "reference"
              ? applyReferenceColors(geometry, theme, limit)
              : shading === "stress"
                ? applyStressColors(geometry, theme, stress)
                : false,
    [geometry, shading, theme, limit, stress],
  );
  const mat = useMaterial(isMap(shading) && !map ? "clay" : shading);
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    if (map) invalidate(); // new colours (the theme or the limit changed) with the same material and geometry
  }, [map, theme, limit, stress, invalidate]);
  // faces made by hole filling: striped grey on top, whatever the shading (they were not measured)
  const filledG = useMemo(() => filledGeometry(geometry), [geometry]);
  const filledMat = useMemo(() => filledMaterial(theme), [theme]);
  useEffect(() => () => filledMat.dispose(), [filledMat]);
  // Dark lines over the light surface ("flat lines"), lighter over the normals view.
  const wireColor = shading === "normals" ? "#ffffff" : "#141a22";
  const wire = useMemo(
    () => new MeshBasicMaterial({ wireframe: true, color: wireColor, transparent: true, opacity: shading === "normals" ? 0.22 : 0.3, depthWrite: false }),
    [wireColor, shading],
  );
  useEffect(() => () => wire.dispose(), [wire]);
  // the clipping plane in three.js's world: the model sits under a group turned 180° about X, (x, y, z) -> (x, -y, -z)
  // (about Y, (-x, y, -z), for cameras mounted upside down: lib/upsideDown.ts); three.js keeps what has
  // normal . x + constant >= 0, so the plane's normal is turned over to hide its + side
  const turned = useUpsideDown();
  const clipPlane = useMemo(() => new Plane(), []);
  useEffect(() => {
    if (clip) {
      const n = clip.normal,
        p = clip.point;
      clipPlane.normal.set(...clipNormal([n[0], n[1], n[2]], turned));
      clipPlane.constant = n[0] * p[0] + n[1] * p[1] + n[2] * p[2];
    }
    invalidate();
  }, [clip, clipPlane, invalidate, turned]);
  const clipping = !!clip;
  useEffect(() => {
    for (const m of [mat, filledMat, wire]) {
      const had = (m.clippingPlanes?.length ?? 0) > 0;
      m.clippingPlanes = clipping ? [clipPlane] : null;
      if (had !== clipping) m.needsUpdate = true;
    }
    invalidate();
  }, [clipping, clipPlane, mat, filledMat, wire, invalidate]);
  return (
    <>
      <mesh ref={meshRef} geometry={geometry} material={mat} />
      {filledG ? <mesh geometry={filledG} material={filledMat} raycast={() => null} renderOrder={1} /> : null}
      {wireframe ? <mesh geometry={geometry} material={wire} raycast={() => null} renderOrder={1} /> : null}
    </>
  );
}

/** A sigma in words: "±0.042 mm" (more digits for the small ones). */
export function fmtSigma(s: number): string {
  return `±${s < 0.1 ? s.toFixed(3) : s < 1 ? s.toFixed(2) : s.toFixed(1)}\u202fmm`;
}

/**
 * The readout of a per-vertex map under the cursor: `value` is the value there (null: nothing to say,
 * "Not measured" / "new surface"), found by the caller from the triangle's corners and the weights.
 * Hidden while dragging, and where `text` has nothing to say (null).
 */
export function MapProbe({
  target,
  valueAt,
  text,
  deps,
}: {
  target: RefObject<Mesh | null>;
  /** The map's value at barycentric weights `w` of the triangle with corners a, b, c (null: none there). */
  valueAt: (a: number, b: number, c: number, w: number[]) => number | null;
  text: (v: number | null) => string | null;
  /** Reset the readout when this changes (the map's data). */
  deps: unknown;
}) {
  const gl = useThree((s) => s.gl);
  const camera = useThree((s) => s.camera);
  const invalidate = useThree((s) => s.invalidate);
  const [hit, setHit] = useState<{ p: Vec3; s: number | null } | null>(null);
  const valueRef = useRef(valueAt);
  valueRef.current = valueAt;

  useEffect(() => {
    const el = gl.domElement;
    const ray = new Raycaster() as Raycaster & { firstHitOnly?: boolean };
    ray.firstHitOnly = true;
    const ndc = new Vector2();
    const tri = new Triangle();
    const bary = new Vector3();
    let raf = 0;
    let last: PointerEvent | null = null;
    const show = (h: { p: Vec3; s: number | null } | null) => {
      setHit(h);
      invalidate();
    };
    const probe = () => {
      raf = 0;
      const mesh = target.current;
      if (!last || !mesh) return;
      if (last.buttons) return show(null); // orbiting or panning
      const r = el.getBoundingClientRect();
      ndc.set(((last.clientX - r.left) / r.width) * 2 - 1, -((last.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ndc, camera);
      const h = ray.intersectObject(mesh, false)[0];
      if (!h?.face) return show(null);
      const p = mesh.worldToLocal(h.point.clone()); // world frame (OpenCV, mm)
      const pos = mesh.geometry.getAttribute("position");
      const { a, b, c } = h.face;
      tri.setFromAttributeAndIndices(pos, a, b, c).getBarycoord(p, bary);
      show({ p: [p.x, p.y, p.z], s: valueRef.current(a, b, c, [bary.x, bary.y, bary.z]) });
    };
    const onMove = (e: PointerEvent) => {
      last = e;
      if (!raf) raf = requestAnimationFrame(probe);
    };
    const onLeave = () => {
      last = null;
      show(null);
    };
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerleave", onLeave);
    return () => {
      if (raf) cancelAnimationFrame(raf);
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerleave", onLeave);
      setHit(null);
    };
  }, [gl, camera, target, deps, invalidate]);

  const label = hit ? text(hit.s) : null;
  if (!hit || label === null) return null;
  return (
    <Html position={hit.p} zIndexRange={[25, 0]} className="html-label" style={{ pointerEvents: "none" }}>
      <div className="ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-white/15 bg-[rgb(17_20_25/0.88)] px-2 py-0.5 font-mono text-[11.5px] text-white shadow-lg tnum">
        {label}
      </div>
    </Html>
  );
}

/** The confidence map's readout: the sigma under the cursor, interpolated between the measured corners, or "Not measured" (a filled hole). */
function SigmaProbe({ target, sigma }: { target: RefObject<Mesh | null>; sigma: Float32Array }) {
  const valueAt = useCallback(
    (a: number, b: number, c: number, w: number[]) => {
      const s = [sigma[a], sigma[b], sigma[c]];
      const near = w.indexOf(Math.max(...w));
      let sum = 0;
      let ws = 0;
      for (let k = 0; k < 3; k++)
        if (s[k] < SIGMA_NONE_MM) {
          sum += Math.max(w[k], 0) * s[k];
          ws += Math.max(w[k], 0);
        }
      return s[near] < SIGMA_NONE_MM && ws > 0 ? sum / ws : null;
    },
    [sigma],
  );
  return <MapProbe target={target} valueAt={valueAt} text={(s) => (s === null ? "Not measured" : fmtSigma(s))} deps={sigma} />;
}

/** The deviation map's readout: "+0.034 mm (outward)", "−0.12 mm (inward)" or "new surface". */
export function DeviationProbe({ target, values }: { target: RefObject<Mesh | null>; values: Float32Array }) {
  const valueAt = useCallback((a: number, b: number, c: number, w: number[]) => interpolateMove(values, a, b, c, w), [values]);
  return <MapProbe target={target} valueAt={valueAt} text={deviationReadout} deps={values} />;
}

/**
 * The Lasers shading's readout: "+0.034 mm (lasers further out)", "−0.12 mm (lasers further in)"; nothing
 * where no laser point came near (most of the surface).
 */
export function LaserProbe({ target, values }: { target: RefObject<Mesh | null>; values: Float32Array }) {
  const valueAt = useCallback((a: number, b: number, c: number, w: number[]) => interpolateMove(values, a, b, c, w), [values]);
  return <MapProbe target={target} valueAt={valueAt} text={laserReadout} deps={values} />;
}

/** "Against the reference": the deviation under the cursor, or which kind of surface was not compared. */
function ReferenceProbe({ target, values, states }: { target: RefObject<Mesh | null>; values: Float32Array; states: Uint8Array }) {
  // the state rides on the value: Infinity = not on the reference, null = not measured (MapProbe passes one number)
  const valueAt = useCallback(
    (a: number, b: number, c: number, w: number[]) => {
      const s = stateAt(states, a, b, c, w);
      if (s === STATE_OFF_REFERENCE) return Infinity;
      if (s !== 0) return null;
      return interpolateMove(values, a, b, c, w);
    },
    [values, states],
  );
  const text = useCallback((v: number | null) => (v === Infinity ? referenceReadout(null, STATE_OFF_REFERENCE) : referenceReadout(v, v === null ? 1 : 0)), []);
  return <MapProbe target={target} valueAt={valueAt} text={text} deps={values} />;
}

/** The "Stress" shading's readout: the stress, the safety factor or the movement under the cursor. */
function StressProbe({ target, paint }: { target: RefObject<Mesh | null>; paint: StressPaint }) {
  const valueAt = useCallback((a: number, b: number, c: number, w: number[]) => interpolateMove(paint.values, a, b, c, w), [paint]);
  const text = useCallback((v: number | null) => stressReadout(paint.quantity, v), [paint]);
  return <MapProbe target={target} valueAt={valueAt} text={text} deps={paint} />;
}

/** The reference drawn over the scan as a faint ghost: its display mesh moved by `matrix` (16 numbers, row-major) into the scan's frame. */
function ReferenceGhost({ geometry, matrix }: { geometry: BufferGeometry; matrix: number[] }) {
  const ref = useRef<Group | null>(null);
  const invalidate = useThree((s) => s.invalidate);
  const mat = useMemo(
    () => new MeshStandardMaterial({ color: "#7fa8ff", roughness: 0.6, metalness: 0, transparent: true, opacity: 0.2, depthWrite: false, side: DoubleSide }),
    [],
  );
  useEffect(() => () => mat.dispose(), [mat]);
  useLayoutEffect(() => {
    const g = ref.current;
    if (!g) return;
    matrixFromRowMajor(matrix, g.matrix);
    g.matrixWorldNeedsUpdate = true;
    invalidate();
  }, [matrix, invalidate]);
  return (
    <group ref={ref} matrixAutoUpdate={false}>
      <mesh geometry={geometry} material={mat} raycast={() => null} renderOrder={2} />
    </group>
  );
}

function LaserCloud({ geometry, size }: { geometry: BufferGeometry; size: number }) {
  const hasColor = !!geometry.getAttribute("color");
  return (
    <points geometry={geometry} raycast={() => null} renderOrder={3}>
      <pointsMaterial size={size} sizeAttenuation={false} vertexColors={hasColor} color={hasColor ? "#ffffff" : "#ff3d6a"} depthWrite={false} transparent opacity={0.8} />
    </points>
  );
}

/**
 * One finished measurement: the line, its two end points and the distance label. Memoised, and the
 * line's points are kept between renders: the tool above renders again on every move of the cursor,
 * and drei's Line builds a new geometry whenever it is handed a new points array.
 */
const MeasurementMark = memo(function MeasurementMark({ m, color, r }: { m: Measurement; color: string; r: number }) {
  const { points, mid, d } = useMemo(() => {
    const a = new Vector3(...m.a);
    const b = new Vector3(...m.b);
    return { points: [m.a, m.b], mid: tuple(a.clone().add(b).multiplyScalar(0.5)), d: a.distanceTo(b) };
  }, [m.a, m.b]);
  return (
    <group>
      <Line points={points} color={color} lineWidth={2.2} depthTest={false} renderOrder={10} transparent />
      {points.map((p, i) => (
        <mesh key={i} position={p} renderOrder={11}>
          <sphereGeometry args={[r, 18, 14]} />
          <meshBasicMaterial color="#ffffff" depthTest={false} transparent />
        </mesh>
      ))}
      <Html position={mid} center zIndexRange={[30, 0]} className="html-label">
        <div className="rounded-full border border-white/15 bg-[rgb(17_20_25/0.9)] px-2.5 py-1 font-mono text-[12.5px] font-semibold text-white shadow-lg tnum">
          {d.toFixed(2)}&#8239;mm
        </div>
      </Html>
    </group>
  );
});

/** Picking (click without dragging) and hover feedback for the distance tool. */
function MeasureTool({
  enabled,
  target,
  onPick,
  pending,
  measurements,
  markerRadius,
}: {
  enabled: boolean;
  target: RefObject<Mesh | null>;
  onPick: (p: Vec3) => void;
  pending: Vec3 | null;
  measurements: Measurement[];
  markerRadius: number;
}) {
  const accent = useThemeColors().accent;
  const { hover, overFilled } = useSurfacePick(enabled, target, (h) => onPick(h.p));

  const r = markerRadius;
  return (
    <>
      {measurements.map((m) => (
        <MeasurementMark key={m.id} m={m} color={accent} r={r} />
      ))}
      {pending ? (
        <group>
          <mesh position={pending} renderOrder={11}>
            <sphereGeometry args={[r, 18, 14]} />
            <meshBasicMaterial color={accent} depthTest={false} transparent />
          </mesh>
          {hover ? <Line points={[pending, hover]} color={accent} lineWidth={1.5} dashed dashSize={r * 2} gapSize={r * 1.5} depthTest={false} renderOrder={10} transparent opacity={0.8} /> : null}
          {hover ? (
            <Html position={tuple(new Vector3(...pending).add(new Vector3(...hover)).multiplyScalar(0.5))} center className="html-label">
              <div className="rounded-full bg-[rgb(17_20_25/0.75)] px-2 py-0.5 font-mono text-[11.5px] text-white/90 tnum">
                {new Vector3(...pending).distanceTo(new Vector3(...hover)).toFixed(2)}&#8239;mm
              </div>
            </Html>
          ) : null}
        </group>
      ) : null}
      {enabled && hover ? (
        <mesh position={hover} renderOrder={12}>
          <sphereGeometry args={[r * 0.8, 14, 10]} />
          <meshBasicMaterial color={overFilled ? "#8a8781" : accent} depthTest={false} transparent opacity={0.85} />
        </mesh>
      ) : null}
      {enabled && hover && overFilled ? (
        <Html position={hover} zIndexRange={[25, 0]} className="html-label" style={{ pointerEvents: "none" }}>
          <div className="ml-3 -translate-y-1/2 whitespace-nowrap rounded-full border border-white/15 bg-[rgb(17_20_25/0.88)] px-2 py-0.5 text-[11.5px] text-white shadow-lg">
            Filled, not measured: pick a scanned spot
          </div>
        </Html>
      ) : null}
    </>
  );
}

export function ViewerCanvas({
  geometry,
  laser,
  shading,
  wireframe,
  showLaser,
  measure,
  measurements,
  pending,
  onPick,
  fit,
  fits,
  fitBusy,
  pickedFits,
  onFitPick,
  checkLit,
  frameKey,
  partFrame = null,
  section = null,
  reference = null,
  flush = null,
  stress = null,
  captureMarks = NO_MARKS,
}: {
  geometry: BufferGeometry;
  laser: BufferGeometry | null;
  shading: Shading;
  wireframe: boolean;
  showLaser: boolean;
  measure: boolean;
  measurements: Measurement[];
  pending: Vec3 | null;
  onPick: (p: Vec3) => void;
  /** The Fit tool is on. */
  fit: boolean;
  /** Fits made on this mesh. */
  fits: FitItem[];
  fitBusy: { p: Vec3; kind: FitKind } | null;
  pickedFits: number[];
  onFitPick: (p: Vec3, face: number) => void;
  /** The area of the Check panel lit on this mesh, if any. */
  checkLit: CheckLit | null;
  frameKey: number;
  /** The part's coordinate system, drawn at its origin; `outOfDate` draws it dashed. */
  partFrame?: { frame: PartFrameView; outOfDate: boolean } | null;
  /** The Section tool, while it is on (SectionMarks.tsx): its plane, the cut, the front hidden, the three points. */
  section?: { plane: SectionPlane | null; answer: SectionAnswer | null; hideFront: boolean; picking: boolean; points: Vec3[]; onPickPoint: (p: Vec3) => void } | null;
  /** The comparison with a reference (ComparePanel.tsx): its ghost over the scan, the area lit, the shading's limit. */
  reference?: { ghost: { geometry: BufferGeometry; matrix: number[] } | null; lit: ReferenceLit | null; limit: number } | null;
  /** The Flush tool, while it is on (FlushMarks.tsx): the two clicks and the stations along the seam. */
  flush?: { clicks: Vec3[]; answer: FlushAnswer | null; picking: boolean; onPick: (p: Vec3) => void } | null;
  /** The stress check (StressMarks.tsx; FEATURE_PLAN X5b): the picked faces, clicks that add one, the "Stress" map. */
  stress?: { marks: StressMark[]; picking: boolean; role: PickRole; onPick: (p: Vec3) => void; paint: StressPaint | null } | null;
  /** What a picture of the view for the report marks (ViewCapture.tsx): the fits' numbers and names at their places. */
  captureMarks?: CaptureMark[];
}) {
  const meshRef = useRef<Mesh | null>(null);
  const sigma = shading === "confidence" ? sigmaOf(geometry) : null;
  const moves = shading === "deviation" ? deviationOf(geometry) : null;
  const gaps = shading === "lasers" ? laserValuesOf(geometry) : null;
  const refDev = shading === "reference" ? refDeviationOf(geometry) : null;
  const stressPaint = shading === "stress" && stress?.paint && stress.paint.values.length === geometry.getAttribute("position").count ? stress.paint : null;
  const picking = !!section?.picking || !!flush?.picking || !!stress?.picking;
  const [bvh, setBvh] = useState(false);
  useEffect(() => {
    if (measure || fit || picking || sigma || moves || gaps || refDev || stressPaint) setBvh(true); // build the raycast acceleration on first use only
  }, [measure, fit, picking, sigma, moves, gaps, refDev, stressPaint]);

  const turned = useUpsideDown(); // cameras mounted upside down: the view turns about its line of sight
  const bounds = useMemo(() => {
    if (!geometry.boundingSphere) geometry.computeBoundingSphere();
    if (!geometry.boundingBox) geometry.computeBoundingBox();
    const s = geometry.boundingSphere!;
    return {
      sphere: new Sphere(cvToThree(s.center), s.radius),
      gridY: gridYUnder(geometry.boundingBox!.min.y, geometry.boundingBox!.max.y, 0.5),
      radius: s.radius,
      centre: [s.center.x, s.center.y, s.center.z] as Vec3,
    };
  }, [geometry, turned]);

  const markerRadius = Math.max(0.6, bounds.radius * 0.007);
  const clip = section?.hideFront && section.plane ? section.plane : null;
  const model = <Model geometry={geometry} shading={shading} wireframe={wireframe} meshRef={meshRef} clip={clip} referenceLimit={reference?.limit} stress={stressPaint} />;
  const recovery = useCanvasRecovery();
  return (
    // `isolate`: the labels in the view (fits, measurements) stack inside it, under the toolbar and the panels on top
    <div className="absolute inset-0 isolate" role="img" aria-label="3D view of the scan result">
      <Canvas
        key={recovery.key}
        frameloop="demand"
        dpr={[1, 2]}
        gl={{ antialias: true, alpha: true, powerPreference: "high-performance" }}
        camera={{ fov: 35, near: 1, far: 60000, position: [0, 200, 600] }}
        onCreated={({ gl }) => {
          gl.toneMapping = NeutralToneMapping;
          gl.setClearColor(0x000000, 0);
          gl.localClippingEnabled = true; // the Section tool's "hide the front" (materials without planes are not clipped)
        }}
      >
        <ContextRecovery recovery={recovery}>
        <StudioEnvironment intensity={shading === "studio" ? 0.55 : 0.4} />
        <StudioLights strength={shading === "studio" ? 0.75 : 0.6} />
        <OrbitControls makeDefault enableDamping dampingFactor={0.12} zoomToCursor screenSpacePanning minDistance={5} maxDistance={20000} />
        <CameraRig getBounds={() => bounds.sphere} defaultDirection={VIEW_DIR} autoFrameKey={`${frameKey}:${turned}`} />
        <group rotation={cvRotation(turned)}>
          {bvh ? (
            <Bvh firstHitOnly strategy={BVH_SPLIT_CENTER} indirect>
              {model}
            </Bvh>
          ) : (
            model
          )}
          {laser && showLaser ? <LaserCloud geometry={laser} size={1.6} /> : null}
          {sigma ? <SigmaProbe target={meshRef} sigma={sigma} /> : null}
          {moves ? <DeviationProbe target={meshRef} values={moves} /> : null}
          {gaps ? <LaserProbe target={meshRef} values={gaps} /> : null}
          {refDev ? <ReferenceProbe target={meshRef} values={refDev.values} states={refDev.states} /> : null}
          {stressPaint ? <StressProbe target={meshRef} paint={stressPaint} /> : null}
          {reference?.ghost ? <ReferenceGhost geometry={reference.ghost.geometry} matrix={reference.ghost.matrix} /> : null}
          {reference?.lit ? <ReferenceMark lit={reference.lit} geometry={geometry} /> : null}
          <MeasureTool enabled={measure} target={meshRef} onPick={onPick} pending={pending} measurements={measurements} markerRadius={markerRadius} />
          <FitTool enabled={fit} busy={fitBusy} target={meshRef} geometry={geometry} fits={fits} picked={pickedFits} markerRadius={markerRadius} onPick={onFitPick} />
          {checkLit ? <CheckMark lit={checkLit} geometry={geometry} /> : null}
          {partFrame ? <PartAxes frame={partFrame.frame} outOfDate={partFrame.outOfDate} length={Math.max(5, bounds.radius * 0.35)} /> : null}
          {section ? (
            <SectionMarks
              plane={section.plane}
              answer={section.answer}
              centre={bounds.centre}
              radius={bounds.radius}
              picking={section.picking}
              points={section.points}
              onPickPoint={section.onPickPoint}
              target={meshRef}
              markerRadius={markerRadius}
            />
          ) : null}
          {flush ? <FlushMarks clicks={flush.clicks} answer={flush.answer} picking={flush.picking} onPick={flush.onPick} target={meshRef} markerRadius={markerRadius} /> : null}
          {stress ? (
            <StressMarks
              marks={stress.marks}
              picking={stress.picking}
              role={stress.role}
              onPick={stress.onPick}
              target={meshRef}
              geometry={geometry}
              markerRadius={markerRadius}
              arrowLength={Math.max(5, bounds.radius * 0.18)}
            />
          ) : null}
        </group>
        <ViewCapture marks={captureMarks} />
        <SceneGrid y={bounds.gridY} />
        <AxisGizmo margin={[62, 62]} />
        </ContextRecovery>
      </Canvas>
    </div>
  );
}
