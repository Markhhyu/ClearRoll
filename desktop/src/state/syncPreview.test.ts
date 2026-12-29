import { beforeEach, expect, it, vi } from 'vitest';
import { DEFAULT_CLIPBOARD_GROUPS, GROUP_PATHS } from '@shared/clipboard';
import { previewSyncFields } from '@shared/recipeProjection';
import { decodeSidecar } from '@shared/sidecar';
import { deselectSyncTargets, previewLibrarySync } from './syncPreview';

const fake = vi.hoisted(() => ({
  load: vi.fn(), snapshot: vi.fn(), save: vi.fn(), choose: vi.fn(), owns: vi.fn(), draft: vi.fn(), materials: vi.fn(),
  paths: [] as string[], entries: [] as { path: string }[], pinned: false,
}));
vi.mock('./library', () => ({
  libraryStore: { getState: () => ({ selection: fake.paths, open: true }) },
  visibleEntries: () => fake.entries, selectVisiblePaths: fake.choose,
}));
vi.mock('./photoFlow', () => ({ flowStore: { getState: () => ({ source: fake.pinned }) } }));
vi.mock('../app/selection', () => ({ editorOwns: fake.owns, hasOpenDraft: fake.draft }));
vi.mock('./recipeMaterials', () => ({ checkMaterials: fake.materials }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ state: async () => ({ phase: 'ready', hello: { process_versions: [1, 2] } }) }) }));
vi.mock('../platform', () => ({
  baseName: (path: string) => path.split('/').at(-1),
  platform: () => ({ sidecarLoad: fake.load, sidecarSave: fake.save,
    sidecarSnapshot: fake.snapshot.getMockImplementation() ? fake.snapshot : undefined }),
}));

const source = { adjustments: { exposure: -1 } };
const before = { adjustments: { exposure: 1, local: [{ opaque: true }] }, geometry: { quarterTurns: 1 } };
function select(...paths: string[]) {
  fake.paths = paths;
  fake.entries = paths.map(path => ({ path }));
}
const preview = () => previewLibrarySync(new AbortController().signal);

beforeEach(() => {
  vi.resetAllMocks();
  fake.pinned = false;
  fake.choose.mockImplementation((paths: string[]) => { fake.paths = paths; });
  select('c', 'a');
  fake.load.mockImplementation(async path => path === 'a' ? source : before);
});

it('uses the last selection as source, preserves existing local work and reports only projected fields', async () => {
  const original = structuredClone(before);
  const result = await preview();
  expect(result?.source).toBe('a');
  expect(result?.rows).toEqual([{ path: 'c', status: 'saved', changes: [
    { path: 'adjustments.exposure', active: false, before: '1', after: '-1' },
  ] }]);
  expect(fake.load.mock.calls).toEqual([['a'], ['c'], ['c'], ['a']]);
  expect(fake.save).not.toHaveBeenCalled();
  expect(before).toEqual(original);
});

it('warns when syncing default settings would clear an existing adjustment', async () => {
  fake.load.mockImplementation(async path => path === 'a' ? { adjustments: { exposure: 0 } } : before);
  expect((await preview())?.rows[0]).toMatchObject({
    status: 'saved', changes: [{ path: 'adjustments.exposure', before: '1', after: '0' }],
  });
  expect(fake.save).not.toHaveBeenCalled();
});

it('isolates the active variant and excludes siblings, unrelated fields and revision data', async () => {
  fake.load.mockImplementation(async path => path === 'a' ? source : {
    ...source, _spkRevision: { key: 'private' }, activeVariantId: 'print',
    variants: [{ id: 'other', recipe: { adjustments: { contrast: 15 } } }, { id: 'print', name: 'Soft', recipe: before }],
  });
  const result = await preview();
  expect(result?.rows[0]).toMatchObject({ variant: 'Soft', changes: [
    { active: true, path: 'adjustments.exposure', before: '1', after: '-1' },
  ] });
  expect(JSON.stringify(result)).not.toContain('private');
});

it('keeps all 23 targets in order and separates missing, unchanged, busy and unreadable settings', async () => {
  const targets = Array.from({ length: 23 }, (_, i) => String(i + 2));
  select(...targets, 'a');
  fake.owns.mockImplementation(path => path === '3');
  fake.load.mockImplementation(async path => {
    if (path === '4') throw new Error('read failed');
    if (path === '5') return null;
    if (path === '6') return { schemaVersion: 9999 };
    return path === 'a' || path === '2' ? source : before;
  });
  const result = await preview();
  expect(result?.rows.map(row => row.path)).toEqual(targets);
  expect(result?.rows.slice(0, 5).map(row => row.status)).toEqual(['unchanged', 'blocked', 'unreadable', 'fresh', 'unsupported']);
  expect(fake.load).not.toHaveBeenCalledWith('3');
  expect(fake.save).not.toHaveBeenCalled();
});

it('refuses hidden, repeated, pinned or draft sources before loading anything', async () => {
  fake.entries = [{ path: 'a' }];
  expect(await preview()).toBeNull();
  select('a', 'a');
  expect(await preview()).toBeNull();
  select('c', 'a');
  fake.pinned = true;
  expect(await preview()).toBeNull();
  fake.pinned = false;
  fake.draft.mockReturnValue(true);
  expect(await preview()).toBeNull();
  expect(fake.load).not.toHaveBeenCalled();
});

it('drops a stale source, an editor takeover or missing material', async () => {
  fake.load.mockResolvedValueOnce(source).mockResolvedValueOnce(before).mockResolvedValueOnce(before).mockResolvedValueOnce(before);
  expect(await preview()).toBeNull();
  fake.owns.mockReturnValueOnce(false).mockReturnValueOnce(false).mockReturnValueOnce(true);
  expect(await preview()).toBeNull();
  fake.materials.mockResolvedValueOnce(false);
  expect(await preview()).toBeNull();
  expect(fake.save).not.toHaveBeenCalled();
});

it.each(['selection', 'filter', 'close'])('stops further reads on a change of %s', async change => {
  select('b', 'c', 'a');
  const controller = new AbortController();
  fake.load.mockImplementation(async path => {
    if (path === 'a') return source;
    if (change === 'selection') fake.paths = [...fake.paths];
    if (change === 'filter') fake.entries = [];
    if (change === 'close') controller.abort();
    return before;
  });
  expect(await previewLibrarySync(controller.signal)).toBeNull();
  expect(fake.load).not.toHaveBeenCalledWith('c');
  expect(fake.save).not.toHaveBeenCalled();
});

it('uses the saved photo as source, not a differently edited named version', async () => {
  const photo = { ...source, activeVariantId: 'print', variants: [{ id: 'print', name: 'Soft', recipe: before }] };
  fake.load.mockImplementation(async path => path === 'a' ? photo : before);
  const report = await preview();
  expect(report).not.toHaveProperty('variant');
  expect(report?.rows[0]?.changes).toEqual([{ path: 'adjustments.exposure', active: false, before: '1', after: '-1' }]);
});

it('detects replacement of a never-edited photo between the two preview reads', async () => {
  let generation = 0;
  fake.snapshot.mockImplementation(async path => path === 'a'
    ? { raw: source, token: { stamp: 'source' } }
    : { raw: null, token: { stamp: String(++generation) } });
  const result = await preview();
  expect(result?.rows).toEqual([{ path: 'c', status: 'stale', changes: [] }]);
  expect(fake.snapshot.mock.calls).toEqual(['a', 'c', 'c', 'a'].map(path => [path, 'preview']));
  expect(fake.load).not.toHaveBeenCalled();
  expect(fake.save).not.toHaveBeenCalled();
});

it('rejects a changed source stamp even with identical recipes and no target changes', async () => {
  let generation = 0;
  fake.snapshot.mockImplementation(async path => ({
    raw: source, token: { stamp: path === 'a' ? String(++generation) : 'same' },
  }));
  expect(await preview()).toBeNull();
  expect(fake.load).not.toHaveBeenCalled();
});

it('rechecks targets in order and discards stale rows including new records, ABA and failed reads', async () => {
  select('b', 'c', 'd', 'e', 'f', 'a');
  const same = structuredClone(source);
  let pass = 0;
  fake.load.mockImplementation(async path => {
    if (path === 'b') { pass++; return same; }
    if (path === 'c') { same.adjustments.exposure = 2; return pass === 1 ? null : source; }
    if (path === 'd') return { ...before, _spkRevision: { stamp: 'private-' + pass, base: 'same' } };
    if (path === 'e' && pass === 2) throw new Error('unavailable');
    return path === 'a' ? source : before;
  });
  const result = await preview();
  expect(result?.rows.map(row => row.status)).toEqual(['stale', 'stale', 'stale', 'unreadable', 'saved']);
  expect(result?.rows.slice(0, 4).every(row => !row.changes.length && !row.variant)).toBe(true);
  expect(JSON.stringify(result)).not.toContain('private-');
  expect(fake.load.mock.calls.flat()).toEqual(['a', 'b', 'c', 'd', 'e', 'f', 'b', 'c', 'd', 'e', 'f', 'a']);
  expect(fake.save).not.toHaveBeenCalled();
});

it('rejects an in-place source edit and never continues after abort during recheck', async () => {
  const anchor = structuredClone(source);
  fake.load.mockImplementation(async path => {
    if (path === 'a') return anchor;
    anchor.adjustments.exposure = 2;
    return before;
  });
  expect(await preview()).toBeNull();
  select('b', 'c', 'a');
  fake.load.mockClear();
  const controller = new AbortController();
  fake.load.mockImplementation(async () => {
    if (fake.load.mock.calls.length === 4) controller.abort();
    return source;
  });
  expect(await previewLibrarySync(controller.signal)).toBeNull();
  expect(fake.load.mock.calls.flat()).toEqual(['a', 'b', 'c', 'b']);
});

it('shows 22 curve and 23 HSL differences without hiding independent exposure and white balance work', async () => {
  const ids = Array.from({ length: 23 }, (_, i) => String(i + 2));
  select(...ids, '1');
  const curves = { red: { points: [[0, 0], [0.5, 0.8], [1, 1]] } };
  const hsl = { sat: [0, -15, 0, 0, 0, 0, 0, 0] };
  fake.load.mockImplementation(async id => id === '1' ? { adjustments: { curves, hsl } } : {
    decode: { temperature: id === '5' ? 6400 : 5500 },
    adjustments: { exposure: id === '3' || id === '5' ? 1 : 0, curves: id === '8' ? curves : {} },
  });
  const report = await preview();
  const photos = (field: string) => report?.rows.filter(r => r.changes.some(c => c.path === field)).map(r => r.path);
  expect(photos('adjustments.curves')).toEqual(ids.filter(id => id !== '8'));
  expect(photos('adjustments.hsl')).toEqual(ids);
  expect(photos('adjustments.exposure')).toEqual(['3', '5']);
  expect(photos('decode.temperature')).toEqual(['5']);
  const first = report!.rows[0]!.changes;
  expect(first.find(c => c.path === 'adjustments.hsl')?.details).toEqual([
    { kind: 'hsl', band: 'orange', axis: 'sat', before: '0', after: '-15' },
  ]);
  expect(first.find(c => c.path === 'adjustments.curves')?.details).toEqual([
    { kind: 'channel', channel: 'red', before: '(0, 0) (1, 1)', after: '(0, 0) (0.5, 0.8) (1, 1)' },
  ]);
  expect(fake.save).not.toHaveBeenCalled();
});

it('compares same-length curves, HSL resets and slider values without exposing generated samples', async () => {
  const photo = (y: number) => ({ blue: { points: [[0, 0], [0.4, y], [1, 1]] } });
  fake.load.mockImplementation(async id => id === 'a' ? {
    adjustments: { curves: { ...photo(0.7), parametric: { shadows: -10 } } },
  } : {
    adjustments: { curves: photo(0.3), hsl: { hue: [0, 0, 0, 0, 0, 0, 0, 18] } },
  });
  const changes = (await preview())!.rows[0]!.changes;
  expect(changes.find(c => c.path === 'adjustments.curves')?.details).toEqual([
    { kind: 'zone', zone: 'shadows', before: '0', after: '-10' },
    { kind: 'channel', channel: 'luma', before: '(0, 0) (1, 1)', after: undefined },
    { kind: 'channel', channel: 'blue', before: '(0, 0) (0.4, 0.3) (1, 1)', after: '(0, 0) (0.4, 0.7) (1, 1)' },
  ]);
  expect(changes.find(c => c.path === 'adjustments.hsl')?.details).toEqual([
    { kind: 'hsl', band: 'magenta', axis: 'hue', before: '18', after: '0' },
  ]);
  expect(JSON.stringify(changes).length).toBeLessThan(1000);
});

it('shows the exact wheel and vignette values reset in the active version only', async () => {
  const saved = { adjustments: {
    colorBalance: { master: { saturation: 7 }, shadows: { hue: 210, saturation: 25 },
      midtones: { luminance: -4.5 }, highlights: { hue: 55 }, balance: -12 },
    vignette: { amount: -30, midpoint: 65 },
  } };
  const target = { ...source, activeVariantId: 'print', variants: [
    { id: 'other', recipe: { adjustments: { vignette: { amount: 82 } } } },
    { id: 'print', name: 'Soft', recipe: { adjustments: { ...saved.adjustments, exposure: -1 } } },
  ] };
  fake.load.mockImplementation(async id => id === 'a' ? source : target);
  const row = (await preview())!.rows[0]!;
  expect(row.variant).toBe('Soft');
  expect(row.changes).toHaveLength(2);
  expect(row.changes.find(c => c.path === 'adjustments.colorBalance')).toMatchObject({ active: true, details: [
    { kind: 'wheel', zone: 'master', axis: 'saturation', before: '7', after: '0' },
    { kind: 'wheel', zone: 'shadows', axis: 'hue', before: '210', after: '0' },
    { kind: 'wheel', zone: 'shadows', axis: 'saturation', before: '25', after: '0' },
    { kind: 'wheel', zone: 'midtones', axis: 'luminance', before: '-4.5', after: '0' },
    { kind: 'wheel', zone: 'highlights', axis: 'hue', before: '55', after: '0' },
    { kind: 'balance', before: '-12', after: '0' },
  ] });
  expect(row.changes.find(c => c.path === 'adjustments.vignette')).toMatchObject({ active: true, details: [
    { kind: 'vignette', axis: 'amount', before: '-30', after: '0' },
    { kind: 'vignette', axis: 'midpoint', before: '65', after: '50' },
  ] });
  expect(fake.save).not.toHaveBeenCalled();
});

it('shows only selected grade fields and skips identical axes', () => {
  const settings = decodeSidecar({ adjustments: {
    colorBalance: { shadows: { hue: 210, saturation: 25 } }, vignette: { midpoint: 65 },
  } });
  const target = decodeSidecar({ adjustments: { colorBalance: { shadows: { hue: 210 } } } });
  const clip = { sourceName: 'A', settings };
  expect(previewSyncFields({ ...clip, groups: ['exposure'] }, target, [1, 2], false, false)).toEqual([]);
  const changes = previewSyncFields({ ...clip, groups: ['postGrade'] }, target, [1, 2], false, false);
  expect(changes.find(c => c.path === 'adjustments.colorBalance')?.details).toEqual([
    { kind: 'wheel', zone: 'shadows', axis: 'saturation', before: '0', after: '25' },
  ]);
  expect(changes.find(c => c.path === 'adjustments.vignette')?.details).toEqual([
    { kind: 'vignette', axis: 'midpoint', before: '50', after: '65' },
  ]);
});

it('only deselects marked targets by path and preserves the source and unmarked order', async () => {
  select('a/01.raw', 'later', 'b/01.raw', 'earlier', 'a');
  const report = (await preview())!;
  fake.load.mockClear();
  expect(deselectSyncTargets(report, new Set(['b/01.raw']))).toBe(true);
  expect(fake.paths).toEqual(['a/01.raw', 'later', 'earlier', 'a']);
  expect(deselectSyncTargets(report, new Set(['later']))).toBe(false);
  expect(fake.choose).toHaveBeenCalledTimes(1);
  expect(fake.load).not.toHaveBeenCalled();
  expect(fake.save).not.toHaveBeenCalled();
});

it('never removes the source, accepts no foreign targets and can leave only the source selected', async () => {
  const report = (await preview())!;
  for (const marks of [[], ['a'], ['x', 'c']]) expect(deselectSyncTargets(report, new Set(marks))).toBe(false);
  expect(fake.choose).not.toHaveBeenCalled();
  expect(deselectSyncTargets(report, new Set(['c']))).toBe(true);
  expect(fake.paths).toEqual(['a']);
  expect(fake.save).not.toHaveBeenCalled();
});

it.each(['close', 'same paths reselected', 'filter', 'pinned', 'draft', 'reorder'])(
  'refuses a stale exclusion after %s', async reason => {
    const controller = new AbortController();
    const report = (await previewLibrarySync(controller.signal))!;
    if (reason === 'close') controller.abort();
    if (reason === 'same paths reselected') fake.paths = fake.paths.slice();
    if (reason === 'filter') fake.entries = [];
    if (reason === 'pinned') fake.pinned = true;
    if (reason === 'draft') fake.draft.mockReturnValue(true);
    if (reason === 'reorder') fake.paths.reverse();
    expect(deselectSyncTargets(report, new Set(['c']))).toBe(false);
    expect(fake.choose).not.toHaveBeenCalled();
    expect(fake.save).not.toHaveBeenCalled();
  },
);

it('covers default sync field labels in both languages', async () => {
  const en = (await import('../../../assets/i18n/en.json')).default;
  const zh = (await import('../../../assets/i18n/zh-Hans.json')).default;
  const paths = [...DEFAULT_CLIPBOARD_GROUPS.flatMap(group => [...GROUP_PATHS[group]]),
    'packs.film', 'packs.print', 'packs.lut', 'curatedLookId'];
  for (const path of paths) {
    const field = path === 'adjustments.temperature' ? 'adjustmentsTemperature'
      : path === 'adjustments.tint' ? 'adjustmentsTint' : path.split('.').at(-1);
    const key = 'syncPreview.field.' + field;
    expect(en).toHaveProperty([key]);
    expect(zh).toHaveProperty([key]);
  }
});
