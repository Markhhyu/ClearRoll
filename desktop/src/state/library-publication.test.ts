import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, decodeCatalog, emptyCatalog, encodeCatalog } from '@shared/catalog';
import type { FinishedPhoto } from '@shared/creativeProject';
import type { PostDraft } from '@shared/publication';
import { bootLibrary, libraryStore, reloadPostDrafts, savePostDrafts, saveProjectOutputs, savePublication } from './library';

const fake = vi.hoisted(() => ({ status: vi.fn(), load: vi.fn(), save: vi.fn(), revision: vi.fn() }));
vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    pendingOutputStatus: (files: unknown[]) => fake.status(null, files), outputStatus: fake.status, supportsNativeQuery: () => false, load: fake.load, save: fake.save,
    agentRevision: fake.revision,
  }),
}));

const sourceA = '/synthetic/a.arw', sourceB = '/synthetic/b.arw';
const first: FinishedPhoto = { source: sourceA, contentSha256: 'a'.repeat(64), path: '/synthetic/export.jpg', exportedAt: 10,
  width: 1200, height: 800, grade: { id: 'v1', name: 'A', film: null, paper: null } };
const replacement: FinishedPhoto = { ...first, source: sourceB, exportedAt: 11 };
const draft: PostDraft = { title: 'Test', body: '', tags: '', activity: '', detail: '', mood: 'light',
  media: [{ path: first.path, exportedAt: first.exportedAt }] };

beforeEach(async () => {
  fake.status.mockReset().mockImplementation(async (_id: string, refs: unknown[]) => refs.map(() => 'matched'));
  fake.save.mockReset().mockResolvedValue(undefined);
  fake.revision.mockReset().mockResolvedValue(1);
  const { catalog } = addImportedFiles(emptyCatalog(), '/synthetic', [sourceA, sourceB].map(path => ({
    path, name: path.split('/').at(-1)!, size: 10, mtime_ms: 1,
  })));
  catalog.collections = [{ id: 'project', name: 'Project', paths: [sourceA, sourceB], createdAt: 1,
    project: { brief: '', shots: [{ id: 'one', title: 'Shot', paths: [sourceA, sourceB] }], outputs: [],
      drafts: { rednote: draft } } }];
  libraryStore.setState(libraryStore.getInitialState(), true);
  fake.load.mockReset().mockResolvedValue(catalog);
  await bootLibrary();
});

const stale = new Error('Agent changed the library. Reload before saving.');

async function editedDrafts(sameChannel = false) {
  await saveProjectOutputs([first]);
  await savePostDrafts('project', { rednote: draft, douyin: draft });
  const catalog = libraryStore.getState().catalog;
  const local = { ...catalog.collections[0]!.project!.drafts, rednote: { ...draft, title: 'Local' } };
  const next = structuredClone(catalog);
  next.agentRevision = 1;
  const channel = sameChannel ? 'rednote' : 'douyin';
  next.collections[0]!.project!.drafts![channel] = { ...draft, title: 'Latest', body: 'Other text' };
  fake.load.mockReset().mockResolvedValue(next);
  fake.save.mockClear();
  fake.status.mockClear();
  return { catalog, local, next };
}

it('rechecks independent channel edits and the media before saving both drafts', async () => {
  const { local, next } = await editedDrafts();
  fake.save.mockRejectedValueOnce(stale);
  const update = vi.fn();
  expect(await savePostDrafts('project', local, [first], update)).toBe(true);
  const merged = { rednote: local.rednote, douyin: next.collections[0]!.project!.drafts!.douyin };
  expect(update).toHaveBeenCalledWith(merged);
  expect(fake.status).toHaveBeenCalledTimes(2);
  expect(fake.save).toHaveBeenCalledTimes(2);
  expect(fake.save.mock.calls[1]![0].agentRevision).toBe(1);
  expect(libraryStore.getState().persistedCatalog!.collections[0]!.project!.drafts).toEqual(merged);
});

it('offers a comparison for overlapping edits without writing, and expires consent after another update', async () => {
  const { local, next, catalog } = await editedDrafts(true);
  fake.save.mockRejectedValueOnce(stale);
  const inspect = vi.fn();
  expect(await savePostDrafts('project', local, [first], vi.fn())).toBe(false);
  expect(fake.save).toHaveBeenCalledTimes(1);
  expect(await reloadPostDrafts('project', local, { inspect })).toBeNull();
  const reviewed = inspect.mock.calls[0]![0];
  expect(reviewed).toMatchObject({ channels: ['rednote'], saved: { rednote: { title: 'Latest' } } });
  fake.revision.mockResolvedValue(2);
  fake.load.mockResolvedValue({ ...next, agentRevision: 2 });
  expect(await reloadPostDrafts('project', local, { inspect, accepted: reviewed })).toBeNull();
  expect(libraryStore.getState().catalog).toBe(catalog);
  const accepted = inspect.mock.calls[1]![0];
  expect(accepted.revision).toBe(2);
  const merged = await reloadPostDrafts('project', local, { inspect, accepted });
  expect(merged!.rednote).toEqual(local.rednote);
  expect(fake.save).toHaveBeenCalledTimes(1);
  expect(await savePostDrafts('project', merged!, [first])).toBe(true);
  expect(fake.save.mock.calls[1]![0].agentRevision).toBe(2);
});

it('never repeats a draft write on an unknown outcome or a change to the actual output', async () => {
  const { local, next } = await editedDrafts();
  next.collections[0]!.project!.outputs = [replacement];
  const update = vi.fn();
  fake.save.mockRejectedValueOnce(stale);
  expect(await savePostDrafts('project', local, [first], update)).toBe(false);
  expect(fake.save).toHaveBeenCalledTimes(1);
  expect(update).not.toHaveBeenCalled();
  fake.load.mockClear();
  fake.save.mockRejectedValueOnce(new Error('write interrupted'));
  expect(await savePostDrafts('project', local, [first], update)).toBe(false);
  expect(fake.save).toHaveBeenCalledTimes(2);
  expect(fake.load).not.toHaveBeenCalled();
});

it('limits the retry to one even when a second editor writes during recovery', async () => {
  const { local, next } = await editedDrafts();
  fake.save.mockRejectedValue(stale);
  const update = vi.fn();
  expect(await savePostDrafts('project', local, [first], update)).toBe(false);
  expect(fake.save).toHaveBeenCalledTimes(2);
  expect(update).toHaveBeenCalledTimes(1);
  expect(update.mock.calls[0]![0].douyin.title).toBe('Latest');
  expect(libraryStore.getState().catalog).toBe(next);
});

it('retains local intent without reusing the old receipt, and preserves other channels and projects', async () => {
  await saveProjectOutputs([first]);
  await savePostDrafts('project', { rednote: draft, wechat: draft });
  const previous = libraryStore.getState().catalog;
  const local = { ...previous.collections[0]!.project!.drafts, rednote: { ...draft, title: 'Unsent' } };
  const next = structuredClone(previous);
  next.agentRevision = 1;
  const p = next.collections[0]!.project!;
  p.outputs = [replacement];
  p.outputHistory = [{ ...first, draftChannels: ['rednote', 'wechat'] }];
  p.drafts!.rednote!.media = [];
  p.drafts!.wechat!.media = [];
  p.drafts!.wechat!.title = 'External';
  next.collections.push({ ...next.collections[0]!, id: 'other', name: 'New project' });
  fake.load.mockResolvedValueOnce(next);
  fake.save.mockClear();
  const merged = await reloadPostDrafts('project', local);
  expect(fake.load).toHaveBeenLastCalledWith('existing');
  expect(merged).toEqual({ rednote: local.rednote, wechat: p.drafts!.wechat });
  expect(libraryStore.getState().catalog).toBe(next);
  expect(await savePostDrafts('project', merged!, [replacement])).toBe(false);
  expect(fake.save).not.toHaveBeenCalled();
  const approved = { path: replacement.path, exportedAt: replacement.exportedAt };
  expect(await savePostDrafts('project', { ...merged, rednote: { ...local.rednote, media: [approved] } }, [replacement])).toBe(true);
  expect(fake.save).toHaveBeenCalledTimes(1);
  const saved = libraryStore.getState().persistedCatalog!;
  expect(saved.agentRevision).toBe(1);
  expect(saved.collections[1]).toBe(next.collections[1]);
  expect(saved.collections[0]!.project).toMatchObject({ ...p,
    drafts: { rednote: { title: 'Unsent', media: [approved] }, wechat: p.drafts!.wechat } });
});

it('refuses conflicting copy, missing projects and a revision change while loading', async () => {
  await saveProjectOutputs([first]);
  await savePostDrafts('project', { rednote: draft });
  fake.save.mockClear();
  const old = libraryStore.getState().catalog;
  const local = { rednote: { ...draft, title: 'My notes' } };
  const remote = structuredClone(old);
  remote.collections[0]!.project!.drafts!.rednote!.title = 'Other notes';
  for (const snapshot of [{ ...remote, agentRevision: 1 }, { ...old, collections: [], agentRevision: 1 }, { ...old, agentRevision: 2 }]) {
    fake.load.mockResolvedValueOnce(snapshot);
    expect(await reloadPostDrafts('project', local)).toBeNull();
    expect(libraryStore.getState().catalog).toBe(old);
  }
  expect(fake.save).not.toHaveBeenCalled();
});

it('cannot persist publication or a draft selection for an overwritten export receipt', async () => {
  await saveProjectOutputs([first, replacement]);
  expect(libraryStore.getState().catalog.collections[0]!.project!.outputs).toEqual([replacement]);

  await savePostDrafts('project', { rednote: draft });
  expect(libraryStore.getState().catalog.collections[0]!.project!.drafts?.rednote?.media).toEqual([]);
  const calls = fake.save.mock.calls.length;
  expect(await savePublication('project', draft.media, 'rednote', true)).toBe(false);
  expect(fake.save).toHaveBeenCalledTimes(calls);

  expect(await savePublication('project', [replacement], 'rednote', true)).toBe(true);
  const persisted = libraryStore.getState().persistedCatalog!;
  const reopened = decodeCatalog(encodeCatalog(persisted)).collections[0]!.project!;
  expect(reopened.outputs).toEqual([{ ...replacement, publishedOn: ['rednote'] }]);
  expect(reopened.drafts?.rednote?.media).toEqual([]);
});

it('does not trust an earlier success when the file changes before marking or saving a draft', async () => {
  expect(await saveProjectOutputs([first])).toBe('saved');
  expect(await savePostDrafts('project', { rednote: draft })).toBe(true);
  expect(await savePublication('project', draft.media, 'rednote', true)).toBe(true);
  const before = libraryStore.getState().catalog;
  fake.status.mockResolvedValue(['changed']);
  expect(await savePublication('project', draft.media, 'wechat', true)).toBe(false);
  expect(await savePostDrafts('project', { wechat: draft })).toBe(false);
  expect(libraryStore.getState().catalog).toBe(before);
  fake.status.mockRejectedValue(new Error('missing'));
  expect(await savePublication('project', draft.media, 'rednote', false)).toBe(false);
  expect(await saveProjectOutputs([first])).toBe('unconfirmed');
  expect(libraryStore.getState().catalog).toBe(before);
});

it('a delayed receipt cannot displace the newer file or remove its draft and publication', async () => {
  const b = { ...replacement, contentSha256: 'b'.repeat(64) };
  expect(await saveProjectOutputs([b])).toBe('saved');
  expect(await savePostDrafts('project', { rednote: { ...draft, media: [b] } })).toBe(true);
  expect(await savePublication('project', [b], 'rednote', true)).toBe(true);
  const original = libraryStore.getState().catalog;
  fake.status.mockResolvedValue(['changed']);
  for (const late of [first, first, { ...first, contentSha256: undefined }])
    expect(await saveProjectOutputs([late])).toBe('unconfirmed');
  expect(libraryStore.getState().catalog).toBe(original);
  expect(libraryStore.getState().persistedCatalog).toBe(original);
  expect(fake.save).toHaveBeenCalledTimes(3);
});

it('registers only verified members of a partial batch and checks the saved registration again', async () => {
  const other = { ...replacement, path: '/synthetic/other.jpg' };
  fake.status.mockImplementationOnce(async (_id, files: FinishedPhoto[]) =>
    files.map(o => o.path === other.path ? 'changed' : 'matched'));
  expect(await saveProjectOutputs([first, other])).toBe('unconfirmed');
  expect(libraryStore.getState().persistedCatalog!.collections[0]!.project!.outputs).toEqual([first]);
  fake.status.mockResolvedValueOnce(['matched']).mockResolvedValueOnce(['changed']);
  expect(await saveProjectOutputs([other])).toBe('unconfirmed');
  expect(fake.save).toHaveBeenCalledTimes(2);
});

it.each([
  ['changed', 'rejected'],
  ['unknown', 'unverified'],
] as const)('keeps both good project entries when pre-registration returns %s for the middle file', async (state, expected) => {
  const other = { ...replacement, path: '/synthetic/b.jpg' };
  const last = { ...first, path: '/synthetic/c.jpg' };
  const checks = new Map();
  fake.status.mockImplementationOnce(async (_id, files: FinishedPhoto[]) =>
    files.map(o => o.path === other.path ? state : 'matched'));
  expect(await saveProjectOutputs([first, other, last], checks)).toBe('unconfirmed');
  expect([first, other, last].map(o => checks.get(o.path))).toEqual(['verified', expected, 'verified']);
  const saved = libraryStore.getState().persistedCatalog!.collections[0]!.project!.outputs;
  expect(saved).toEqual([last, first]);
  expect(fake.save).toHaveBeenCalledOnce();
  expect(fake.status).toHaveBeenCalledTimes(2);
});

it('distinguishes a change during registration from a rejected file and a lost save', async () => {
  const other = { ...replacement, path: '/synthetic/b.jpg' };
  const checks = new Map();
  fake.status.mockImplementationOnce(async () => ['matched', 'matched'])
    .mockImplementationOnce(async (_id, files: FinishedPhoto[]) => files.map(o => o.path === other.path ? 'changed' : 'matched'));
  expect(await saveProjectOutputs([first, other], checks)).toBe('unconfirmed');
  expect(checks.get(first.path)).toBe('verified');
  expect(checks.get(other.path)).toBe('changed');
  expect(libraryStore.getState().persistedCatalog!.collections[0]!.project!.outputs).toEqual([other, first]);
  const lost = new Map();
  fake.save.mockRejectedValueOnce(new Error('offline'));
  expect(await saveProjectOutputs([{ ...other, contentSha256: 'c'.repeat(64) }], lost)).toBe('unconfirmed');
  expect(lost.get(other.path)).toBe('uncertain');
});

it.each(['unknown', 'changed'] as const)('a later project match cannot erase an earlier %s readback', async status => {
  const catalog = libraryStore.getState().catalog;
  const project = catalog.collections[0]!;
  libraryStore.setState({ catalog: { ...catalog, collections: [project, { ...project, id: 'duplicate' }] } });
  const checks = new Map();
  fake.status.mockImplementation(async (id: string | null) => [id === project.id ? status : 'matched']);
  expect(await saveProjectOutputs([first], checks)).toBe('unconfirmed');
  expect(checks.get(first.path)).toBe(status === 'changed' ? 'changed' : 'uncertain');
  expect(fake.status.mock.calls.map(args => args[0])).toEqual([null, project.id, 'duplicate']);
  expect(fake.save).toHaveBeenCalledOnce();
});
