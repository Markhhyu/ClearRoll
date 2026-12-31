// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult, ViewportROI } from '@shared/protocol';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { t } from '../i18n';
import { platform } from '../platform';
import type { RenderViewOptions } from '../ports/host';
import { sessionStore } from '../state/session';
import { FilmTrials } from './FilmTrials';

const host = vi.hoisted(() => ({
  open: vi.fn(), close: vi.fn(), renderView: vi.fn(), cancel: vi.fn(), paint: vi.fn(),
}));
vi.mock('../ports/host', () => ({ hostPort: () => host }));
vi.mock('../image/colorSpace', () => ({ paintOutput: host.paint }));

const film = 'kodak_portra_400', other = 'kodak_vision3_50d', paper = 'kodak_2383', alternate = 'kodak_2393';
const source = { width: 6000, height: 4000 };
const geometry = { ...GEOMETRY_DEFAULT, crop: { x: .25, y: .125, width: .5, height: .5 }, quarterTurns: 1, flipH: true };
const opened = { session: 'sheet', ...source, full_resolution: true, process_version: 1 };
const catalog = new StockCatalog([
  ...[film, other].map(id => ({ id, name: id, stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: true })),
  ...[paper, alternate].map(id => ({ id, name: id, stage: 'printing', type: 'paper', use: 'cine', hasPreviewLUT: true })),
]);
function hello(): HelloResult {
  return { protocol: 1, build_info: '', host_version: 'test', backend: { api: 'mock', device_name: 'mock' },
    capabilities: { raw_navigation_v2: true }, resources_dir: '', methods: ['render_view', 'render_proof', 'cancel'],
    process_versions: [1, 2], view_options: ['viewport_roi'] } as HelloResult;
}
function image(opts: RenderViewOptions) {
  const { width, height } = opts.viewport_roi ?? { width: 533, height: 800 };
  return { width, height, colorSpace: opts.display === 'srgb' ? 'sRGB' : 'Display P3', format: 'rgba8', nativeSize: source,
    tier: opts.viewport_roi ? 'full' : 'live', film: opts.params?.film_stock, data: new Uint8Array(width * height * 4) };
}
const views = () => Array.from(document.querySelectorAll<HTMLCanvasElement>('.trial-compare canvas'));
const quality = () => document.querySelector('[data-testid=film-trials-quality]')!.textContent!;
const zoom = () => [...document.querySelectorAll<HTMLButtonElement>('.trial-view-tools button')]
  .find(b => b.textContent === t('filmTrials.inspectAt2'))!;
function delayed() {
  let resolve!: (value: ReturnType<typeof image>) => void;
  const promise = new Promise<ReturnType<typeof image>>(done => { resolve = done; });
  return { promise, resolve };
}
const full = () => host.renderView.mock.calls.filter(([, tier]) => tier === 'full');
const button = (id: string) => document.querySelector<HTMLButtonElement>('[data-testid="film-trials-' + id + '"]')!;
const press = (id: string) => act(async () => button(id).click());
const tool = (name: string) => [...document.querySelectorAll<HTMLButtonElement>('.trial-sheet button')]
  .find(b => b.textContent === name)!;
const pin = () => tool(t('filmTrials.pinBAsA'));
const paint = (canvas: HTMLCanvasElement, pixels: ReturnType<typeof image>) => {
  canvas.dataset.film = String(pixels.film);
  canvas.dataset.tier = pixels.tier;
  canvas.width = pixels.width;
  canvas.height = pixels.height;
  return true;
};
const click = (index: number, x: number, y: number) => act(async () => {
  views()[index]!.dispatchEvent(new MouseEvent('click', { clientX: x, clientY: y, bubbles: true }));
});
let container: HTMLDivElement, root: Root;
beforeEach(async () => {
  vi.resetAllMocks();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('devicePixelRatio', 1.5);
  vi.spyOn(platform(), 'sidecarSave').mockResolvedValue('unused');
  host.open.mockResolvedValue(opened);
  host.renderView.mockImplementation(async (_session, _tier, opts) => image(opts));
  host.close.mockResolvedValue(undefined);
  host.cancel.mockResolvedValue(true);
  host.paint.mockImplementation(paint);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const left = this.closest('figure')?.previousElementSibling ? 410 : 0;
    return this.tagName === 'CANVAS' ? new DOMRect(left + 100, 20, 200, 300) : new DOMRect(left, 20, 400, 300);
  });
  const sidecar = structuredClone(newSidecar());
  sidecar.geometry = geometry;
  Object.assign(sidecar.params, { filmStock: film, printStock: paper, printBrightnessStops: 0 });
  const ready = hello();
  sessionStore.setState({ selection: '/mock/photo.ARW', engineSession: 'editor', hello: ready, hostState: { phase: 'ready', hello: ready },
    nativeSize: source, gate: ALL_FEATURES, displaySpace: 'display-p3', catalog, sidecar, metadata: {} });
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root.render(<FilmTrials />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  sessionStore.setState(sessionStore.getInitialState(), true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each(['srgb', 'display-p3', 'legacy'] as const)('matches ordinary print gamut for %s samples and native tiles', async mode => {
  const ready = hello();
  if (mode !== 'legacy') ready.view_options = ['viewport_roi', 'output_gamut'];
  act(() => sessionStore.setState({ displaySpace: mode === 'display-p3' ? mode : 'srgb',
    hello: ready, hostState: { phase: 'ready', hello: ready } }));
  await press('trigger');
  await press('stock-' + other);
  await press('detail');
  expect(full()).toHaveLength(2);
  expect(host.renderView.mock.calls.some(([, tier]) => tier === 'live')).toBe(true);
  for (const [, , opts] of host.renderView.mock.calls) {
    if (mode === 'srgb') expect(opts.output_gamut).toBe(true);
    else expect(opts).not.toHaveProperty('output_gamut');
  }
});

it('maps the chosen negative even when the opening document is a direct scan', async () => {
  const ready = hello();
  ready.view_options = ['viewport_roi', 'output_gamut'];
  const { sidecar } = sessionStore.getState();
  act(() => sessionStore.setState({ displaySpace: 'srgb', hello: ready, hostState: { phase: 'ready', hello: ready },
    sidecar: { ...sidecar, params: { ...sidecar.params, scanFilm: true } } }));
  await press('trigger');
  await press('stock-' + other);
  await press('detail');
  const tiles = full();
  expect(tiles).toHaveLength(2);
  expect(tiles[1]![2]).toMatchObject({ output_gamut: true, params: { film_stock: other, scan_film: false } });
  expect(sessionStore.getState().sidecar.params.scanFilm).toBe(true);
});

it.each(['refused', 'throw'])('discards a previously visible B on a %s paint even if its grid tile succeeded', async fault => {
  const { sidecar, undo, redo } = sessionStore.getState();
  await press('trigger');
  expect(button('apply').disabled).toBe(false);
  expect(button('stock-' + other).querySelector('canvas')).not.toBeNull();
  const old = views()[1]!;
  host.paint.mockImplementation((canvas, pixels) => {
    if (!canvas.closest('.trial-compare figure:last-child')) return paint(canvas, pixels);
    if (fault === 'throw') throw Error('draw failed');
    return false;
  });
  await press('stock-' + other);
  expect(document.querySelector('.trial-compare figure:last-child .trial-error')?.textContent).toBeTruthy();
  expect(old.isConnected).toBe(false);
  expect(views()).toHaveLength(1);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
  await press('apply');
  expect(sessionStore.getState().sidecar).toBe(sidecar);
  expect(sessionStore.getState().undo).toBe(undo);
  expect(sessionStore.getState().redo).toBe(redo);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
  host.paint.mockImplementation(paint);
  await press('stock-' + film);
  await press('stock-' + other);
  expect(button('apply').disabled).toBe(false);
  expect(pin().disabled).toBe(false);
  expect(views().map(c => c.dataset.film)).toEqual([film, other]);
});

it('revokes a lost live surface and restores both previews after a lost native surface', async () => {
  await press('trigger');
  await press('stock-' + other);
  await press('detail');
  expect(quality()).toContain('100%');
  const old = views()[0]!;
  await act(async () => { old.dispatchEvent(new Event('contextlost')); });
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  expect(quality()).not.toContain('100%');
  expect(button('apply').disabled).toBe(false);
  await act(async () => { views()[1]!.dispatchEvent(new Event('contextlost')); });
  expect(views().map(c => c.dataset.film)).toEqual([film]);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
  await press('stock-' + film);
  expect(button('apply').disabled).toBe(false);
  expect(views().map(c => c.dataset.film)).toEqual([film, film]);
});

it('requires a separate A paint for identical recipes, including after pinning B', async () => {
  await press('trigger');
  await press('stock-' + other);
  host.paint.mockImplementation((canvas, pixels) =>
    !canvas.closest('.trial-compare figure:first-child') && paint(canvas, pixels));
  await act(async () => pin().click());
  expect(views().map(c => c.dataset.film)).toEqual([other]);
  expect(button('apply').disabled).toBe(true);
  await press('stock-' + film);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
});

it('keeps a failed A render from authorizing a successful B', async () => {
  host.renderView.mockRejectedValueOnce(Error('no A'));
  await press('trigger');
  await press('stock-' + other);
  expect(views().map(c => c.dataset.film)).toEqual([other]);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
});

it('ignores failed thumbnails, but waits for B and never substitutes the earlier pair', async () => {
  const late = delayed();
  host.renderView.mockImplementationOnce(async (_id, _tier, opts) => image(opts)).mockReturnValueOnce(late.promise);
  host.paint.mockImplementation((canvas, pixels) => !canvas.closest('.trial-grid') && paint(canvas, pixels));
  await press('trigger');
  expect(button('apply').disabled).toBe(false);
  await press('stock-' + other);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
  expect(views().map(c => c.dataset.film)).toEqual([film]);
  await press('stock-' + film);
  await act(async () => late.resolve(image(host.renderView.mock.calls[1]![2])));
  expect(views().map(c => c.dataset.film)).toEqual([film, film]);
  expect(button('apply').disabled).toBe(false);
  await press('stock-' + other);
  expect(views().map(c => c.dataset.film)).toEqual([film, other]);
  expect(button('apply').disabled).toBe(false);
  expect(document.querySelectorAll('.trial-grid .trial-error')).toHaveLength(2);
});

it('requires reopening on host replacement even if both numeric handles are reused', async () => {
  const { sidecar, undo } = sessionStore.getState();
  await press('trigger');
  await press('stock-' + other);
  const next = hello();
  await act(async () => sessionStore.setState({ hello: next, hostState: { phase: 'ready', hello: next } }));
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
  expect(document.querySelector('[role=alert]')?.textContent).toContain(t('filmTrials.thePhotographOrLockedMaterialChangedReopen'));
  await act(async () => tool(t('filmTrials.comparePapersLockFilm')).click());
  await press('apply');
  expect(host.open).toHaveBeenCalledOnce();
  expect(sessionStore.getState().sidecar).toBe(sidecar);
  expect(sessionStore.getState().undo).toBe(undo);
  await press('cancel');
  expect(host.cancel).not.toHaveBeenCalled();
  expect(host.close).not.toHaveBeenCalled();
  await press('trigger');
  expect(host.open).toHaveBeenCalledTimes(2);
  expect(button('apply').disabled).toBe(false);
});

it('retains the same host when runtime settings refresh just the editor hello', async () => {
  await press('trigger');
  await act(async () => sessionStore.setState({ hello: { ...sessionStore.getState().hello! } }));
  await press('stock-' + other);
  await press('detail');
  expect(quality()).toContain('100%');
  expect(button('apply').disabled).toBe(false);
  await press('cancel');
  expect(host.close).toHaveBeenCalledExactlyOnceWith('sheet');
});

it('renders the same cropped and turned native region of both recipes only after a click', async () => {
  const { sidecar, undo } = sessionStore.getState();
  await press('trigger');
  await press('stock-' + other);
  expect(views().map(c => c.dataset.film)).toEqual([film, other]);
  expect(full()).toHaveLength(0);
  await click(0, 50, 80); // empty left margin
  expect(full()).toHaveLength(0);
  await click(1, 660, 95); // 75%, 25% in B, after crop + rotation + flip
  expect(full()).toHaveLength(2);
  const region: ViewportROI = { x: 1200, y: 525, width: 600, height: 450 };
  expect(full().map(([, , opts]) => opts.params.film_stock)).toEqual([film, other]);
  for (const [id, , opts] of full()) {
    expect(id).toBe('sheet');
    expect(opts).toMatchObject({ viewport_roi: region, long_edge: 0, cache_display_frame: false, display: 'display-p3',
      geometry, source_geometry: GEOMETRY_DEFAULT, process_version: 1, format: 'rgba8', profile_roots: [] });
  }
  expect(host.open).toHaveBeenCalledOnce();
  expect(views().map(c => c.dataset.tier)).toEqual(['full', 'full']);
  expect(views().map(c => c.style.width)).toEqual(['400px', '400px']);
  expect(views().map(c => c.style.height)).toEqual(['300px', '300px']);
  expect(button('detail').textContent).toBe(t('helpFit'));
  await press('detail');
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  await press('cancel');
  expect(host.close).toHaveBeenCalledExactlyOnceWith('sheet');
  expect(sessionStore.getState().sidecar).toBe(sidecar);
  expect(sessionStore.getState().undo).toBe(undo);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it('keeps both live views until B arrives, discarding cancelled results before the next candidate', async () => {
  await press('trigger');
  await press('stock-' + other);
  const late = delayed();
  host.renderView.mockImplementationOnce(async (_id, _tier, opts) => image(opts)).mockReturnValueOnce(late.promise);
  await press('detail');
  expect(full()).toHaveLength(2);
  const b = full()[1]![2];
  expect(b.viewport_roi).toEqual({ x: 700, y: 1275, width: 600, height: 450 });
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  expect(quality()).toContain(t('dialogs.preview'));
  expect(quality()).not.toContain('100%');
  expect(button('detail').textContent).toBe(t('canvas.cancel'));
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
  await press('stock-' + film);
  expect(host.cancel).toHaveBeenCalledExactlyOnceWith('sheet', b.progress_id);
  await press('detail');
  expect(full()).toHaveLength(2); // never interleave recipe installation on this session
  await act(async () => late.resolve(image(b)));
  expect(full()).toHaveLength(3); // one request for identical A/B
  expect(views().map(c => c.dataset.film)).toEqual([film, film]);
  expect(quality()).toContain('100%');
  expect(host.paint.mock.calls.filter(([, i]) => i.tier === 'full' && i.film === other)).toEqual([]);
});

it('uses the two frozen film, paper and exposure combinations after switching modes', async () => {
  host.open.mockImplementation(async () => ({ ...opened, session: 'sheet-' + host.open.mock.calls.length }));
  const toolByName = async (name: string) => {
    const tool = [...document.querySelectorAll<HTMLButtonElement>('.trial-sheet button')].find(b => b.textContent === name)!;
    await act(async () => tool.click());
  };
  await press('trigger');
  await press('stock-' + other);
  await toolByName(t('filmTrials.comparePapersLockFilm'));
  await press('paper-' + alternate);
  await toolByName(t('filmTrials.testStripLockMaterials'));
  await press('exposure-0.5');
  await press('detail');
  expect(full().map(([id, , opts]) => [id, opts.params.film_stock, opts.params.print_stock, opts.params.print_exposure]))
    .toEqual([['sheet-3', film, paper, 1], ['sheet-3', other, alternate, 2 ** -.5]]);
  expect(quality()).toContain('100%');
  await toolByName(t('filmTrials.pinBAsA'));
  expect(quality()).toBe(t('dialogs.preview'));
  await press('detail');
  expect(full()).toHaveLength(3);
  expect(views().map(c => c.dataset.film)).toEqual([other, other]);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it('restores both previews when either render or paint fails and retries the same point', async () => {
  await press('trigger');
  await press('stock-' + other);
  host.renderView.mockImplementationOnce(async (_id, _tier, opts) => image(opts)).mockRejectedValueOnce(Error('refused'));
  await click(0, 150, 95);
  expect(full()).toHaveLength(2);
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  expect(button('detail').textContent).toBe(t('libraryView.retry'));
  host.paint.mockReturnValueOnce(true).mockReturnValueOnce(false);
  await press('detail');
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  expect(quality()).not.toContain('100%');
  expect(button('apply').disabled).toBe(false);
  await press('detail');
  expect(quality()).toContain('100%');
  expect(full()).toHaveLength(6);
  for (const [, , opts] of full()) expect(opts.viewport_roi).toEqual({ x: 200, y: 525, width: 600, height: 450 });
  expect(views().map(c => c.dataset.region)).toEqual(['200,525,600,450', '200,525,600,450']);
});

it.each(['fit', 'failed native paint'])('requires new preview paints after %s, even on the same pair', async exit => {
  await press('trigger');
  await press('stock-' + other);
  host.paint.mockImplementation((canvas, pixels) => {
    if (canvas.closest('.trial-compare figure:last-child') && (pixels.tier === 'live' || exit !== 'fit')) return false;
    return paint(canvas, pixels);
  });
  await press('detail');
  if (exit === 'fit') {
    expect(quality()).toContain('100%');
    expect(button('apply').disabled).toBe(false);
    await press('detail');
  }
  expect(quality()).not.toContain('100%');
  expect(views().map(c => c.dataset.tier)).toEqual(['live']);
  expect(button('apply').disabled).toBe(true);
  expect(pin().disabled).toBe(true);
});

it('does not fetch new details on hover, zoom or display scale changes', async () => {
  await press('trigger');
  await act(async () => zoom().click());
  expect(views().every(c => c.style.transform === 'scale(2)')).toBe(true);
  expect(quality()).toContain('2×');
  expect(quality()).not.toContain('100%');
  await act(async () => { views()[0]!.dispatchEvent(new MouseEvent('pointermove', { bubbles: true })); });
  expect(full()).toHaveLength(0);
  await press('detail');
  expect(quality()).toContain('100%');
  expect(views()[0]!.style.transform).toBe('');
  vi.stubGlobal('devicePixelRatio', 2);
  await act(async () => { window.dispatchEvent(new Event('resize')); });
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
  expect(quality()).toBe(t('dialogs.preview'));
  expect(full()).toHaveLength(1);
});

it('cancels the first view explicitly without starting B or auto-retrying after the response', async () => {
  await press('trigger');
  await press('stock-' + other);
  const late = delayed();
  host.renderView.mockReturnValueOnce(late.promise);
  await press('detail');
  const a = full()[0]![2];
  await press('detail');
  expect(host.cancel).toHaveBeenCalledExactlyOnceWith('sheet', a.progress_id);
  await act(async () => late.resolve(image(a)));
  expect(full()).toHaveLength(1);
  expect(quality()).toBe(t('dialogs.preview'));
  expect(views().map(c => c.dataset.tier)).toEqual(['live', 'live']);
});

it('does not close or cancel a reused id on a replacement host', async () => {
  await press('trigger');
  const late = delayed();
  host.renderView.mockReturnValueOnce(late.promise);
  await press('detail');
  const next = hello();
  await act(async () => sessionStore.setState({ hello: next, hostState: { phase: 'ready', hello: next }, engineSession: 'editor-2' }));
  await act(async () => late.resolve(image(full()[0]![2])));
  expect(quality()).toBe(t('dialogs.preview'));
  expect(button('detail')).toBeNull();
  await press('cancel');
  expect(host.cancel).not.toHaveBeenCalled();
  expect(host.close).not.toHaveBeenCalled();
});

it('leaves 2× preview inspection available when a native source is unconfirmed', async () => {
  host.open.mockResolvedValue({ ...opened, full_resolution: false });
  await press('trigger');
  expect(button('detail')).toBeNull();
  await click(0, 150, 95);
  await act(async () => zoom().click());
  expect(quality()).toContain('2×');
  expect(full()).toHaveLength(0);
});
