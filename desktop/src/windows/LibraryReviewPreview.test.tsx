// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { CatalogEntry } from '@shared/catalog';
import type { HelloResult, ViewportROI } from '@shared/protocol';
import type { SessionState } from '../state/session';
import { sessionStore } from '../state/session';
import { LibraryReviewPreview } from './LibraryReviewPreview';

const fake = vi.hoisted(() => ({
  thumbnail: vi.fn(), open: vi.fn(), renderView: vi.fn(), cancel: vi.fn(), close: vi.fn(), paint: vi.fn(),
  thumbs: {} as Record<string, string>,
}));
vi.mock('../ports/host', () => ({ hostPort: () => fake }));
vi.mock('../image/colorSpace', () => ({ paintOutput: fake.paint }));
vi.mock('../state/library', () => ({ useLibrary: (read: (s: typeof fake) => unknown) => read(fake) }));
vi.mock('../state/session', async () => {
  const { createStore, useStore } = await import('zustand');
  const sessionStore = createStore<SessionState>(() => ({} as SessionState));
  return { sessionStore, useSession: <T,>(read: (s: SessionState) => T) => useStore(sessionStore, read) };
});

function host() {
  return { methods: ['open', 'render_view', 'close', 'cancel'], capabilities: { raw_navigation_v2: true },
    backend: { available: true }, view_options: ['no_film', 'viewport_roi'], process_versions: [1, 2] } as HelloResult;
}
const entry = (path = 'a.ARW', mtimeMs = 1) => ({ path, name: path, size: 100, mtimeMs } as CatalogEntry);
const source = { width: 6000, height: 4000 };
const opened = { ...source, full_resolution: true, session: 'inspection', process_version: 1 };
const preview = { width: 1600, height: 1067, colorSpace: 'srgb', format: 'rgba8' };
function pixels({ width, height }: Pick<ViewportROI, 'width' | 'height'>) {
  return { width, height, colorSpace: 'Display P3', format: 'rgba8', tier: 'full',
    nativeSize: source, data: new Uint8Array(width * height * 4) };
}
function pending<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

let div: HTMLDivElement, root: Root;
const picture = () => div.querySelector<HTMLElement>('[data-testid=library-review-preview]')!;
const toggle = () => div.querySelector<HTMLButtonElement>('[data-testid=library-review-zoom]');
const canvas = () => div.querySelector<HTMLCanvasElement>('canvas')!;
const click = (element: HTMLElement, x = 0, y = 0) => act(async () => {
  element.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX: x, clientY: y, detail: 1 }));
});
async function show(photo = entry()) {
  await act(async () => root.render(<LibraryReviewPreview entry={photo} />));
  await act(async () => { await vi.advanceTimersByTimeAsync(75); });
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.useFakeTimers();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('devicePixelRatio', 1.5);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(10, 20, 600, 600));
  const hello = host();
  sessionStore.setState({ hostState: { phase: 'ready', hello }, hello, engineSession: 'editor', batchExporting: false,
    displaySpace: 'display-p3', selection: 'editor.ARW', developing: false, redecoding: false });
  fake.thumbs = {};
  fake.thumbnail.mockResolvedValue(preview);
  fake.open.mockResolvedValue(opened);
  fake.renderView.mockImplementation(async (_sid, _tier, opts) => pixels(opts.viewport_roi));
  fake.cancel.mockResolvedValue(true);
  fake.close.mockResolvedValue(undefined);
  fake.paint.mockReturnValue(true);
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
});
afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('requests a native source region only on demand and labels the preview until it paints', async () => {
  const result = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(result.promise);
  await show();
  expect(fake.thumbnail).toHaveBeenCalledWith('a.ARW', 1600, true);
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.open).not.toHaveBeenCalled();
  await click(canvas(), 310, 40); // Top letterbox
  expect(fake.open).not.toHaveBeenCalled();
  await click(canvas(), 460, 320); // 75%, 50% of the oriented thumbnail
  expect(fake.open).toHaveBeenCalledWith('a.ARW', {}, { half_size: false }, 1, expect.any(String));
  expect(fake.renderView).toHaveBeenCalledWith('inspection', 'full', expect.objectContaining({
    viewport_roi: { x: 4050, y: 1550, width: 900, height: 900 }, long_edge: 0, format: 'rgba8',
    display: 'display-p3', no_film: true, cache_display_frame: false, process_version: 1,
    geometry: expect.objectContaining({ quarterTurns: 0, crop: { x: 0, y: 0, width: 1, height: 1 } }),
    progress_id: expect.any(String),
  }));
  expect(picture().textContent).toContain('Preview');
  expect(picture().textContent).not.toContain('100%');
  expect(picture().dataset.quality).toBe('preview');
  await act(async () => result.resolve(pixels({ width: 900, height: 900 })));
  expect(fake.close).toHaveBeenCalledExactlyOnceWith('inspection');
  expect(picture().dataset.quality).toBe('native');
  expect(picture().textContent).toContain('100%');
  expect(canvas().style.width).toBe('600px');
  expect(canvas().style.height).toBe('600px');
  expect(fake.paint).toHaveBeenLastCalledWith(canvas(), expect.objectContaining({ colorSpace: 'Display P3', width: 900 }));
  await click(toggle()!);
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.paint).toHaveBeenLastCalledWith(canvas(), preview);
  expect(fake.thumbnail).toHaveBeenCalledOnce();
  expect(sessionStore.getState()).toMatchObject({ selection: 'editor.ARW', engineSession: 'editor' });
});

it('keeps the cached thumbnail labelled, skips fast navigation, and retries a failed preview without opening the RAW', async () => {
  fake.thumbs['b.ARW'] = 'data:image/jpeg;base64,AA==';
  fake.thumbnail.mockRejectedValueOnce(new Error('embedded preview failed'));
  await act(async () => root.render(<LibraryReviewPreview entry={entry()} />));
  await act(async () => root.render(<LibraryReviewPreview entry={entry('b.ARW')} />));
  expect(picture().dataset.quality).toBe('cached');
  expect(picture().textContent).toContain('Loading preview');
  await act(async () => { await vi.advanceTimersByTimeAsync(75); });
  expect(fake.thumbnail).toHaveBeenCalledExactlyOnceWith('b.ARW', 1600, true);
  expect(picture().textContent).toContain('Preview unavailable');
  expect(toggle()).toBeNull();
  await click(div.querySelector('button')!);
  await act(async () => { await vi.advanceTimersByTimeAsync(75); });
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.open).not.toHaveBeenCalled();
});

it('does not offer a full decode on an older host, a pair or while exporting', async () => {
  const legacy = { ...host(), view_options: ['no_film'] };
  sessionStore.setState({ hostState: { phase: 'ready', hello: legacy }, hello: legacy });
  await show();
  expect(toggle()).toBeNull();
  await click(canvas(), 310, 320);
  const hello = host();
  await act(async () => sessionStore.setState({ hostState: { phase: 'ready', hello }, hello, batchExporting: true }));
  expect(toggle()?.disabled).toBe(true);
  await click(canvas(), 310, 320);
  await act(async () => sessionStore.setState({ batchExporting: false }));
  await show(entry('a.spektrapair'));
  expect(toggle()).toBeNull();
  await click(canvas(), 310, 320);
  expect(fake.open).not.toHaveBeenCalled();
  expect(picture().dataset.quality).toBe('preview');
});

it('cancels a pending open on navigation and closes a late session without rendering it', async () => {
  const task = pending<typeof opened>();
  fake.open.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  const id = fake.open.mock.calls[0]![4];
  await show(entry('b.NEF'));
  expect(fake.cancel).toHaveBeenCalledExactlyOnceWith('', id);
  await act(async () => task.resolve(opened));
  expect(fake.close).toHaveBeenCalledExactlyOnceWith('inspection');
  expect(fake.renderView).not.toHaveBeenCalled();
  expect(canvas().getAttribute('aria-label')).toBe('b.NEF');
  expect(picture().dataset.quality).toBe('preview');
});

it('discards late native pixels on a same-path file replacement', async () => {
  const task = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  const opts = fake.renderView.mock.calls[0]![2];
  await show(entry('a.ARW', 2));
  expect(fake.cancel).toHaveBeenCalledExactlyOnceWith('inspection', opts.progress_id);
  await act(async () => task.resolve(pixels(opts.viewport_roi)));
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.paint.mock.calls.every(([, image]) => image === preview)).toBe(true);
  expect(fake.close).toHaveBeenCalledExactlyOnceWith('inspection');
});

it('yields to a batch export, closing only the inspection session and never auto-restarting', async () => {
  const task = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  const opts = fake.renderView.mock.calls[0]![2];
  await act(async () => sessionStore.setState({ batchExporting: true }));
  expect(toggle()?.disabled).toBe(true);
  expect(fake.cancel).toHaveBeenCalledExactlyOnceWith('inspection', opts.progress_id);
  await act(async () => task.resolve(pixels(opts.viewport_roi)));
  await act(async () => sessionStore.setState({ batchExporting: false }));
  expect(fake.close).toHaveBeenCalledExactlyOnceWith('inspection');
  expect(fake.open).toHaveBeenCalledOnce();
  expect(fake.paint).toHaveBeenCalledOnce();
  expect(picture().dataset.quality).toBe('preview');
  expect(toggle()?.disabled).toBe(false);
});

it('does not cancel or close an unrelated replacement host session with the same id', async () => {
  const task = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  const hello = host();
  await act(async () => sessionStore.setState({ hostState: { phase: 'ready', hello }, hello }));
  await act(async () => task.resolve(pixels(fake.renderView.mock.calls[0]![2].viewport_roi)));
  expect(fake.cancel).not.toHaveBeenCalled();
  expect(fake.close).not.toHaveBeenCalled();
  expect(picture().dataset.quality).toBe('preview');
});

it('cancels the correct view, allows another attempt and drops detail on a display scale change', async () => {
  const task = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  const opts = fake.renderView.mock.calls[0]![2];
  expect(opts.viewport_roi).toEqual({ x: 2550, y: 1550, width: 900, height: 900 });
  expect(toggle()!.textContent).toBe('Cancel');
  await click(toggle()!);
  expect(fake.cancel).toHaveBeenCalledExactlyOnceWith('inspection', opts.progress_id);
  expect(picture().dataset.quality).toBe('preview');
  await act(async () => task.resolve(pixels(opts.viewport_roi)));
  expect(fake.paint).toHaveBeenCalledOnce();
  await click(toggle()!);
  expect(picture().dataset.quality).toBe('native');
  expect(canvas().dataset.region).toBe('2550,1550,900,900');
  vi.stubGlobal('devicePixelRatio', 2);
  await act(async () => { window.dispatchEvent(new Event('resize')); });
  expect(picture().dataset.quality).toBe('preview');
  expect(canvas().dataset.region).toBeUndefined();
  expect(fake.open).toHaveBeenCalledTimes(2);
  expect(fake.close).toHaveBeenCalledTimes(2);
});

it('drops the result if the panel changed before a resize notification', async () => {
  const task = pending<ReturnType<typeof pixels>>();
  fake.renderView.mockReturnValueOnce(task.promise);
  await show(); await click(toggle()!);
  vi.mocked(HTMLElement.prototype.getBoundingClientRect).mockReturnValue(new DOMRect(10, 20, 620, 600));
  await act(async () => task.resolve(pixels(fake.renderView.mock.calls[0]![2].viewport_roi)));
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.paint).toHaveBeenCalledOnce();
  expect(fake.close).toHaveBeenCalledOnce();
});

it('keeps the clicked point on retry after rendering or painting fails, without retrying a whole frame', async () => {
  fake.renderView.mockRejectedValueOnce(new Error('region rejected'));
  await show(); await click(canvas(), 460, 320);
  expect(picture().dataset.quality).toBe('preview');
  expect(picture().textContent).not.toContain('100%');
  expect(fake.renderView).toHaveBeenCalledOnce();
  expect(fake.close).toHaveBeenCalledOnce();
  fake.paint.mockReturnValueOnce(false);
  await click(toggle()!);
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.paint).toHaveBeenLastCalledWith(canvas(), preview);
  expect(toggle()?.textContent).toBe('Retry');
  await click(toggle()!);
  expect(picture().dataset.quality).toBe('native');
  expect(canvas().dataset.region).toBe('4050,1550,900,900');
  await click(canvas(), 310, 320);
  expect(picture().dataset.quality).toBe('preview');
  expect(fake.renderView).toHaveBeenCalledTimes(3);
});
