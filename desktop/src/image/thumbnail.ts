// thumbnail.ts — small JPEG object URLs for the filmstrip and the grid.
//
// Browser-only (OffscreenCanvas + ImageData); it lives beside the colour
// helpers rather than in `state/`, so the pixel slots stay free of DOM code.

import type { DisplayImage } from '@shared/displayImage';
import { imageData, preview8 } from './colorSpace';

export const THUMB_EDGE = 320;

/** rgba8/rgba16 → a small JPEG object URL (for an <img>). */
export async function rgbaToURL(img: DisplayImage, longEdge = THUMB_EDGE): Promise<string | null> {
  try {
    const s = Math.min(1, longEdge / Math.max(img.width, img.height));
    const w = Math.max(1, Math.round(img.width * s));
    const h = Math.max(1, Math.round(img.height * s));
    const src = imageData(img.format === 'rgba16' ? preview8(img, w, h) : img);
    const bmp = await createImageBitmap(src, { resizeWidth: w, resizeHeight: h, resizeQuality: 'medium' });
    let canvas: OffscreenCanvas;
    try {
      canvas = new OffscreenCanvas(w, h);
      // Persist thumbnails as managed sRGB JPEGs so old runtimes and the OS
      // thumbnail cache can consume them too; drawImage performs the conversion.
      canvas.getContext('2d', { colorSpace: 'srgb' })!.drawImage(bmp, 0, 0);
    } finally { bmp.close(); }
    const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.85 });
    return URL.createObjectURL(blob);
  } catch {
    return null;
  }
}

export const makeThumbFromPrint = (img: DisplayImage) => rgbaToURL(img);