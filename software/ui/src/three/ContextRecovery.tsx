/**
 * Every 3D view's recovery from a lost WebGL context (contextLoss.ts says what is lost and why). Used by each canvas
 * of the app:
 *
 *     const recovery = useCanvasRecovery();
 *     <Canvas key={recovery.key} ...><ContextRecovery recovery={recovery}>...the scene...</ContextRecovery></Canvas>
 *
 * - The context comes back (the usual case): three.js makes its GPU objects again by itself; the pictures made per
 *   renderer follow `useGlGeneration()` (the studio environment and the axis gizmo, Studio.tsx), and one frame is
 *   drawn once they are made. Everything else (mesh, shading, camera, marks) is untouched.
 * - It stays lost (LOST_WAITS_MS) and a new context can be had: the Canvas gets a new key, so a new canvas and
 *   renderer; the camera and the orbit centre are put back as they were. What the scene draws comes from the page
 *   (props, stores), so nothing is downloaded again; LiveCanvas keeps its own bits through `onRemount`.
 */
import { useThree } from "@react-three/fiber";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Quaternion, Vector3, type PerspectiveCamera } from "three";
import { canMakeContextNow, watchContextLoss } from "./contextLoss";

const GlGeneration = createContext(0);

/** How many times this canvas's context came back: what a renderer made on the GPU only is made again on a change. */
export function useGlGeneration(): number {
  return useContext(GlGeneration);
}

/** The view to put back on a new canvas. */
type ViewKeep = { position: Vector3; quaternion: Quaternion; up: Vector3; zoom: number; near: number; far: number; target: Vector3 | null };

type Controls = { target?: Vector3; update?: () => void };

export type CanvasRecovery = {
  /** The Canvas's key: changes when a lost context did not come back. */
  key: number;
  /** The view kept for the new canvas (taken once it is put back). */
  view: { current: ViewKeep | null };
  /** Makes a new canvas showing `view`. */
  remount: (view: ViewKeep) => void;
};

/** The canvas's recovery state, kept outside the Canvas; `onRemount` runs just before a new canvas is made. */
export function useCanvasRecovery(onRemount?: () => void): CanvasRecovery {
  const [key, setKey] = useState(0);
  const view = useRef<ViewKeep | null>(null);
  const before = useRef(onRemount);
  before.current = onRemount;
  return useMemo(
    () => ({
      key,
      view,
      remount: (v: ViewKeep) => {
        view.current = v;
        before.current?.();
        setKey((k) => k + 1);
      },
    }),
    [key],
  );
}

/** Inside the Canvas, around the whole scene. */
export function ContextRecovery({ recovery, children }: { recovery: CanvasRecovery; children: ReactNode }) {
  const gl = useThree((s) => s.gl);
  const get = useThree((s) => s.get);
  const controls = useThree((s) => s.controls) as unknown as Controls | null;
  const invalidate = useThree((s) => s.invalidate);
  const [generation, setGeneration] = useState(0);
  const remount = useRef(recovery.remount);
  remount.current = recovery.remount;

  useEffect(
    () =>
      watchContextLoss(gl.domElement, (how) => {
        if (how === "restored") {
          setGeneration((g) => g + 1); // drawn by the effect below, once the environment is made again
          return;
        }
        if (!canMakeContextNow()) return false; // no new context to be had yet: wait again
        const state = get();
        const camera = state.camera as PerspectiveCamera;
        const target = (state.controls as unknown as Controls | null)?.target;
        remount.current({
          position: camera.position.clone(),
          quaternion: camera.quaternion.clone(),
          up: camera.up.clone(),
          zoom: camera.zoom,
          near: camera.near,
          far: camera.far,
          target: target ? target.clone() : null,
        });
      }),
    [gl, get],
  );

  // after the effects of the scene (the environment, the gizmo) made their pictures again: draw
  useEffect(() => {
    if (generation) invalidate();
  }, [generation, invalidate]);

  // a new canvas: the view as it was (after the camera rig's own first framing, which runs before this parent's effect)
  useEffect(() => {
    const v = recovery.view.current;
    if (!v || !controls) return;
    recovery.view.current = null;
    const camera = get().camera as PerspectiveCamera;
    camera.position.copy(v.position);
    camera.quaternion.copy(v.quaternion);
    camera.up.copy(v.up);
    camera.zoom = v.zoom;
    camera.near = v.near;
    camera.far = v.far;
    camera.updateProjectionMatrix();
    if (v.target && controls.target) controls.target.copy(v.target);
    controls.update?.();
    invalidate();
  }, [controls, recovery.view, get, invalidate]);

  return <GlGeneration.Provider value={generation}>{children}</GlGeneration.Provider>;
}
