// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { decodeCatalog } from '@shared/catalog';
import { FILMSTRIP_FILTER_DEFAULT } from '@shared/filmstripFilter';
import { newSidecar } from '@shared/sidecar';
import { openStyleReview, readPhotoFlow } from '../app/photoWorkflow';
import { setLanguage } from '../i18n';
import { platform } from '../platform';
import { libraryStore } from '../state/library';
import { changeMembers, endPhotoFlow, flowStore, pinPhoto } from '../state/photoFlow';
import * as session from '../state/session';
import { thumbs } from '../state/thumbs';
import { Filmstrip } from './Filmstrip';

const { sessionStore } = session;
const a = '/test/one/A.jpg', b = '/test/two/A.jpg', c = '/test/C.jpg', d = '/test/D.jpg';
const paths = [a, b, c, d];
const catalog = decodeCatalog({ entries: paths.map(path => ({ path, rating: path === b ? 0 : 5 })) }, 1);
const frames = catalog.entries.map(({ path, name }) => ({ path, name, size: 1, mtime_ms: 1 }));
const image = { width: 1, height: 1, data: new Uint8Array([25, 50, 75, 255]), colorSpace: 'sRGB',
  tier: 'full' as const, ms: 0, reprinted: true };
const recipe = newSidecar();
const five = { ...FILMSTRIP_FILTER_DEFAULT, ratingMin: 5 as const };
const pin = (path: string, source: boolean) => pinPhoto(path, image, recipe, sessionStore.getState(), source, '{}', false);
const review = () => readPhotoFlow().stripReview;
let root: Root, container: HTMLDivElement;
const ui = (id = '') => container.querySelector<HTMLElement>('[data-testid="group-review' + id + '"]');
const button = (action: string) => ui('-' + action) as HTMLButtonElement;
const press = (action: string) => act(async () => button(action).click());
const render = () => act(async () => root.render(<Filmstrip />));
const filter = (ratingMin: 0 | 5) => act(async () => {
  const select = container.querySelector<HTMLSelectElement>('[data-testid=filmstrip-rating-filter]')!;
  select.value = String(ratingMin);
  select.dispatchEvent(new Event('change', { bubbles: true }));
});

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  vi.spyOn(thumbs, 'get').mockReturnValue(null);
  vi.spyOn(platform(), 'sidecarSave').mockResolvedValue('unused');
  // Keep the real stores and controls. Only simulate the existing navigation
  // boundary so this test cannot load an image or start the desktop host.
  vi.spyOn(session, 'click').mockImplementation(path => {
    sessionStore.setState({ selection: path, picked: [path] });
  });
  sessionStore.setState({ frames, selection: a, picked: [a, b, d], sidecar: recipe, engineSession: 'one', badge: 'full' });
  libraryStore.setState({ catalog, open: false });
  pin(a, true);
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  endPhotoFlow(true);
  libraryStore.setState(libraryStore.getInitialState(), true);
  sessionStore.setState(sessionStore.getInitialState(), true);
  setLanguage('english');
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('marks only the current group photo and does not change sync scope, edits, export picks or catalog marks', async () => {
  openStyleReview();
  flowStore.setState({ open: false });
  const before = readPhotoFlow();
  const editor = sessionStore.getState(), library = libraryStore.getState();
  await render();
  expect(ui('-count')?.textContent).toContain('0/3');
  await press('mark');
  expect(review()).toEqual({ total: 3, current: a, done: [a], pending: [b, d], hiddenPending: [], next: b });
  expect(button('mark').textContent).toBe('Mark pending');
  expect(container.querySelector<HTMLElement>('.thumb[data-reviewed=true]')?.dataset.path).toBe(a);
  expect(readPhotoFlow()).toEqual({ ...before, stripReview: review() });
  expect(sessionStore.getState()).toBe(editor);
  expect(libraryStore.getState()).toBe(library);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
  expect(session.click).not.toHaveBeenCalled();
  await press('mark');
  expect(readPhotoFlow()).toEqual(before);
  expect(container.querySelector('.reviewed-badge')).toBeNull();
});

it('separates hidden pending photos and walks only visible unfinished members in filmstrip order', async () => {
  setLanguage('simplifiedChinese');
  await render();
  await filter(5);
  expect(ui('-hidden')?.textContent).toContain('隐藏待审 1');
  expect(button('mark').textContent).toBe('标为已审');
  await press('mark');
  await press('next');
  expect(session.click).toHaveBeenCalledExactlyOnceWith(d);
  expect(review()?.current).toBe(d);
  await press('mark');
  expect(button('next').disabled).toBe(true);
  expect(ui('-count')?.textContent).toContain('2/3');
  await filter(0);
  await press('next');
  expect(session.click).toHaveBeenLastCalledWith(b);
  await press('mark');
  expect(ui('-count')?.textContent).toContain('3/3');
  expect(ui('-hidden')).toBeNull();
  expect(button('next').disabled).toBe(true);
  expect(readPhotoFlow()).toMatchObject({ source: a, reference: a, picked: [a, b, d], targets: [b, d] });
});

it('preserves the checklist through a reference change and remount, and clears it when the group ends', async () => {
  await render();
  await press('mark');
  await act(async () => { root.render(null); });
  pin(c, false);
  await render();
  expect(button('mark').textContent).toBe('Mark pending');
  expect(readPhotoFlow()).toMatchObject({ source: a, reference: c, stripReview: { done: [a] } });
  await act(async () => endPhotoFlow());
  expect(ui()).toBeNull();
  expect(review()).toBeNull();
  await act(async () => pin(a, true));
  expect(review()?.done).toEqual([]);
});

it('keeps filtered and unselected frames out of the checklist without changing the reviewed sync limit', async () => {
  flowStore.setState({ filter: five });
  openStyleReview();
  flowStore.setState({ open: false, filter: FILMSTRIP_FILTER_DEFAULT });
  await render();
  await press('next');
  expect(review()?.current).toBe(b);
  await press('mark');
  await filter(5);
  expect(button('mark').disabled).toBe(true);
  expect(review()?.done).toEqual([b]);
  await filter(0);
  await act(async () => changeMembers([a, d]));
  expect(review()).toMatchObject({ current: null, total: 2, done: [] });
  expect(button('mark').disabled).toBe(true);
  await act(async () => changeMembers([a, b, d]));
  expect(review()?.done).toEqual([b]);
  expect(readPhotoFlow().preview).toEqual([d]);
});

it('rechecks a pending navigation, filter and export lock before either gesture', async () => {
  await render();
  const trace = session.getNavigationTrace();
  const navigation = vi.spyOn(session, 'getNavigationTrace').mockReturnValue({ ...trace, pending: 5 });
  await press('mark');
  await press('next');
  expect(session.click).not.toHaveBeenCalled();
  expect(review()?.done).toEqual([]);
  navigation.mockRestore();
  await act(async () => {
    flowStore.setState({ filter: five });
    button('next').click(); // a stale B button must not redirect to D
  });
  await act(async () => {
    sessionStore.setState({ batchExporting: true });
    button('mark').click();
    button('next').click();
  });
  expect(button('next').disabled).toBe(true);
  expect(button('mark').disabled).toBe(true);
  expect(session.click).not.toHaveBeenCalled();
  expect(review()?.done).toEqual([]);
});

it('does not mark an opening frame, a conflict or a photo under the sync dialog', async () => {
  await render();
  for (const patch of [{ badge: 'preview' as const }, { nativeSizePending: true }, { externalEditConflict: true }]) {
    await act(async () => sessionStore.setState({ badge: 'full', nativeSizePending: false, externalEditConflict: false, ...patch }));
    expect(button('mark').disabled).toBe(true);
  }
  await act(async () => {
    sessionStore.setState({ externalEditConflict: false });
    openStyleReview();
  });
  expect(button('mark').disabled).toBe(true);
  expect(button('next').disabled).toBe(true);
  expect(review()?.done).toEqual([]);
});

it('does not transfer a held gesture to a newly opened photo', async () => {
  await render();
  await act(async () => { button('mark').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true })); });
  await act(async () => sessionStore.setState({ selection: b, picked: [b] }));
  await press('mark');
  expect(review()).toMatchObject({ current: b, done: [] });
  await press('mark');
  expect(review()?.done).toEqual([b]);
});

it('keeps the active cell in view when the panel opens and leaves manual scroll alone on marking', async () => {
  endPhotoFlow(true);
  sessionStore.setState({ selection: d });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('filmstrip-cells') ? (ui() ? 400 : 580) : 0;
  });
  await render();
  const cells = container.querySelector<HTMLElement>('.filmstrip-cells')!;
  expect(cells.scrollLeft).toBe(0);
  await act(async () => pin(d, true));
  expect(cells.scrollLeft).toBeGreaterThan(0);
  cells.scrollLeft = 0;
  await press('mark');
  expect(review()?.done).toEqual([d]);
  expect(cells.scrollLeft).toBe(0);
});

it('finds an offscreen member without requesting thumbnails for the entire roll', async () => {
  endPhotoFlow(true);
  const roll = Array.from({ length: 100 }, (_, i) => ({ ...frames[0]!, path: '/roll/' + i, name: String(i) }));
  const first = roll[0]!.path, last = roll[99]!.path;
  sessionStore.setState({ frames: roll, selection: first, picked: [first, last] });
  pin(first, true);
  await render();
  expect(review()).toMatchObject({ total: 2, next: last });
  expect(container.querySelector('[data-path="/roll/99"]')).toBeNull();
  expect(vi.mocked(thumbs.get).mock.calls.length).toBeLessThan(40);
  await press('next');
  expect(session.click).toHaveBeenCalledExactlyOnceWith(last);
});
