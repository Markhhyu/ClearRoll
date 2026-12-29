import { beforeEach, expect, it, vi } from 'vitest';
import { DEFAULT_CLIPBOARD_GROUPS, GROUP_PATHS } from '@shared/clipboard';
import { previewLibrarySync } from './syncPreview';

const fake = vi.hoisted(() => ({
  load: vi.fn(), save: vi.fn(), owns: vi.fn(), draft: vi.fn(), materials: vi.fn(),
  paths: [] as string[], entries: [] as { path: string }[], pinned: false,
}));
vi.mock('./library', () => ({
  libraryStore: { getState: () => ({ selection: fake.paths, open: true }) },
  visibleEntries: () => fake.entries,
}));
vi.mock('./photoFlow', () => ({ flowStore: { getState: () => ({ source: fake.pinned }) } }));
vi.mock('../app/selection', () => ({ editorOwns: fake.owns, hasOpenDraft: fake.draft }));
vi.mock('./recipeMaterials', () => ({ checkMaterials: fake.materials }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ state: async () => ({ phase: 'ready', hello: { process_versions: [1, 2] } }) }) }));
vi.mock('../platform', () => ({
  baseName: (path: string) => path.split('/').at(-1),
  platform: () => ({ sidecarLoad: fake.load, sidecarSave: fake.save }),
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
  expect(fake.load.mock.calls).toEqual([['a'], ['c'], ['a']]);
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
  fake.load.mockResolvedValueOnce(source).mockResolvedValueOnce({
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
  fake.load.mockResolvedValueOnce(source).mockResolvedValueOnce(before).mockResolvedValueOnce(before);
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
