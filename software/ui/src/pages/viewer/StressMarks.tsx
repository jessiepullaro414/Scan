/**
 * The stress check in the 3D view (FEATURE_PLAN X5b): each picked face lit over the mesh (held faces in blue, pushed
 * faces in magenta, the triangles the engine grew the click to), a label at the point clicked ("Held 1", "Pushed 2"
 * with its force), and for a pushed face an arrow showing which way it is pushed. While the tool takes clicks, a dot
 * follows the cursor in the colour of the face the next click adds. Nothing here touches the mesh's geometry: the faces
 * are an index over its own positions (RegionOverlay), the arrows small meshes of their own.
 */
import { Html, Line } from "@react-three/drei";
import { useThree } from "@react-three/fiber";
import { memo, useEffect, useMemo, type RefObject } from "react";
import { Quaternion, Vector3, type BufferGeometry, type Mesh } from "three";
import type { PickRole } from "../../lib/stress";
import { overlayMaterial, RegionOverlay } from "./FitTool";
import { useSurfacePick } from "./picking";

type Vec3 = [number, number, number];

export const HELD_COLOR = "#4c8dff";
export const PUSHED_COLOR = "#e040fb";

/** One picked face as the view draws it. `push`: the unit direction a pushed face is pushed (null while not known). */
export type StressMark = { id: number; role: PickRole; label: string; point: Vec3; tris: Uint32Array | null; push: Vec3 | null; busy: boolean };

const UP = new Vector3(0, 1, 0);

/** A pushed face's arrow: a line ending at the point, with a cone pointing into the part. */
const PushArrow = memo(function PushArrow({ point, dir, length }: { point: Vec3; dir: Vec3; length: number }) {
  const { tail, cone, q } = useMemo(() => {
    const d = new Vector3(...dir).normalize();
    const p = new Vector3(...point);
    const head = length * 0.28;
    return {
      tail: [p.clone().addScaledVector(d, -length).toArray(), p.clone().addScaledVector(d, -head).toArray()] as Vec3[],
      cone: p.clone().addScaledVector(d, -head / 2).toArray() as Vec3,
      q: new Quaternion().setFromUnitVectors(UP, d),
    };
  }, [point, dir, length]);
  return (
    <group>
      <Line points={tail} color={PUSHED_COLOR} lineWidth={2.5} depthTest={false} renderOrder={12} transparent />
      <mesh position={cone} quaternion={q} renderOrder={12}>
        <coneGeometry args={[length * 0.09, length * 0.28, 16]} />
        <meshBasicMaterial color={PUSHED_COLOR} depthTest={false} transparent />
      </mesh>
    </group>
  );
});

export function StressMarks({
  marks,
  picking,
  role,
  onPick,
  target,
  geometry,
  markerRadius,
  arrowLength,
}: {
  marks: StressMark[];
  /** Clicks on the surface add a face. */
  picking: boolean;
  /** The kind of face the next click adds. */
  role: PickRole;
  onPick: (p: Vec3) => void;
  target: RefObject<Mesh | null>;
  geometry: BufferGeometry;
  markerRadius: number;
  arrowLength: number;
}) {
  const held = useMemo(() => overlayMaterial(HELD_COLOR, 0.5), []);
  const pushed = useMemo(() => overlayMaterial(PUSHED_COLOR, 0.5), []);
  useEffect(
    () => () => {
      held.dispose();
      pushed.dispose();
    },
    [held, pushed],
  );
  const { hover } = useSurfacePick(picking, target, (h) => onPick(h.p), "crosshair", true);
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => invalidate(), [marks, invalidate]);
  const r = markerRadius;
  return (
    <group>
      {marks.map((m) => (
        <group key={m.id}>
          {m.tris && m.tris.length ? <RegionOverlay tris={m.tris} base={geometry} material={m.role === "hold" ? held : pushed} /> : null}
          {m.role === "load" && m.push ? <PushArrow point={m.point} dir={m.push} length={arrowLength} /> : null}
          <mesh position={m.point} renderOrder={11}>
            <sphereGeometry args={[r * 0.8, 14, 10]} />
            <meshBasicMaterial color={m.role === "hold" ? HELD_COLOR : PUSHED_COLOR} depthTest={false} transparent />
          </mesh>
          <Html position={m.point} zIndexRange={[25, 0]} className="html-label" style={{ pointerEvents: "none" }}>
            <div
              className="ml-2.5 -translate-y-1/2 whitespace-nowrap rounded-full border bg-[rgb(17_20_25/0.88)] px-2 py-0.5 text-[11px] font-semibold text-white shadow"
              style={{ borderColor: m.role === "hold" ? HELD_COLOR : PUSHED_COLOR }}
            >
              {m.label}
              {m.busy ? <span className="font-normal text-white/70"> · finding the face…</span> : null}
            </div>
          </Html>
        </group>
      ))}
      {picking && hover ? (
        <mesh position={hover} renderOrder={12}>
          <sphereGeometry args={[r * 0.8, 14, 10]} />
          <meshBasicMaterial color={role === "hold" ? HELD_COLOR : PUSHED_COLOR} depthTest={false} transparent opacity={0.85} />
        </mesh>
      ) : null}
    </group>
  );
}
