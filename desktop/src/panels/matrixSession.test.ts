// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
import { newSidecar, type Sidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type { RenderViewOptions } from '../ports/host';
import { encodeSidecar } from '../state/editorDocument';
import { flowStore, pinPhoto } from '../state/photoFlow';
import { sessionStore } from '../state/session';
import { sidecarContent } from '../state/sidecarPersistence';
import { matrixDetail, matrixRound, matrixUnchanged, printMatrix, startMatrix, type MatrixRow } from './matrixSession';

const mock = vi.hoisted(() => ({
  open: vi.fn(), close: vi.fn(), renderView: vi.fn(), cancel: vi.fn(), retouchSync: vi.fn(), setProfileRoots: vi.fn(),
  preview: vi.fn(), profileRoots: vi.fn(), trimIdleMemory: vi.fn(),
}));
vi.mock('../ports/host', () => ({ hostPort: () => mock }));
vi.mock('../ports/packs', () => ({ packPort: () => mock }));
vi.mock(import('../state/editSnapshot'), async original => ({
  ...await original(), readPreviewSnapshot: mock.preview,
}));

const paths = ['A.png', 'B.png', 'C.png'] as const;
const film = 'kodak_vision3_50d', extra = 'external', pin = { id: 'custom', version: '2' };
const catalog = new StockCatalog([
  ...[film, extra].map(id => ({ id, name: id, stage: 'filming', type: 'negative', use: 'cine',
    hasPreviewLUT: true, pack: id === extra ? pin : undefined })),
  ...['kodak_2383', 'kodak_2393'].map(id => ({ id, name: id, stage: 'printing', type: 'paper', use: 'cine', hasPreviewLUT: true })),
]);
const native = { width: 6000, height: 4000 };
const area = { x: 135, y: 424, width: 12, height: 8 };
const photo = (id = film) => {
  const sc = structuredClone(newSidecar());
  sc.processVersion = 1;
  Object.assign(sc.params, { filmStock: id, printStock: 'kodak_2383', printBrightnessStops: 0 });
  if (id === extra) sc.packs = { film: pin };
  sc.raw._spkRevision = { stamp: 'saved' };
  return sc;
};
const docs = new Map<string, Sidecar>();
const snapshot = (path: string, stamp = 'saved') => ({ raw: encodeSidecar(docs.get(path)!), token: { stamp } });
const freeze = (draft = false, receipt?: { stamp?: string }) => {
  const recipe = docs.get(paths[0])!;
  pinPhoto(paths[0], { width: 1, height: 1, data: new Uint8Array(4), colorSpace: 'sRGB',
    tier: 'full', ms: 0, reprinted: true }, recipe, sessionStore.getState(), true, sidecarContent(encodeSidecar(recipe)), draft, receipt);
};
const image = (width = 60, height = 40) => ({ width, height, colorSpace: 'sRGB', format: 'rgba8',
  nativeSize: native, tier: 'live', data: new Uint8Array(width * height * 4).fill(120) });
const opened = (session: string) => ({ session, ...native, process_version: 1, full_resolution: true, metadata: {} });
const signal = () => new AbortController().signal;
const print = () => printMatrix(matrixRound(paths), signal(), vi.fn());
const ok = (row: MatrixRow) => row.samples.every(cell => !('error' in cell));
beforeEach(() => {
  vi.resetAllMocks();
  const hello = { capabilities: { raw_navigation_v2: true }, methods: ['render_view', 'cancel', 'retouch_sync'],
    process_versions: [1, 2], view_options: ['viewport_roi'] } as HelloResult;
  for (const path of paths) docs.set(path, photo());
  sessionStore.setState({ selection: paths[0], engineSession: 'editor', hello, hostState: { phase: 'ready', hello },
    tool: 'select', nativeSize: native, gate: ALL_FEATURES, displaySpace: 'srgb', catalog, sidecar: docs.get(paths[0]), metadata: {} });
  mock.preview.mockImplementation(async path => snapshot(path));
  mock.profileRoots.mockImplementation(async refs => refs.map((ref: typeof pin) => ref.id + '-' + ref.version));
  mock.open.mockImplementation(async () => opened('trial-' + mock.open.mock.calls.length));
  mock.renderView.mockImplementation(async (_session, tier, opts: RenderViewOptions) => {
    const roi = opts.viewport_roi;
    return roi ? { ...image(roi.width, roi.height), tier } : image();
  });
  mock.close.mockResolvedValue(undefined);
  mock.cancel.mockResolvedValue(true);
});
afterEach(() => {
  Reflect.deleteProperty(mock, 'beginTrial');
  sessionStore.setState(sessionStore.getInitialState(), true);
  flowStore.setState(flowStore.getInitialState(), true);
  vi.restoreAllMocks();
});

function privateWorker() {
  const host = {
    open: vi.fn(async () => opened('editor')), close: vi.fn(), cancel: vi.fn(), retouchSync: vi.fn(),
    renderView: vi.fn(mock.renderView.getMockImplementation()!),
  };
  const hello = { ...sessionStore.getState().hello!, methods: ['open', 'close', 'render_view', 'retouch_sync', 'cancel'] };
  const worker = { host, hello, release: vi.fn() };
  Object.assign(mock, { beginTrial: vi.fn(async () => worker) });
  return worker;
}

it.each([true, false])('uses the rendering worker’s gamut capability (%s) for all six cells and both tiles', async capable => {
  const { host, hello } = privateWorker();
  const options = (enabled: boolean): HelloResult['view_options'] => enabled ? ['viewport_roi', 'output_gamut'] : ['viewport_roi'];
  hello.view_options = options(capable);
  sessionStore.getState().hello!.view_options = options(!capable);
  const round = await startMatrix(matrixRound(paths), signal(), vi.fn());
  const rows = await printMatrix(round, signal(), vi.fn());
  expect(rows?.map(ok)).toEqual([true, true, true]);
  expect(await matrixDetail(round, rows![1]!, area, signal())).toHaveLength(2);
  expect(host.renderView).toHaveBeenCalledTimes(8);
  for (const [, , opts] of host.renderView.mock.calls) {
    if (capable) expect(opts.output_gamut).toBe(true);
    else expect(opts).not.toHaveProperty('output_gamut');
  }
});

it.each(['ready', 'legacy', 'cancel', 'stale', 'error'])('guards the native pair before opening its RAW (%s)', async mode => {
  const { host, hello } = privateWorker();
  // Negotiate on the editor, even when the worker advertises the opposite.
  (mode === 'legacy' ? hello : sessionStore.getState().hello!).methods!.push('trim_idle_memory');
  const round = await startMatrix(matrixRound(paths), signal(), vi.fn());
  const rows = await printMatrix(round, signal(), vi.fn());
  expect(mock.trimIdleMemory).not.toHaveBeenCalled();
  expect(host.open).toHaveBeenCalledTimes(3);
  const controller = new AbortController();
  mock.trimIdleMemory.mockImplementationOnce(async () => {
    expect(host.open).toHaveBeenCalledTimes(3);
    if (mode === 'cancel') controller.abort();
    if (mode === 'stale') sessionStore.setState({ engineSession: 'new-editor' });
    if (mode === 'error') throw Error('trim failed');
    return 0;
  });
  const result = matrixDetail(round, rows![0]!, area, controller.signal);
  const success = mode === 'ready' || mode === 'legacy';
  if (success) await expect(result).resolves.toHaveLength(2);
  else if (mode === 'error') await expect(result).rejects.toThrow('trim failed');
  else await expect(result).resolves.toBeNull();
  expect(mock.trimIdleMemory).toHaveBeenCalledTimes(mode === 'legacy' ? 0 : 1);
  expect(host.open).toHaveBeenCalledTimes(success ? 4 : 3);
  expect(host.renderView).toHaveBeenCalledTimes(success ? 8 : 6);
  expect(mock.open).not.toHaveBeenCalled();
});

it.each(['abort', 'timeout'])('retires the row while the editor trim is pending on %s', async mode => {
  const { host } = privateWorker();
  sessionStore.getState().hello!.methods!.push('trim_idle_memory');
  const round = await startMatrix(matrixRound(paths), signal(), vi.fn());
  const rows = await printMatrix(round, signal(), vi.fn());
  const controller = new AbortController();
  let finish!: () => void;
  mock.trimIdleMemory.mockReturnValueOnce(new Promise<void>((resolve, reject) => {
    finish = () => mode === 'abort' ? resolve() : reject(Error('late failure'));
  }));
  vi.useFakeTimers();
  try {
    const result = matrixDetail(round, rows![0]!, area, controller.signal);
    expect(mock.trimIdleMemory).toHaveBeenCalledTimes(1);
    if (mode === 'abort') controller.abort();
    else await vi.advanceTimersByTimeAsync(5_000);
    await expect(result).resolves.toBeNull();
    expect(vi.getTimerCount()).toBe(0);
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.open).toHaveBeenCalledTimes(3);
    expect(host.renderView).toHaveBeenCalledTimes(6);
    expect(mock.cancel).not.toHaveBeenCalled();
  } finally { vi.useRealTimers(); }
});

it('sends even a colliding session id to the reserved worker for all rows and detail', async () => {
  addStroke(docs.get(paths[1])!);
  const { host } = privateWorker();
  const round = await startMatrix(matrixRound(paths), signal(), vi.fn());
  const rows = await printMatrix(round, signal(), vi.fn());
  expect(rows?.map(ok)).toEqual([true, true, true]);
  expect(await matrixDetail(round, rows![1]!, area, signal())).toHaveLength(2);
  expect(host.open).toHaveBeenCalledTimes(4);
  expect(host.renderView).toHaveBeenCalledTimes(8);
  expect(host.retouchSync).toHaveBeenCalledTimes(2);
  expect(host.close.mock.calls.flat()).toEqual(Array(4).fill('editor'));
  for (const call of [mock.open, mock.close, mock.cancel, mock.renderView, mock.retouchSync]) expect(call).not.toHaveBeenCalled();
});

it.each(['busy', 'offline', 'protocol', 'methods'])('never falls back to the editor on %s', async fault => {
  const worker = privateWorker();
  if (fault === 'busy') Object.assign(mock, { beginTrial: vi.fn().mockRejectedValue(Error('busy')) });
  if (fault === 'offline') worker.hello.backend = { ...worker.hello.backend, available: false };
  if (fault === 'protocol') worker.hello.protocol = 99;
  if (fault === 'methods') worker.hello.methods = ['render_view'];
  await expect(startMatrix(matrixRound(paths), signal(), vi.fn())).rejects.toThrow();
  expect(worker.release).toHaveBeenCalledTimes(fault === 'busy' ? 0 : 1);
  expect(worker.host.open).not.toHaveBeenCalled();
  expect(mock.open).not.toHaveBeenCalled();
});

it('reopens the correct private pack both times even from a built-in editor', async () => {
  docs.set(paths[0], photo(extra));
  sessionStore.setState({ selection: paths[2], sidecar: docs.get(paths[2]) });
  freeze();
  const round = matrixRound(paths);
  const rows = await printMatrix(round, signal(), vi.fn());
  expect(rows?.map(ok)).toEqual([true, true, true]);
  const tiles = await matrixDetail(round, rows![0]!, area, signal());
  expect(tiles).toHaveLength(2);
  expect(mock.open.mock.calls.map(args => args[5]?.profileRoots)).toEqual([['custom-2'], [], [], ['custom-2']]);
  expect(mock.renderView.mock.calls.map(args => args[2].profile_roots)).toEqual(Array(8).fill(['custom-2']));
  expect(mock.close.mock.calls.flat()).toEqual(['trial-1', 'trial-2', 'trial-3', 'trial-4']);
  expect(mock.setProfileRoots).not.toHaveBeenCalled();
});

it.each(['geometry', 'adjustments', 'retouch'])('invalidates a new %s edit on the pinned photograph', async field => {
  freeze();
  const next = structuredClone(sessionStore.getState().sidecar);
  if (field === 'geometry') next.geometry.flipH = true;
  if (field === 'adjustments') next.adjustments.exposure = .25;
  if (field === 'retouch') addStroke(next);
  sessionStore.setState({ sidecar: next });
  expect((await print())?.map(ok)).toEqual([false, false, false]);
  expect(mock.open).not.toHaveBeenCalled();
});

it('trusts only the exact save of a pinned draft, before and after leaving its editor', async () => {
  const receipt = { stamp: '' };
  freeze(true, receipt);
  const draft = docs.get(paths[0])!;
  const saved = { ...draft, raw: { ...draft.raw, _spkRevision: { stamp: 'new' } } };
  mock.preview.mockImplementation(async path => snapshot(path, path === paths[0] ? 'new' : 'saved'));
  sessionStore.setState({ sidecar: saved });
  expect((await print())?.map(ok)).toEqual([false, false, false]);
  receipt.stamp = 'new';
  expect((await print())?.every(ok)).toBe(true);
  sessionStore.setState({ selection: paths[1], sidecar: docs.get(paths[1]) });
  expect((await print())?.every(ok)).toBe(true);
  sessionStore.setState({ selection: paths[0], sidecar: saved });
  expect((await print())?.every(ok)).toBe(true);
  const returned = { ...saved, adjustments: structuredClone(saved.adjustments),
    raw: { ...saved.raw, _spkRevision: { stamp: 'adjustment-reverted' } } };
  sessionStore.setState({ sidecar: { ...saved, adjustments: { ...saved.adjustments, exposure: .25 },
    raw: { ...saved.raw, _spkRevision: { stamp: 'adjusted' } } } });
  sessionStore.setState({ sidecar: returned });
  mock.preview.mockImplementation(async path => snapshot(path, path === paths[0] ? 'adjustment-reverted' : 'saved'));
  expect((await print())?.map(ok)).toEqual([false, false, false]);
  sessionStore.setState({ selection: paths[1], sidecar: docs.get(paths[1]) });
  expect((await print())?.map(ok)).toEqual([false, false, false]);
  const reopened = structuredClone(saved);
  reopened.raw._spkRevision = { stamp: 'round-trip' };
  mock.preview.mockImplementation(async path => snapshot(path, path === paths[0] ? 'round-trip' : 'saved'));
  sessionStore.setState({ selection: paths[0], engineSession: 'another', sidecar: reopened });
  expect((await print())?.map(ok)).toEqual([false, false, false]);
  sessionStore.setState({ engineSession: 'editor' });
  expect((await print())?.map(ok)).toEqual([false, false, false]);
});

function addStroke(sc: Sidecar) {
  sc.retouch = [{ id: 'spot', enabled: true, mode: 'clone', source: [.1, .32], seed: 9, feather: .5,
    strokes: [{ points: [[.25, .35], [.26, .33]], radius: .03 }] }];
}
it.each(['engine', 'port', 'available'])('never silently drops enabled retouching (%s)', async fault => {
  addStroke(docs.get(paths[1])!);
  if (fault === 'engine') sessionStore.getState().hello!.methods = ['render_view', 'cancel'];
  const sync = mock.retouchSync;
  if (fault === 'port') Object.assign(mock, { retouchSync: undefined });
  try {
    const rows = await print();
    expect(rows?.map(ok)).toEqual([true, fault === 'available', true]);
    expect(sync).toHaveBeenCalledTimes(fault === 'available' ? 1 : 0);
    if (fault === 'available') expect(sync.mock.calls[0]![0]).toBe('trial-2');
  } finally { mock.retouchSync = sync; }
});

it.each(['ratio', 'native', 'width', 'legacy'])('checks the display geometry independently of native inspection (%s)', async fault => {
  mock.renderView.mockResolvedValueOnce(image()).mockResolvedValueOnce(fault === 'ratio' ? image(40, 60)
    : fault === 'native' ? { ...image(), nativeSize: { width: 5999, height: 4000 } }
      : fault === 'width' ? image(59, 40) : { ...image(), nativeSize: undefined });
  if (fault === 'legacy') mock.open.mockResolvedValueOnce({ ...opened('legacy'), process_version: undefined, full_resolution: undefined });
  const rows = await print();
  expect(rows?.map(ok)).toEqual([fault === 'legacy', true, true]);
  expect(rows?.[0]?.pair).toBeNull();
});

it('rejects a changed first receipt after the last slow read even with equal recipes', async () => {
  const round = matrixRound(paths), rows = await printMatrix(round, signal(), vi.fn());
  let changed = false;
  mock.preview.mockImplementation(async path => {
    if (path === paths[2]) changed = true;
    return snapshot(path, path === paths[0] && changed ? 'replaced' : 'saved');
  });
  expect(await matrixUnchanged(round, rows!, signal())).toBe(false);
});

it.each(['close', 'restart'])('discards a late sixth image on %s without closing a reused handle', async action => {
  const controller = new AbortController(), progress = vi.fn();
  mock.renderView.mockImplementation(async () => {
    if (mock.renderView.mock.calls.length === 6) {
      if (action === 'close') controller.abort();
      else sessionStore.setState({ hostState: { phase: 'ready', hello: structuredClone(sessionStore.getState().hello!) } });
    }
    return image();
  });
  expect(await printMatrix(matrixRound(paths), controller.signal, progress)).toBeNull();
  expect(progress).toHaveBeenCalledTimes(2);
  expect(mock.close.mock.calls.flat()).toEqual(action === 'close' ? ['trial-1', 'trial-2', 'trial-3'] : ['trial-1', 'trial-2']);
  expect(mock.cancel).toHaveBeenCalledTimes(action === 'close' ? 1 : 0);
});
