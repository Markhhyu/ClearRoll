import { afterEach, expect, it, vi } from 'vitest';
import { decodeCatalog } from '@shared/catalog';
import { FILMSTRIP_FILTER_DEFAULT } from '@shared/filmstripFilter';
import { decodeSidecar } from '@shared/sidecar';
import { openStyleReview, readPhotoFlow } from '../app/photoWorkflow';
import { libraryStore, selectOnly, selectRange, syncDevelopSettings } from './library';
import { pasteSettings, removeSelectedFrames, selectAllFrames, sessionStore, syncSettings, togglePick } from './session';
import { allowEditorBatch, endPhotoFlow, flowStore, pinPhoto, stripReview } from './photoFlow';
import { sidecarContent } from './sidecarPersistence';
import { inspectStyles } from './styleReview';

const a = '/test/one/A.jpg', b = '/test/two/A.jpg', c = '/test/three/C.jpg';
const catalog = decodeCatalog({ entries: [a, b, c].map(path => ({ path, rating: path === b ? 0 : 5 })) }, 1);
const frames = catalog.entries.map(({ path, name }) => ({ path, name, size: 1, mtime_ms: 1 }));
const recipe = decodeSidecar({});
const image = {
  width: 1, height: 1, data: new Uint8Array([1, 2, 3, 255]), colorSpace: 'sRGB',
  tier: 'full' as const, ms: 0, reprinted: true,
};
const source = { path: a, image, recipe, draft: false, baseline: sidecarContent({}) };
const live = { path: a, recipe, baseline: source.baseline };

function prepare() {
  sessionStore.setState({ frames, selection: c, picked: [c] });
  libraryStore.setState({ catalog, open: false, sort: { key: 'name', descending: false } });
  selectAllFrames();
}

afterEach(() => {
  endPhotoFlow(true);
  libraryStore.setState(libraryStore.getInitialState(), true);
  sessionStore.setState(sessionStore.getInitialState(), true);
});

it('keeps the shift origin while moving focus and handles reverse ranges', () => {
  prepare();
  selectOnly(c);
  selectRange(a);
  expect(libraryStore.getState()).toMatchObject({ anchor: a, selection: [a, b, c] });
  selectRange(b);
  expect(libraryStore.getState()).toMatchObject({ anchor: b, selection: [b, c] });
});

it('retains the cull group across single clicks and previews only filtered members in either module', async () => {
  prepare();
  sessionStore.setState({ selection: a, picked: [a] });
  pinPhoto(a, image, recipe, sessionStore.getState(), true, source.baseline, false);
  sessionStore.setState({ selection: b, picked: [b] });
  pinPhoto(b, image, recipe, sessionStore.getState(), false, source.baseline, false);
  sessionStore.setState({ selection: c, picked: [c] });
  flowStore.setState({ filter: { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 } });
  expect(readPhotoFlow()).toMatchObject({
    current: c, source: a, reference: b, follows: false, picked: [a, b, c], hidden: [b], targets: [c],
  });
  openStyleReview();
  flowStore.setState({ filter: FILMSTRIP_FILTER_DEFAULT, open: false });
  libraryStore.setState({ open: true, selection: [a, b, c], anchor: c });
  openStyleReview();
  expect(readPhotoFlow()).toMatchObject({ targets: [c], preview: [c] });
  flowStore.setState({ reference: null, open: false });
  expect(readPhotoFlow()).toMatchObject({ reference: a, follows: true });
  togglePick(c);
  expect(readPhotoFlow().targets).toEqual([]);
  expect(sessionStore.getState().picked).toEqual([c]);
  await syncDevelopSettings();
  expect(libraryStore.getState().busy).toBeFalsy();
  expect(libraryStore.getState().error).toBeTruthy();
});

it('limits navigation and select-all to the established group, until an explicit addition', () => {
  prepare();
  togglePick(b);
  sessionStore.setState({ selection: a, picked: [a] });
  pinPhoto(a, image, recipe, sessionStore.getState(), true, source.baseline, false);
  selectAllFrames();
  expect(readPhotoFlow()).toMatchObject({ visible: [a, c], picked: [a, c], targets: [c] });
  togglePick(b);
  expect(readPhotoFlow()).toMatchObject({ visible: [a, b, c], targets: [b, c] });
  expect(sessionStore.getState().picked).toEqual([a]);
});

it('bounds a 100-frame roll to 24 picks, 23 targets and 11 visible targets after filtering', () => {
  const roll = Array.from({ length: 100 }, (_, i) => ({
    path: '/test/' + i + '.jpg', name: i + '.jpg', mtime_ms: i, size: 1, rating: i % 2 ? 0 : 5,
  }));
  libraryStore.setState({ catalog: decodeCatalog({ entries: roll }, 1), open: false });
  const group = roll.slice(0, 24).map(f => f.path);
  sessionStore.setState({ frames: roll, selection: group[0]!, picked: group });
  pinPhoto(group[0]!, image, recipe, sessionStore.getState(), true, source.baseline, false);
  selectAllFrames();
  expect(readPhotoFlow().targets).toEqual(group.slice(1));
  flowStore.setState({ filter: { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 } });
  openStyleReview();
  expect(readPhotoFlow().targets).toHaveLength(11);
  expect(readPhotoFlow().hidden).toHaveLength(12);
  flowStore.setState({ filter: FILMSTRIP_FILTER_DEFAULT, open: false });
  expect(readPhotoFlow().targets).toHaveLength(11);
  expect(readPhotoFlow().picked).toEqual(group);
});

it('repinning an outsider never silently reintroduces the original source as a target', () => {
  prepare();
  togglePick(b);
  sessionStore.setState({ selection: a });
  pinPhoto(a, image, recipe, sessionStore.getState(), true, source.baseline, false);
  openStyleReview();
  flowStore.setState({ open: false });
  sessionStore.setState({ selection: b, picked: [b] });
  pinPhoto(b, image, recipe, sessionStore.getState(), true, source.baseline, false);
  expect(readPhotoFlow()).toMatchObject({ current: b, source: b, reference: b, targets: [c], preview: [c] });
});

it('blocks old portrait selections when hidden or replaced by a pinned review', () => {
  prepare();
  const picked = sessionStore.getState().picked;
  expect(allowEditorBatch(picked)).toBe(true);
  flowStore.setState({ filter: { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 } });
  expect(allowEditorBatch(picked)).toBe(false);
  expect(allowEditorBatch([a, c])).toBe(true);
  pinPhoto(c, image, recipe, sessionStore.getState(), true, source.baseline, false);
  expect(allowEditorBatch([a, c])).toBe(false);
});

it('refuses Delete on the older hidden selection or a pinned group', async () => {
  prepare();
  flowStore.setState({ filter: { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 } });
  sessionStore.setState({ selection: null, picked: [b] });
  await removeSelectedFrames();
  expect(sessionStore.getState().frames).toEqual(frames);
  flowStore.setState({ filter: FILMSTRIP_FILTER_DEFAULT });
  sessionStore.setState({ selection: a, picked: [b] });
  pinPhoto(a, image, recipe, sessionStore.getState(), true, source.baseline, false);
  await removeSelectedFrames();
  expect(sessionStore.getState().frames).toEqual(frames);
});

it('blocks hidden clipboard targets without swallowing further shortcuts and selects visible frames only', async () => {
  prepare();
  flowStore.setState({ filter: { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 } });
  await syncSettings();
  await pasteSettings();
  expect(sessionStore.getState().status).toBeTruthy();
  expect(flowStore.getState().open).toBe(false);
  selectAllFrames();
  expect(sessionStore.getState().picked).toEqual([a, c]);
});

it('compares never-edited photos while still rejecting a replacement source or target', async () => {
  const pinned = { ...source, recipe: decodeSidecar({ _spkRevision: 'one' }) };
  const current = { ...live, path: b, recipe: decodeSidecar({ _spkRevision: 'two' }) };
  const compare = (first: string, second: string) => inspectStyles(pinned, [b], [1, 2], current,
    async path => ({ raw: null, token: path === a ? first : second }), () => true);
  expect(await compare('one', 'two')).toEqual([{ path: b, result: 'same' }]);
  expect(await compare('changed', 'two')).toBeNull();
  expect(await compare('one', 'changed')).toEqual([{ path: b, result: 'unavailable' }]);
});

it('matches a comparison stamp to a full editor receipt without granting the comparison a write receipt', async () => {
  const pinned = { ...source, recipe: decodeSidecar({ _spkRevision: { key: a, base: 'missing', stamp: 'a1' } }) };
  const current = { ...live, path: b, recipe: decodeSidecar({ _spkRevision: { key: b, base: 'missing', stamp: 'b1' } }) };
  const compare = (first: string, second: string) => inspectStyles(pinned, [b], [1, 2], current,
    async path => ({ raw: null, token: { stamp: path === a ? first : second } }), () => true);
  expect(await compare('a1', 'b1')).toEqual([{ path: b, result: 'same' }]);
  expect(await compare('a2', 'b1')).toBeNull();
  expect(await compare('a1', 'b2')).toEqual([{ path: b, result: 'unavailable' }]);
});

it('cannot reuse a pinned draft after an identical-content save, with or without changing photographs', async () => {
  const compare = (stamp: string, current: string, confirmed?: string) => {
    const pinned = { ...source, draft: true, recipe: decodeSidecar({ _spkRevision: { stamp: 'before' } }),
      draftReceipt: confirmed ? { stamp: confirmed } : undefined };
    const opened = { ...live, path: current, recipe: decodeSidecar({ _spkRevision: { stamp: current === a ? stamp : 'target' } }) };
    return inspectStyles(pinned, [b], [1, 2], opened,
      async path => ({ raw: {}, token: { stamp: path === a ? stamp : 'target' } }), () => true);
  };
  for (const current of [a, b]) {
    expect(await compare('own-save', current, 'own-save')).toEqual([{ path: b, result: 'same' }]);
    expect(await compare('changed-back', current, 'own-save')).toBeNull();
    expect(await compare('before', current, 'own-save')).toBeNull();
    expect(await compare('unconfirmed', current)).toBeNull();
  }
});

it('performs only bounded reads and compares curves independently of exposure', async () => {
  const raw = { adjustments: { exposure: 2, curves: { rgb: { points: [[0, 0], [0.5, 0.8], [1, 1]] } } } };
  const load = vi.fn(async (path: string) => ({
    raw: path === b ? raw : path === c ? { adjustments: { exposure: 2 } } : {}, token: undefined,
  }));
  expect(await inspectStyles(source, [b, c], [1, 2], live, load, () => true)).toEqual([
    { path: b, result: 'curves' }, { path: c, result: 'same' },
  ]);
  expect(load.mock.calls.map(call => call[0])).toEqual([a, b, c, b, c, a]);
});

it.each([a, b])('drops the whole review on a late external edit to %s', async path => {
  let reads = 0;
  const load = async (p: string) => ({ raw: {}, token: p === path && ++reads === 2 ? 'changed' : undefined });
  expect(await inspectStyles(source, [b], [1, 2], live, load, () => true)).toBeNull();
});

it('stops immediately on a switched request', async () => {
  let active = true;
  const load = vi.fn(async () => { active = false; return { raw: {}, token: undefined }; });
  expect(await inspectStyles(source, [b], [1, 2], live, load, () => active)).toBeNull();
  expect(load).toHaveBeenCalledOnce();
});

it('checks the pinned baseline even if the source is still the live photo', async () => {
  for (const raw of [{ processVersion: 99 }, { _spkRevision: 'changed' }, { adjustments: { exposure: -1 } },
    { activeVariantId: 'other', variants: [{ id: 'other', recipe: {} }] }]) {
    const load = async (p: string) => ({ raw: p === a ? raw : {}, token: p === a ? raw._spkRevision : undefined });
    expect(await inspectStyles(source, [b], [1, 2], live, load, () => true)).toBeNull();
  }
  const changed = async (p: string) => ({ raw: p === b ? { adjustments: { exposure: -1 } } : {}, token: undefined });
  expect(await inspectStyles(source, [b], [1, 2], { ...live, path: b }, changed, () => true)).toBeNull();
});


it('keeps review counts and navigation aligned with canonical roll entries', () => {
  prepare();
  sessionStore.setState({ selection: a, picked: [a, b, c] });
  pinPhoto(a, image, recipe, sessionStore.getState(), true, source.baseline, false);
  flowStore.setState({ reviewDone: new Set([a.toUpperCase()]) });
  const review = stripReview(b.toUpperCase(), [a.toUpperCase(), b.toUpperCase(), c]);
  expect(review).toEqual({
    total: 3, current: b, done: [a], pending: [b, c], hiddenPending: [], next: c,
  });
  expect(sessionStore.getState().picked).toEqual([a, b, c]);
  expect(flowStore.getState().members).toEqual([a, b, c]);
});
