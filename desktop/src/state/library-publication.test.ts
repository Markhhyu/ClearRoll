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
