import { expect, it } from 'vitest';
import type { PackLut } from '../ports/packs';
import { Lut3DNode } from './lookLut';

const table: PackLut = {
  id: 'org.example.lut', version: '1.0.0', title: 'Example', input: 'display-p3', output: 'srgb',
  domainMin: [-1, 0, 0], domainMax: [1, 2, 3], size: 17, rgb: new Float32Array(3 * 17 ** 3),
};

it('uploads one look after the curves and changes only its settings during a drag', () => {
  table.rgb.set([-0.5, 0.25, 1.5]);
  const node = new Lut3DNode(table);
  const suffix = node.suffix;
  expect([...suffix.slice(0, 9)]).toEqual([-1, 0, 0, 1, 2, 3, -0.5, 0.25, 1.5]);
  const settings = new Float32Array(64).fill(0.75);
  for (const strength of [0, 37, 100, 0]) {
    node.bind(settings, strength);
    expect([...settings.slice(56, 62)]).toEqual([0.75, Math.fround(strength / 100), 17, 3, 2, 0.75]);
    expect(node.suffix).toBe(suffix);
  }
  for (const value of [-1, 100.1, NaN]) expect(() => node.bind(settings, value)).toThrow(/strength/);
});

it('rejects ambiguous log spaces, wrong sizes and domains collapsed in float32', () => {
  expect(() => new Lut3DNode({ ...table, input: 'cineon' })).toThrow(/encoding/);
  expect(() => new Lut3DNode({ ...table, output: 'log3' })).toThrow(/encoding/);
  expect(() => new Lut3DNode({ ...table, size: 33 })).toThrow(/size/);
  expect(() => new Lut3DNode({ ...table, domainMin: [0.9999999999, 0, 0] })).toThrow(/domain/);
});
