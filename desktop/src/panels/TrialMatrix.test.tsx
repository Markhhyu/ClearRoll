// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { HelloResult } from '@shared/protocol';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import { t } from '../i18n';
import { platform } from '../platform';
import { HostCallError } from '../ports/host';
import type * as HostModule from '../ports/host';
import { sessionStore } from '../state/session';
import type { MatrixRow } from './matrixSession';
import type * as MatrixModule from './matrixSession';
import { TrialMatrix } from './TrialMatrix';

const fake = vi.hoisted(() => ({ begin: vi.fn(), detail: vi.fn(), print: vi.fn(), release: vi.fn(), recheck: vi.fn() }));
vi.mock('../ports/host', async original => ({
  ...await original<typeof HostModule>(), hostPort: () => ({ beginTrial: fake.begin }),
}));
vi.mock('./matrixSession', async original => ({
  ...await original<typeof MatrixModule>(), matrixDetail: fake.detail, printMatrix: fake.print, matrixUnchanged: fake.recheck,
}));
vi.mock('../image/colorSpace', () => ({ paintOutput: () => true }));

const film = 'kodak_vision3_50d', paper = 'kodak_2383';
const catalog = new StockCatalog([film, paper, 'kodak_2393'].map((id, i) => ({
  id, name: id, stage: i === 0 ? 'filming' : 'printing',
  type: i === 0 ? 'negative' : 'paper', use: 'cine', hasPreviewLUT: true,
})));
const hello = { protocol: 1, methods: ['open', 'close', 'render_view', 'cancel'], process_versions: [1, 2] } as HelloResult;
const frames = ['A.png', 'B.png', 'C.png'].map(path => ({ name: path, path, mtime_ms: 1, size: 5 }));
const sample = () => ({ width: 1, height: 1, data: new Uint8Array(4), colorSpace: 'sRGB' });
const el = (id: string) => document.querySelector<HTMLButtonElement>('[data-testid="' + id + '"]');
const click = (id: string) => act(async () => { el(id)!.click(); });
const alert = () => document.querySelector('[role=alert]');
const snapshot = () => {
  const { sidecar, selection, picked, engineSession, undo, redo } = sessionStore.getState();
  return structuredClone({ sidecar, selection, picked, engineSession, undo, redo });
};
let root: Root, container: HTMLElement;
beforeEach(async () => {
  vi.resetAllMocks();
  vi.stubGlobal('React', React);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.spyOn(platform(), 'sidecarSave').mockResolvedValue('unused');
  const photo = structuredClone(newSidecar());
  Object.assign(photo.params, { filmStock: film, printStock: paper, scanFilm: false });
  sessionStore.setState({ selection: frames[0]!.path, frames, picked: frames.map(f => f.path),
    engineSession: 'foreground', hello, badge: 'full', tool: 'select', catalog, sidecar: photo });
  const source = { width: 2400, height: 1600 };
  const frame = { ...photo, path: frames[0]!.path, gate: sessionStore.getState().gate,
    native: source, filmGeometry: photo.geometry, filmSourceGeometry: photo.geometry };
  const rows: MatrixRow[] = frames.map(({ path }) => ({ path, samples: [sample(), sample()], light: null,
    pair: { a: frame, b: frame, source, geometry: photo.geometry },
    document: { path, photo, receipt: { raw: {}, token: undefined } } }));
  fake.begin.mockResolvedValue({ hello, host: {}, release: fake.release });
  fake.print.mockImplementation(async (_, __, publish) => { publish(rows); return rows; });
  fake.recheck.mockResolvedValue(true);
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root.render(<TrialMatrix />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  sessionStore.setState(sessionStore.getInitialState(), true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  ['busy', new HostCallError('trial_begin', 'busy', 'hidden diagnostics')],
  ['unavailable', new Error('hidden diagnostics')],
  ['unavailable', new HostCallError('hello', 'busy', 'hidden diagnostics')],
] as const)('distinguishes %s before a round without printing or exposing diagnostics', async (reason, error) => {
  const before = snapshot();
  fake.begin.mockRejectedValueOnce(error);
  await click('trial-matrix-trigger');
  expect(alert()?.getAttribute('data-reason')).toBe(reason);
  expect(alert()?.textContent).toBe(t(`matrix.${reason}`));
  expect(alert()?.textContent).not.toContain('hidden diagnostics');
  expect(el('matrix-review-1')).toBeNull();
  expect(fake.print).not.toHaveBeenCalled();
  expect(fake.begin).toHaveBeenCalledOnce();
  await click('matrix-close');
  expect(snapshot()).toEqual(before);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it('discards an interrupted comparison, ignores an old notification and allows a new sheet', async () => {
  const before = snapshot();
  await click('trial-matrix-trigger');
  expect(el('matrix-review-1')?.disabled).toBe(false);
  await click('matrix-review-1');
  expect(el('matrix-differences')).toBeTruthy();
  const failed = fake.begin.mock.calls[0]![1] as () => void;
  await act(async () => { failed(); });
  expect(alert()?.getAttribute('data-reason')).toBe('interrupted');
  expect(alert()?.textContent).toBe(t('matrix.interrupted'));
  expect(document.querySelectorAll('.matrix-row canvas')).toHaveLength(0);
  expect(el('matrix-review-1')).toBeNull();
  expect(el('matrix-differences')).toBeNull();
  expect(fake.release).toHaveBeenCalledOnce();
  expect(fake.begin).toHaveBeenCalledOnce();
  await click('matrix-close');
  await click('trial-matrix-trigger');
  await act(async () => { failed(); });
  expect(alert()).toBeNull();
  expect(el('matrix-review-1')?.disabled).toBe(false);
  await click('matrix-close');
  expect(snapshot()).toEqual(before);
  expect(fake.release).toHaveBeenCalledTimes(2);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it('does not claim the round was running if the handshake failed', async () => {
  fake.begin.mockImplementationOnce(async (_, failed) => { failed(); throw Error('handshake'); });
  await click('trial-matrix-trigger');
  expect(alert()?.getAttribute('data-reason')).toBe('unavailable');
  expect(fake.print).not.toHaveBeenCalled();
});

it('discards late rows when interrupted before the first photo', async () => {
  let finish!: () => void;
  const pending = new Promise<void>(resolve => { finish = resolve; });
  fake.print.mockImplementationOnce(async (_, __, publish) => {
    await pending;
    const rows: MatrixRow[] = frames.map(({ path }) => ({
      path, pair: null, light: null, samples: [sample(), sample()],
    }));
    publish(rows);
    return rows;
  });
  await click('trial-matrix-trigger');
  expect(fake.print).toHaveBeenCalledOnce();
  const failed = fake.begin.mock.calls[0]![1] as () => void;
  await act(async () => { failed(); });
  expect(alert()?.getAttribute('data-reason')).toBe('interrupted');
  await act(async () => { finish(); window.dispatchEvent(new Event('focus')); });
  expect(alert()?.getAttribute('data-reason')).toBe('interrupted');
  expect(document.querySelectorAll('.matrix-row canvas')).toHaveLength(0);
  expect(el('matrix-review-0')).toBeNull();
  expect(fake.release).toHaveBeenCalledOnce();
});

it('does not start the first row on a worker that already failed during the handshake', async () => {
  fake.begin.mockImplementationOnce(async (_, failed) => {
    failed();
    return { hello, host: {}, release: fake.release };
  });
  await click('trial-matrix-trigger');
  expect(alert()?.getAttribute('data-reason')).toBe('unavailable');
  expect(fake.print).not.toHaveBeenCalled();
  expect(fake.release).toHaveBeenCalledOnce();
});

it('removes native detail immediately and ignores its late reply', async () => {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 200, 100));
  let finish!: () => void;
  const pending = new Promise<void>(resolve => { finish = resolve; });
  fake.detail.mockImplementationOnce(async () => { await pending; return [sample(), sample()]; });
  await click('trial-matrix-trigger');
  await click('matrix-inspect-0');
  await click('film-trials-detail');
  expect(fake.detail).toHaveBeenCalledOnce();
  const failed = fake.begin.mock.calls[0]![1] as () => void;
  await act(async () => { failed(); });
  expect(alert()?.getAttribute('data-reason')).toBe('interrupted');
  expect(el('matrix-inspect')).toBeNull();
  expect(el('matrix-review-0')).toBeNull();
  await act(async () => { finish(); });
  expect(el('matrix-inspect')).toBeNull();
  expect(alert()?.getAttribute('data-reason')).toBe('interrupted');
  expect(fake.release).toHaveBeenCalledOnce();
});

it('does not change a new sheet if the closed one fails before returning a worker', async () => {
  let reject!: () => void;
  fake.begin.mockImplementationOnce(() => new Promise((_, fail) => { reject = () => fail(Error('closed')); }));
  await click('trial-matrix-trigger');
  const failed = fake.begin.mock.calls[0]![1] as () => void;
  await click('matrix-close');
  await click('trial-matrix-trigger');
  await act(async () => { failed(); reject(); });
  expect(alert()).toBeNull();
  expect(el('matrix-review-1')?.disabled).toBe(false);
  expect(fake.begin).toHaveBeenCalledTimes(2);
  expect(fake.print).toHaveBeenCalledOnce();
});

it('keeps a changed photo separate from a failed worker', async () => {
  fake.recheck.mockResolvedValueOnce(false);
  await click('trial-matrix-trigger');
  await click('matrix-review-0');
  expect(alert()?.getAttribute('data-reason')).toBe('changed');
  expect(alert()?.textContent).toBe(t('matrix.changed'));
  expect(el('matrix-differences')).toBeNull();
});

it.each([{ protocol: 7 }, { methods: ['render_view'] }, { backend: { available: false } }])(
  'reports an incompatible worker before drawing', async patch => {
    fake.begin.mockResolvedValueOnce({ hello: { ...hello, ...patch }, host: {}, release: fake.release });
    await click('trial-matrix-trigger');
    expect(alert()?.getAttribute('data-reason')).toBe('unavailable');
    expect(fake.release).toHaveBeenCalledOnce();
    expect(fake.print).not.toHaveBeenCalled();
  },
);

it('leaves one missing cell as an incomplete sheet instead of reporting worker failure', async () => {
  fake.print.mockImplementationOnce(async (_, __, publish) => {
    const rows: MatrixRow[] = frames.map(({ path }, i) => ({ path, pair: null, light: null,
      samples: [sample(), i === 2 ? { error: 'missing' } : sample()] }));
    publish(rows);
    return rows;
  });
  await click('trial-matrix-trigger');
  expect(document.querySelector('.matrix-invalid')).toBeNull();
  expect(el('matrix-status')?.textContent).toBe(t('matrix.incomplete'));
  expect(el('matrix-review-0')?.disabled).toBe(true);
  expect(el('matrix-review-1')?.disabled).toBe(true);
  expect(document.querySelectorAll('.matrix-row canvas')).toHaveLength(5);
});
