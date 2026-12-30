// sRGB and Display P3 share the display transfer curve. These helpers take
// normalized values and round only at the final 8-bit surface boundary.
export const decodeDisplay = (v: number) => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
export const displayByte = (v: number) => Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055));
