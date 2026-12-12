import type { PackLut } from '../ports/packs';

const encodings = ['linear', 'prophoto', 'srgb', 'display-p3'] as const;

function code(name: string) {
  const index = encodings.findIndex(space => space === name);
  if (index < 0) throw new Error('Unsupported LUT encoding: ' + name);
  return index;
}

/** An immutable binding for one resolved pack. No table copy during a strength drag. */
export class Lut3DNode {
  readonly suffix: Float32Array;
  private readonly input: number;
  private readonly output: number;
  private readonly size: number;

  constructor(table: PackLut) {
    this.input = code(table.input);
    this.output = code(table.output);
    this.size = table.size;
    if (![17, 33, 65].includes(this.size) || table.rgb.length !== 3 * this.size ** 3) {
      throw new Error('Invalid LUT size');
    }
    this.suffix = new Float32Array(6 + table.rgb.length);
    this.suffix.set(table.domainMin);
    this.suffix.set(table.domainMax, 3);
    for (let i = 0; i < 3; i++) {
      const width = Math.fround(this.suffix[3 + i]! - this.suffix[i]!);
      if (!(width > 0) || !Number.isFinite(width)) throw new Error('Invalid LUT domain');
    }
    this.suffix.set(table.rgb, 6);
  }

  bind(settings: Float32Array, strength: number) {
    if (!Number.isFinite(strength) || strength < 0 || strength > 100) {
      throw new Error('Invalid LUT strength');
    }
    // Slots 57..60 are shared with pipeline/look_lut.hpp. 0 bypasses all sampling.
    settings.set([strength / 100, this.size, this.input, this.output], 57);
  }
}
