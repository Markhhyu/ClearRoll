import { preview8, previewSpace, type PreviewPixels } from './colorSpace';
import { decodeDisplay, displayByte } from './displayTransfer';

const linear = Float64Array.from({ length: 256 }, (_, i) => decodeDisplay(i / 255));

// Mean linear Y across the complete visible print, without the surround.
// Use the same tagged 8-bit pixels as the unmodified comparison canvas.
function meanY(image: PreviewPixels) {
  const { width, height, data } = preview8(image);
  if (width <= 0 || height <= 0 || data.byteLength !== width * height * 4) return 0;
  const p3 = previewSpace(image.colorSpace) === 'display-p3';
  const r = p3 ? .22897456 : .21263901, g = p3 ? .69173852 : .71516868;
  let total = 0, weight = 0;
  for (let i = 0; i < data.length; i += 4) {
    const alpha = data[i + 3]!;
    weight += alpha;
    total += alpha * (r * linear[data[i]!]! + g * linear[data[i + 1]!]! + (1 - r - g) * linear[data[i + 2]!]!);
  }
  return weight ? total / weight : 0;
}

/** The dimmer column is the reference so that matching cannot clip highlights.
 * Keep this pair of offsets for the row, including all its detail views. */
export function matchTrialLight(a: PreviewPixels, b: PreviewPixels): readonly [number, number] | null {
  if (a.width !== b.width || a.height !== b.height || previewSpace(a.colorSpace) !== previewSpace(b.colorSpace)) return null;
  const left = meanY(a), right = meanY(b);
  if (!(left > 0 && right > 0)) return null;
  const delta = Math.log2(right / left);
  return delta === 0 ? [0, 0] : delta < 0 ? [delta, 0] : [0, -delta];
}

/** Display-only copy. Never change the original pixels or the photographic recipe. */
export function dimTrial<T extends PreviewPixels>(image: T, stops: number): T {
  if (!Number.isFinite(stops) || stops > 0) throw Error('Invalid trial display adjustment');
  if (stops === 0) return image;
  const original = preview8(image);
  const factor = 2 ** stops;
  const curve = Uint8Array.from(linear, v => displayByte(v * factor));
  const data = original.data.slice();
  for (let i = 0; i < data.length; i += 4) {
    data[i] = curve[data[i]!]!;
    data[i + 1] = curve[data[i + 1]!]!;
    data[i + 2] = curve[data[i + 2]!]!;
  }
  return { ...image, format: 'rgba8', data };
}
