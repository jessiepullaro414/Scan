/**
 * Checks for the clay matcap's texture (`npm test`): it holds its pixels in memory (a DataTexture, so a lost WebGL
 * context cannot leave it blank) and is set up as the CanvasTexture it replaces was: the same way up (rows turned over,
 * as a CanvasTexture's flipY does on upload), sRGB, linear filtering with mipmaps. Plain TypeScript run by Node.
 */
import { CanvasTexture, LinearFilter, LinearMipmapLinearFilter, RGBAFormat, SRGBColorSpace, UnsignedByteType } from "three";
import { clayTexture, flipRows } from "./materials.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`materials.test: ${what}`);
}

// 2 x 3 pixels, each pixel's bytes saying its row and column
const W = 2;
const H = 3;
const px = new Uint8ClampedArray(W * H * 4);
for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) px.set([y, x, 100 + y, 200], (y * W + x) * 4);

const f = flipRows(px, W, H);
check(f instanceof Uint8Array && f.length === px.length, "flipRows: same size, bytes");
for (let y = 0; y < H; y++)
  for (let x = 0; x < W; x++) {
    const i = (y * W + x) * 4;
    check(f[i] === H - 1 - y && f[i + 1] === x && f[i + 2] === 100 + H - 1 - y && f[i + 3] === 200, `flipRows: row ${y} is the source's row ${H - 1 - y}, columns kept`);
  }
check(flipRows(flipRows(px, W, H), W, H).every((v, i) => v === px[i]), "flipRows twice: the picture as it was");

const t = clayTexture(px, W, H);
const ref = new CanvasTexture({ width: W, height: H } as unknown as HTMLCanvasElement); // the defaults it replaces
check(t.isDataTexture === true, "clay: a DataTexture (its pixels in memory)");
check(t.image.width === W && t.image.height === H && t.image.data instanceof Uint8Array, "clay: its size and bytes");
check((t.image.data as Uint8Array).every((v, i) => v === f[i]), "clay: the rows turned over");
check(t.flipY === false, "clay: no flip on upload (done here)");
check(ref.flipY === true, "a CanvasTexture flips on upload (so turning the rows over here keeps the picture the same way up)");
check(t.colorSpace === SRGBColorSpace, "clay: sRGB");
check(t.format === RGBAFormat && t.type === UnsignedByteType, "clay: RGBA bytes");
check(t.format === ref.format && t.type === ref.type, "clay: the CanvasTexture's format and type");
check(t.magFilter === LinearFilter && t.magFilter === ref.magFilter, "clay: the CanvasTexture's mag filter (linear)");
check(t.minFilter === LinearMipmapLinearFilter && t.minFilter === ref.minFilter, "clay: the CanvasTexture's min filter (mipmaps)");
check(t.generateMipmaps === true && t.generateMipmaps === ref.generateMipmaps, "clay: mipmaps made, as for the CanvasTexture");
check(t.premultiplyAlpha === ref.premultiplyAlpha && t.unpackAlignment === ref.unpackAlignment, "clay: the CanvasTexture's alpha and alignment");
check(t.wrapS === ref.wrapS && t.wrapT === ref.wrapT && t.anisotropy === ref.anisotropy && t.mapping === ref.mapping, "clay: the CanvasTexture's wrap, anisotropy, mapping");
check(t.version > 0, "clay: marked for upload");

console.log(`materials.test: ${checks} checks passed`);
