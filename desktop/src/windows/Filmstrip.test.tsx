// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { GEOMETRY_DEFAULT } from '@shared/geometry';

const fake = vi.hoisted(() => ({ thumbnail: vi.fn(), url: vi.fn(), removeFrames: vi.fn(), reveal: vi.fn(), state: {} as Record<string, unknown> }));
vi.mock('../host/client', () => ({ host: () => ({ thumbnail: fake.thumbnail }) }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ thumbnail: fake.thumbnail }) }));
vi.mock('../state/frames', () => ({ rgbaToURL: fake.url }));
vi.mock('../state/session', () => ({
  click: vi.fn(), moveFrame: vi.fn(), saveFrameOrder: vi.fn(), selectRelative: vi.fn(), removeFrames: fake.removeFrames,
  sessionStore: { getState: () => fake.state },
  useSession: <T,>(selector: (state: typeof fake.state) => T) => selector(fake.state),
}));
vi.mock('./frameDrag', () => ({ installFrameDrag: () => () => {} }));
vi.mock('../i18n', () => ({ t: (key: string) => key, tz: (english: string) => english }));
vi.mock('../platform', () => ({ platform: () => ({ reveal: fake.reveal }) }));
vi.mock('../state/library', () => ({ useLibrary: () => [] }));

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  vi.resetModules(); vi.clearAllMocks();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get() { return this.classList?.contains('filmstrip-cells') ? 800 : 0; },
  });
  fake.state = { frames: Array.from({ length: 100 }, (_, i) => ({ path: '/' + i + '.ARW', name: i + '.ARW' })),
    selection: null, picked: [], sidecar: { geometry: GEOMETRY_DEFAULT }, savedGeometry: {}, batchExporting: false };
  fake.thumbnail.mockResolvedValue({}); fake.url.mockResolvedValue(null);
  container = document.createElement('div'); document.body.append(container); root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  delete (HTMLElement.prototype as unknown as { clientWidth?: number }).clientWidth;
  vi.restoreAllMocks(); vi.unstubAllGlobals();
});

it('windows a long roll: only the visible cells mount and request thumbnails', { timeout: 15000 }, async () => {
  const { Filmstrip } = await import('./Filmstrip');
  await act(async () => root.render(<Filmstrip />));
  const mounted = [...container.querySelectorAll<HTMLElement>('.thumb[data-path]')].map((cell) => cell.dataset.path!);
  expect(mounted.length).toBeGreaterThan(0);
  expect(mounted.length).toBeLessThan(40);
  expect(mounted).not.toContain('/99.ARW');
  const requested = fake.thumbnail.mock.calls.map(([path]) => path);
  expect(new Set(requested)).toEqual(new Set(mounted));
});

it('moves the window and requests the new range when the strip scrolls', { timeout: 15000 }, async () => {
  const { Filmstrip } = await import('./Filmstrip');
  await act(async () => root.render(<Filmstrip />));
  const strip = container.querySelector<HTMLElement>('.filmstrip-cells')!;
  fake.thumbnail.mockClear();
  await act(async () => {
    strip.scrollLeft = 7000;
    strip.dispatchEvent(new Event('scroll'));
  });
  const mounted = [...container.querySelectorAll<HTMLElement>('.thumb[data-path]')].map((cell) => cell.dataset.path!);
  expect(mounted).not.toContain('/0.ARW');
  expect(mounted.length).toBeGreaterThan(0);
  const requested = fake.thumbnail.mock.calls.map(([path]) => path);
  expect(requested.length).toBeGreaterThan(0);
  expect(new Set(requested)).toEqual(new Set(mounted));
});

it('computes a bounded window from the offsets', async () => {
  const { filmstripWindow } = await import('./Filmstrip');
  const offsets = [0, 140, 280, 420, 560];
  expect(filmstripWindow(offsets, 0, 140, 1)).toEqual({ start: 0, end: 3 });
  expect(filmstripWindow(offsets, 280, 140, 0)).toEqual({ start: 2, end: 4 });
  expect(filmstripWindow(offsets, 10_000, 140, 2)).toEqual({ start: 1, end: 4 });
});

it('keeps independent export cells subscribed to completed thumbnails', async () => {
  const { Thumb } = await import('./Filmstrip');
  const { thumbs } = await import('../state/thumbs');
  await act(async () => root.render(<Thumb path="/export.ARW" geometry={GEOMETRY_DEFAULT} />));
  expect(fake.thumbnail).toHaveBeenCalledWith('/export.ARW', 320);
  expect(container.querySelector('canvas')).toBeNull();
  await act(async () => thumbs.setPrint('/export.ARW', 'blob:printed'));
  expect(container.querySelector('canvas')).not.toBeNull();
});
