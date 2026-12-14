/**
 * The stress check's colour maps on a mesh geometry (FEATURE_PLAN X5b): the stress, the safety factor or the movement of
 * each vertex (lib/stress.ts makes the colours) written into the same `color` attribute the other maps use (made once,
 * updated in place when the map, the theme or the target change; nothing runs per frame). The surface material is the
 * confidence map's. The values stay with the stress tool (pages/viewer/useStressTool.ts), read once per check and map.
 */
import { BufferAttribute, type BufferGeometry } from "three";
import { stressColors, type StressPaint, type StressTheme } from "../lib/stress";
import { NOT_MEASURED } from "./confidence";
import { SRGB_TO_LINEAR } from "./materials";

type Paint = { paint: StressPaint; theme: StressTheme; attr: BufferAttribute; version: number };

/** Give `g` the colours of `paint`. False when there is none, or it is not for this geometry's vertices. */
export function applyStressColors(g: BufferGeometry, theme: StressTheme, paint: StressPaint | null): boolean {
  if (!paint || paint.values.length !== g.getAttribute("position")?.count) return false;
  let attr = g.getAttribute("color") as BufferAttribute | undefined;
  const kept = g.userData.stressPaint as Paint | null | undefined;
  // another map writing the shared colours since bumps the attribute's version: then this one paints again
  if (attr && kept && kept.attr === attr && kept.version === attr.version && kept.paint === paint && kept.theme === theme) return true;
  if (attr && attr.itemSize === 4 && attr.array.length === paint.values.length * 4) {
    stressColors(paint, theme, SRGB_TO_LINEAR, NOT_MEASURED[theme], attr.array as Uint8Array);
    attr.needsUpdate = true;
  } else {
    attr = new BufferAttribute(stressColors(paint, theme, SRGB_TO_LINEAR, NOT_MEASURED[theme]), 4, true);
    g.setAttribute("color", attr);
  }
  g.userData.stressPaint = { paint, theme, attr, version: attr.version } satisfies Paint;
  g.userData.confidenceTheme = null; // the shared colours are no longer the confidence map's
  g.userData.deviationPaint = null; // nor the deviation map's
  g.userData.laserPaint = null; // nor the Lasers shading's
  return true;
}
