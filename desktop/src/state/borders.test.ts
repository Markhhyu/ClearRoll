import { beforeEach, expect, it, vi } from 'vitest';
import { activeReplacementBorder, allPaperStyles, framePaperStyle, registerPackPaperStyles } from '@shared/instantFrame';
import { bootPackBorders } from './borders';

const fake = vi.hoisted(() => ({ borders: vi.fn() }));
vi.mock('../ports/packs', () => ({ packPort: () => fake }));

const retained = { id: 'org.example.border', version: '1.0.0' };
const current = { ...retained, version: '2.0.0' };
const payload = {
  id: 'custom-border', name: { en: 'Custom border', zh: '自定义边框' }, group: 'classic',
  base: [10, 70, 80], accent: [50, 60, 70], ink: [5, 5, 5],
  pattern: 'solid',
};
beforeEach(() => {
  vi.resetAllMocks();
  registerPackPaperStyles([]);
});

it('offers only the active version as a picker option but loads the exact retained pin', async () => {
  const activeStyle = { ...payload, base: [99, 70, 80] };
  fake.borders.mockResolvedValue([
    { active: false, pack: retained, style: payload },
    { active: true, pack: current, style: activeStyle },
  ]);
  await bootPackBorders();
  expect(allPaperStyles().filter((s) => s.id === payload.id).map((s) => s.pack)).toEqual([current]);
  expect(framePaperStyle(payload.id, retained)?.base).toEqual(payload.base);
  expect(framePaperStyle(payload.id, current)?.base).toEqual(activeStyle.base);
  expect(activeReplacementBorder(payload.id, retained)).toBeUndefined();
});

it('removes only missing pins from resolution and offers a replacement only when exact pack id matches', async () => {
  fake.borders.mockResolvedValueOnce([{ active: true, pack: current, style: payload }]).mockResolvedValueOnce([]);
  await bootPackBorders();
  expect(framePaperStyle(payload.id, retained)).toBeUndefined();
  expect(activeReplacementBorder(payload.id, retained)).toEqual(current);
  expect(activeReplacementBorder(payload.id, { ...retained, id: 'org.example.other' })).toBeUndefined();
  await bootPackBorders();
  expect(framePaperStyle(payload.id, current)).toBeUndefined();
  expect(activeReplacementBorder(payload.id, retained)).toBeUndefined();
});
