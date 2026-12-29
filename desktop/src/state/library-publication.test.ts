import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, decodeCatalog, emptyCatalog, encodeCatalog } from '@shared/catalog';
import type { FinishedPhoto } from '@shared/creativeProject';
import type { PostDraft } from '@shared/publication';
import { bootLibrary, libraryStore, savePostDrafts, saveProjectOutputs, savePublication } from './library';

const fake = vi.hoisted(() => ({ load: vi.fn(), save: vi.fn() }));
vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    supportsNativeQuery: () => false, load: fake.load, save: fake.save,
    agentRevision: async () => null,
  }),
}));

const sourceA = '/synthetic/a.arw', sourceB = '/synthetic/b.arw';
const first: FinishedPhoto = { source: sourceA, path: '/synthetic/export.jpg', exportedAt: 10,
  width: 1200, height: 800, grade: { id: 'v1', name: 'A', film: null, paper: null } };
const replacement: FinishedPhoto = { ...first, source: sourceB, exportedAt: 11 };
const draft: PostDraft = { title: 'Test', body: '', tags: '', activity: '', detail: '', mood: 'light',
  media: [{ path: first.path, exportedAt: first.exportedAt }] };

beforeEach(async () => {
  fake.save.mockReset().mockResolvedValue(undefined);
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
