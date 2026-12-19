/** Materials: a procedural clay matcap (no texture download) and the live-mesh material. */
import {
  DataTexture,
  DoubleSide,
  LinearFilter,
  LinearMipmapLinearFilter,
  MeshStandardMaterial,
  RGBAFormat,
  SRGBColorSpace,
  UnsignedByteType,
} from "three";

let clay: DataTexture | null = null;

/**
 * A neutral "clay" matcap: soft key light top-left, cool rim bottom-right. Drawn once on a 2D canvas, whose pixels are
 * read back at once: the texture holds them in memory, so three.js can upload them again into any renderer at any
 * time (after a lost WebGL context too; a GPU reset may wipe an accelerated 2D canvas, which made clay surfaces black).
 */
export function clayMatcap(): DataTexture {
  if (clay) return clay;
  const c = drawClay();
  clay = clayTexture(c.getContext("2d")!.getImageData(0, 0, c.width, c.height).data, c.width, c.height);
  return clay;
}

/**
 * The matcap texture over a canvas's RGBA pixels (rows top to bottom), set up as a CanvasTexture of that canvas would
 * be: the same picture the same way up (the rows turned over here, as a CanvasTexture's flipY does on upload), sRGB,
 * linear filtering with mipmaps.
 */
export function clayTexture(rgba: ArrayLike<number>, w: number, h: number): DataTexture {
  const t = new DataTexture(flipRows(rgba, w, h), w, h, RGBAFormat, UnsignedByteType);
  t.colorSpace = SRGBColorSpace;
  t.magFilter = LinearFilter; // a DataTexture's defaults are Nearest, no mipmaps, no flip, alignment 1
  t.minFilter = LinearMipmapLinearFilter;
  t.generateMipmaps = true;
  t.flipY = false;
  t.unpackAlignment = 4;
  t.needsUpdate = true;
  return t;
}

/** RGBA pixels with the rows in the other order (bottom to top), as a new array. */
export function flipRows(rgba: ArrayLike<number>, w: number, h: number): Uint8Array {
  const row = w * 4;
  const out = new Uint8Array(row * h);
  for (let y = 0; y < h; y++) {
    const from = (h - 1 - y) * row;
    for (let i = 0; i < row; i++) out[y * row + i] = rgba[from + i];
  }
  return out;
}

function drawClay(): HTMLCanvasElement {
  const S = 256;
  const r = S / 2;
  const c = document.createElement("canvas");
  c.width = c.height = S;
  const g = c.getContext("2d")!;
  g.fillStyle = "#2b2a28";
  g.fillRect(0, 0, S, S);
  g.save();
  g.beginPath();
  g.arc(r, r, r, 0, Math.PI * 2);
  g.clip();

  let grad = g.createRadialGradient(r * 0.7, r * 0.58, r * 0.04, r * 0.95, r * 0.95, r * 1.08);
  grad.addColorStop(0, "#f3efe8");
  grad.addColorStop(0.28, "#d6d0c6");
  grad.addColorStop(0.62, "#9a958c");
  grad.addColorStop(0.88, "#5a5751");
  grad.addColorStop(1, "#3a3835");
  g.fillStyle = grad;
  g.fillRect(0, 0, S, S);

  // cool rim light from the lower right
  grad = g.createRadialGradient(r * 0.62, r * 0.6, r * 0.7, r, r, r * 1.02);
  grad.addColorStop(0, "rgba(150,180,225,0)");
  grad.addColorStop(0.82, "rgba(150,180,225,0)");
  grad.addColorStop(1, "rgba(150,180,225,0.38)");
  g.fillStyle = grad;
  g.fillRect(0, 0, S, S);

  // soft specular
  grad = g.createRadialGradient(r * 0.66, r * 0.52, 0, r * 0.66, r * 0.52, r * 0.32);
  grad.addColorStop(0, "rgba(255,255,255,0.5)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, S, S);
  g.restore();
  return c;
}

/**
 * The live mesh: quality vertex colours, smooth normals, two-sided (open scans), with back
 * faces darkened so the inside of a partial surface reads as "inside".
 */
export function liveMeshMaterial(): MeshStandardMaterial {
  const m = new MeshStandardMaterial({
    vertexColors: true,
    roughness: 0.58,
    metalness: 0.0,
    side: DoubleSide,
    envMapIntensity: 0.9,
  });
  m.onBeforeCompile = (shader) => {
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <color_fragment>",
      [
        "#include <color_fragment>",
        // quality colours as a tint over light clay: the shape stays readable, the colour still says good / thin
        "  diffuseColor.rgb = mix(vec3(0.5), diffuseColor.rgb, 0.78);",
        "  if (!gl_FrontFacing) diffuseColor.rgb = mix(diffuseColor.rgb, vec3(0.16, 0.17, 0.19), 0.72);",
      ].join("\n"),
    );
  };
  m.customProgramCacheKey = () => "ohs-live-mesh";
  return m;
}

/** sRGB byte → linear byte (vertex colours are interpreted as linear by three.js). */
export const SRGB_TO_LINEAR = (() => {
  const t = new Uint8Array(256);
  for (let i = 0; i < 256; i++) {
    const c = i / 255;
    const l = c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    t[i] = Math.round(l * 255);
  }
  return t;
})();
