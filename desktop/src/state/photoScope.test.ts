// Stage-one counterexamples. Feed the existing selection actions into the
// preview without opening a photo, issuing a sync or persisting marks.
import { afterEach, expect, it } from 'vitest';
import { decodeCatalog, updateEntries } from '@shared/catalog';
import { FILMSTRIP_FILTER_DEFAULT, frameMatchesMark } from '@shared/filmstripFilter';
import { previewPhotoScope } from '@shared/photoScope';
import { libraryStore, selectOnly, selectRange, setFilters, visibleEntries } from './library';
import { selectAllFrames, sessionStore } from './session';

const group = ['/roll/A.ARW', '/roll/B.ARW', '/roll/C.ARW'] as const;
const [a, b, c] = group;
const catalog = decodeCatalog({ entries: group.map(path => ({ path, rating: path === b ? 0 : 5 })) }, 1);

afterEach(() => {
  libraryStore.setState(libraryStore.getInitialState(), true);
  sessionStore.setState(sessionStore.getInitialState(), true);
});

it.each([[a, c], [c, a]])('keeps focus on the clicked end of %s → Shift %s', (anchor, current) => {
  libraryStore.setState({ catalog, sort: { key: 'name', descending: false } });
  selectOnly(anchor);
  selectRange(current);
  const { selection } = libraryStore.getState();
  expect(selection).toEqual(group);
  const scope = previewPhotoScope({
    group, visible: visibleEntries().map(entry => entry.path), picked: selection, current, source: a,
  });
  expect(scope.current).toBe(current);
  const marked = updateEntries(catalog, scope.singleMarks, { flag: 'reject' });
  expect(marked.entries.filter(entry => entry.flag === 'reject').map(entry => entry.path)).toEqual([current]);
  expect(scope.gridMarks).toEqual(group);
  expect(scope.source).toBe(a);
});

it('excludes a hidden pick in both the gallery range and editor select-all previews', () => {
  libraryStore.setState({ catalog, sort: { key: 'name', descending: false } });
  selectOnly(a);
  selectRange(c);
  setFilters({ ratingMin: 5 });
  const frames = catalog.entries.map(({ path, name }) => ({ path, name, size: 1, mtime_ms: 1 }));
  sessionStore.setState({ frames, selection: c, picked: [c] });
  selectAllFrames();
  const filter = { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 as const };
  const strip = catalog.entries.filter(entry => frameMatchesMark(entry, filter));
  const gallery = previewPhotoScope({
    group, visible: visibleEntries().map(entry => entry.path), picked: libraryStore.getState().selection,
    current: c, source: a,
  });
  const editor = previewPhotoScope({
    group, visible: strip.map(frame => frame.path), picked: sessionStore.getState().picked,
    current: sessionStore.getState().selection, source: a,
  });
  expect(gallery.visible).toEqual([a, c]);
  expect(gallery.hiddenPicks).toEqual([b]);
  expect(gallery.syncTargets).toEqual([c]);
  expect(editor).toEqual(gallery);
});
