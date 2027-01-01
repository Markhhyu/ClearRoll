// @vitest-environment jsdom
import React, { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SessionState } from '../state/session';
import type * as PlatformModule from '../platform';
import { newHole, newPair } from '@shared/pair';
import { ALL_FEATURES } from '@shared/params';
import { copyPhotoVariant, encodeSidecar, newSidecar } from '@shared/sidecar';
import { createLocalAdjustment } from '@shared/localAdjust';
import { EMPTY_CATALOG } from '@shared/stocks';

const libState = vi.hoisted(() => ({ entries: [] as unknown[], open: false }));
const fake = vi.hoisted(() => ({
  pending: vi.fn(),
  currentPrintDrawn: vi.fn(),
  select: vi.fn(), request: vi.fn(), renderProof: vi.fn(), cancel: vi.fn(), probe: vi.fn(), sidecarLoad: vi.fn(), pairLoad: vi.fn(),
  ensureDir: vi.fn(), pathExists: vi.fn(), log: vi.fn(), storeRead: vi.fn(), storeWrite: vi.fn(), pickFolder: vi.fn(), paint: vi.fn(),
  saveProjectOutputs: vi.fn(), workspaceBegin: vi.fn(), workspaceEnd: vi.fn(),
  onEvent: vi.fn(), message: vi.fn(), confirm: vi.fn(), reveal: vi.fn(),
  output: { width: 1, height: 1, colorSpace: 'display-p3', data: new Uint8Array([180, 120, 80, 255]) },
}));
vi.mock('../state/session', async () => {
  const { createStore } = await import('zustand/vanilla');
  const { useStore } = await import('zustand');
  const sessionStore = createStore<SessionState>(() => ({} as SessionState));
  return { sessionStore, select: fake.select, setPages: vi.fn(), canQuickExportCurrent: fake.currentPrintDrawn, hasPendingEdits: fake.pending,
    useSession: <T,>(selector: (s: SessionState) => T) => useStore(sessionStore, selector) };
});
vi.mock('../state/settings', () => {
  const state = { recalculateEffectsAfterCrop: false, instantCaption: false, instantCaptionText: '' };
  return {
    settingsStore: { getState: () => state },
    useSettings: <T,>(selector: (s: typeof state) => T) => selector(state),
  };
});
vi.mock('../ports/exportHost', () => ({ exportHostPort: () => ({ endpoint: () => ({ request: fake.request }), renderProof: fake.renderProof, probe: fake.probe }) }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ cancel: fake.cancel, onEvent: fake.onEvent }) }));
vi.mock('../platform', async (original) => ({ ...await original<typeof PlatformModule>(), platform: () => fake }));
vi.mock('../canvas/output', () => ({ useOutput: () => fake.output }));
vi.mock('../image/colorSpace', () => ({ paintOutput: fake.paint }));
vi.mock('../state/library', () => {
  const lib = libState;
  return {
    libraryStore: { getState: () => ({ catalog: { entries: lib.entries } }) },
    useLibrary: <T,>(selector: (s: { catalog: { entries: unknown[] } }) => T) =>
      selector({ catalog: { entries: lib.entries } }),
    saveProjectOutputs: fake.saveProjectOutputs,
    setLibraryOpen: (v: boolean) => { lib.open = v; },
  };
});
vi.mock('../windows/Filmstrip', () => ({ Thumb: () => null }));
vi.mock('./CollageDialog', () => ({
  CollageDialog: ({ frames, onClose }: { frames: readonly string[]; onClose: () => void }) =>
    <button data-testid="collage-paths" onClick={onClose}>{frames.join('|')}</button>,
}));
vi.mock('../controls/controls', () => ({
  Section: ({ children }: { children: ReactNode }) => <section>{children}</section>,
  Checkbox: () => null, NumberField: () => null, PillMenu: () => null, ScrubSlider: () => null,
}));
import * as batchRunner from './batchRunner';
import { ExportPage } from './ExportPage';
import { projectExports } from './projectExports';
import { DEFAULT_RECIPES } from './recipes';
import { sessionStore } from '../state/session';
import { endPhotoFlow, flowStore } from '../state/photoFlow';

let root: Root;
let div: HTMLDivElement;
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
}
const reply = (path: string) => ({ result: { path, width: 3000, height: 2000, bytes: 123 }, payload: new Uint8Array() });
async function mount() {
  div = document.createElement('div'); document.body.append(div);
  root = createRoot(div);
  await act(async () => { root.render(<ExportPage />); });
}
/** Let the batch's own promise chain, which outlives the click, run to its end. */
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
async function click(button: HTMLButtonElement) {
  await act(async () => { button.dispatchEvent(new MouseEvent('click', { bubbles: true })); });
}
async function type(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}
beforeEach(() => {
  endPhotoFlow(true);
  vi.resetAllMocks();
  fake.currentPrintDrawn.mockReturnValue(true);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  // The Node Vitest config uses classic JSX; production Vite uses the React plugin.
  vi.stubGlobal('React', React);
  fake.storeRead.mockResolvedValue(null);
  fake.storeWrite.mockResolvedValue(undefined);
  fake.pickFolder.mockResolvedValue('D:/proof-output');
  fake.sidecarLoad.mockResolvedValue(null);
  fake.ensureDir.mockResolvedValue(undefined);
  fake.pathExists.mockResolvedValue(false);
  fake.probe.mockResolvedValue({ width: 6000, height: 4000, metadata: {} });
  fake.request.mockImplementation(async (_method, params) => reply(params.path));
  fake.cancel.mockResolvedValue(true);
  fake.workspaceBegin.mockResolvedValue(71);
  fake.workspaceEnd.mockResolvedValue(undefined);
  fake.onEvent.mockReturnValue(() => {});
  fake.message.mockResolvedValue(undefined);
  fake.confirm.mockResolvedValue(false);
  fake.reveal.mockResolvedValue(undefined);
  libState.entries = [];
  libState.open = false;
  sessionStore.setState({ exportOpen: true, picked: ['D:/photos/b.NEF', 'D:/photos/a.NEF'],
    selection: 'D:/photos/a.NEF', engineSession: 'editor', batchExporting: false, developing: false, redecoding: false,
    nativeSize: { width: 6000, height: 4000 }, metadata: {}, gate: structuredClone(ALL_FEATURES),
    pair: null, pairInfo: null,
    catalog: EMPTY_CATALOG, sidecar: structuredClone(newSidecar()), savedGeometry: {},
    hello: { methods: ['export_frame'] } as SessionState['hello'],
  });
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  div?.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('export page batch integration', () => {
  it('folds old automatic duplicates, keeps distinct destinations and remembers the equivalent quick export', async () => {
    const base = DEFAULT_RECIPES[0]!;
    const duplicate = { ...base, id: 'custom-' + crypto.randomUUID(), name: base.name + ' (custom)' };
    const other = { ...duplicate, id: 'custom-recovered-0', subfolder: 'SpektraLab' };
    const saved = [...DEFAULT_RECIPES, other, { ...other, id: 'custom-' + crypto.randomUUID() },
      { ...DEFAULT_RECIPES[3], id: 'custom-recovered-3', name: 'Digital Intermediate (custom)' },
      { ...duplicate, id: 'custom-' + crypto.randomUUID(), name: 'Delivery' }, duplicate];
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? duplicate.id : saved);
    sessionStore.setState({ exportOpen: false });
    await mount();
    expect(fake.storeWrite).not.toHaveBeenCalled();
    await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.storeWrite).toHaveBeenCalledExactlyOnceWith('Export', 'last-used.json', base.id);
    await act(async () => { sessionStore.setState({ exportOpen: true }); });
    const rows = div.querySelectorAll<HTMLElement>('.recipe-list .stock-row');
    expect([...rows].map((row) => row.textContent)).toEqual([...DEFAULT_RECIPES.map((r) => r.name), other.name, 'Delivery']);
    expect(rows[0]!.classList.contains('selected')).toBe(true);
    await act(async () => { rows[4]!.click(); });
    expect(div.querySelectorAll<HTMLInputElement>('input.unit-field')[1]!.value).toBe('SpektraLab');
    expect(fake.storeWrite).toHaveBeenCalledTimes(1);
  });

  it('marks the working copy, then restores the previous quick export when reverting it', async () => {
    const base = DEFAULT_RECIPES[0]!;
    const draft = { ...base, id: 'draft-' + crypto.randomUUID(), name: base.name + ' (custom)', subfolder: 'Prints' };
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? draft.id : [...DEFAULT_RECIPES, draft]);
    await mount();
    expect(div.querySelector('.recipe-list .selected')?.textContent).toContain('Working copy');
    await type(div.querySelectorAll<HTMLInputElement>('input.unit-field')[1]!, base.subfolder);
    expect(div.querySelector('.recipe-list .selected')?.textContent).toBe(base.name);
    expect(fake.storeWrite).toHaveBeenCalledWith('Export', 'recipes.json', DEFAULT_RECIPES);
    expect(fake.storeWrite).toHaveBeenCalledWith('Export', 'last-used.json', base.id);
  });

  it('freezes bypass for selected unsaved and background photos throughout a batch', async () => {
    const selected = structuredClone(newSidecar()), background = structuredClone(newSidecar());
    selected.noFilm = true; background.noFilm = true;
    selected.params.filmEdge.active = true; selected.geometry.quarterTurns = 1;
    selected.geometry.crop = { x: .1, y: .2, width: .7, height: .6 };
    selected.adjustments.exposure = 1.25;
    background.adjustments.exposure = -.5;
    sessionStore.setState({ sidecar: selected });
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(background));
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    await mount(); await click(div.querySelector('[data-testid=export-run]')!);
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_path: 'D:/photos/b.NEF', no_film: true, adjustments: { exposure: -.5 } });
    selected.noFilm = false; selected.adjustments.exposure = 8;
    await act(async () => { pending.resolve(reply(fake.request.mock.calls[0]![1].path)); });
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ source_path: 'D:/photos/a.NEF', no_film: true,
      adjustments: { exposure: 1.25 }, geometry: { quarterTurns: 1, crop: { width: .7 } },
      source_geometry: { quarterTurns: 0, crop: { width: 1 } } });
    expect(sessionStore.getState().batchExporting).toBe(false);
    await click(div.querySelector('[data-testid=last-export]')!);
    const rows = document.querySelectorAll('[data-testid=export-receipt] li');
    expect(rows[1]?.textContent).toContain('Output exposure (EV) · 1.25');
    expect(rows[1]?.textContent).toContain('Shadows · 0');
  });
  it('freezes the selected unsaved grade, exports sequentially and never selects another photo', async () => {
    sessionStore.getState().sidecar.adjustments.exposure = 1.5;
    const before = sessionStore.getState();
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    await mount();
    expect(fake.paint).not.toHaveBeenCalled();
    expect(div.textContent).toContain('Update the engine to use export soft proofing');
    await click(div.querySelector('[data-testid=export-run]')!);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.workspaceBegin).toHaveBeenCalledOnce();
    expect(fake.workspaceEnd).not.toHaveBeenCalled();
    expect(fake.request.mock.calls[0]![0]).toBe('export_frame');
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_path: 'D:/photos/b.NEF', session: undefined });
    expect(sessionStore.getState().selection).toBe(before.selection);
    expect(sessionStore.getState().sidecar).toBe(before.sidecar);
    // Even an external mutation after the first job started cannot change
    // the selected photo's already-frozen export snapshot.
    sessionStore.getState().sidecar.adjustments.exposure = 9;
    await act(async () => { pending.resolve(reply(fake.request.mock.calls[0]![1].path)); });
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ session: 'editor',
      source_path: 'D:/photos/a.NEF', adjustments: { exposure: 1.5 } });
    expect(fake.select).not.toHaveBeenCalled();
    expect(sessionStore.getState().engineSession).toBe('editor');
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(fake.workspaceEnd).toHaveBeenCalledExactlyOnceWith(71);
    expect(div.textContent).toContain('2 of 2 processed');
  });
  it('cancels a private job by progress id, skips later frames and keeps truthful progress', async () => {
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(Object.assign(new Error('cancelled'), { code: 'cancelled' })); return true; });
    await mount();
    await click(div.querySelector('[data-testid=export-run]')!);
    const job = fake.request.mock.calls[0]![1];
    const stop = [...div.querySelectorAll('button')].find((b) => b.textContent === 'Stop')!;
    await click(stop);
    expect(fake.cancel).toHaveBeenCalledExactlyOnceWith('', job.progress_id);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.select).not.toHaveBeenCalled();
    expect(sessionStore.getState().selection).toBe('D:/photos/a.NEF');
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(div.textContent).toContain('0 of 2 processed');
    expect(div.textContent).toContain('cancelled');
    expect(fake.workspaceEnd).toHaveBeenCalledExactlyOnceWith(71);
    await settle();
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(fake.message).not.toHaveBeenCalled();
  });
  it('does not start any export or release an unowned lease when another process owns the workspace', async () => {
    fake.workspaceBegin.mockRejectedValue(new Error('Workspace busy'));
    await mount(); await click(div.querySelector('[data-testid=export-run]')!);
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.workspaceEnd).not.toHaveBeenCalled();
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(div.textContent).toContain('Workspace busy');
  });
  it('clears the batch UI even if releasing the lease reports an error', async () => {
    fake.workspaceEnd.mockRejectedValue(new Error('Lease release failed'));
    await mount(); await click(div.querySelector('[data-testid=export-run]')!);
    expect(fake.workspaceEnd).toHaveBeenCalledExactlyOnceWith(71);
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(fake.log).toHaveBeenCalledWith('error', expect.stringContaining('Lease release failed'));
  });
  it('blocks export with a clear message when the host only supports the older methods', async () => {
    sessionStore.setState({ hello: { methods: ['render', 'write_image', 'export_image'] } as SessionState['hello'] });
    await mount();
    expect((div.querySelector('[data-testid=export-run]') as HTMLButtonElement).disabled).toBe(true);
    expect(div.textContent).toContain('Update the engine to export');
    expect(fake.request).not.toHaveBeenCalled();
  });
});

describe('export progress and completion', () => {
  const run = () => div.querySelector('[data-testid=export-run]') as HTMLButtonElement;
  const bar = () => div.querySelector('[data-testid=export-progress]')!;
  const progress = (fields: Record<string, unknown>) => act(async () => {
    (fake.onEvent.mock.calls[0]![0] as (e: Record<string, unknown>) => void)({ event: 'progress', session: '', ...fields });
  });
  it('moves the bar with the active job’s progress events and ignores other jobs', async () => {
    const unsubscribe = vi.fn();
    fake.onEvent.mockReturnValue(unsubscribe);
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    await mount(); await click(run());
    const job = fake.request.mock.calls[0]![1] as { progress_id: string };
    expect(bar().getAttribute('aria-valuenow')).toBe('0');
    await progress({ progress_id: 'another-job', fraction: 0.9, stage: 'render' });
    expect(bar().getAttribute('aria-valuenow')).toBe('0');
    await progress({ progress_id: job.progress_id, fraction: 0.5, stage: 'render' });
    expect(bar().getAttribute('aria-valuenow')).toBe('25');
    expect(div.textContent).toContain('0 of 2 processed · rendering 50%');
    await progress({ progress_id: job.progress_id, fraction: 1, stage: 'done' });
    expect(bar().getAttribute('aria-valuenow')).toBe('50');
    expect(unsubscribe).not.toHaveBeenCalled();
    await act(async () => { pending.resolve(reply(fake.request.mock.calls[0]![1].path)); });
    await settle();
    expect(bar().getAttribute('aria-valuenow')).toBe('100');
    expect(div.textContent).toContain('2 of 2 processed');
    expect(div.textContent).not.toContain('%');
    expect(fake.onEvent).toHaveBeenCalledOnce();
    expect(unsubscribe).toHaveBeenCalledOnce();
  });
  it('advances before the batch settles and replaces the previous completion during a slow removal', async () => {
    const first = deferred<ReturnType<typeof reply>>(), second = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    await mount(); await click(run());
    const event = (i: number, stage: string, fraction: number) =>
      progress({ progress_id: fake.request.mock.calls[i]![1].progress_id, stage, fraction });
    await event(0, 'done', 1);
    expect(div.textContent).not.toContain('done 100%');
    await act(async () => first.resolve(reply(fake.request.mock.calls[0]![1].path)));
    await settle();
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(div.textContent).toContain('1 of 2 processed');
    expect(bar().getAttribute('aria-valuenow')).toBe('50');
    await event(1, 'retouch_smart', 0.5);
    await event(0, 'done', 1);
    expect(div.textContent).toContain('1 of 2 processed · smart removal 50%');
    expect(div.textContent).toContain('a.NEF');
    const during = Number(bar().getAttribute('aria-valuenow'));
    expect(during).toBeGreaterThan(50);
    await event(1, 'render', 0);
    expect(Number(bar().getAttribute('aria-valuenow'))).toBeGreaterThanOrEqual(during);
    expect(div.textContent).not.toContain('smart removal');
    await act(async () => second.resolve(reply(fake.request.mock.calls[1]![1].path)));
    await settle();
    expect(bar().getAttribute('aria-valuenow')).toBe('100');
  });

  it('a frame that fails mid-stage leaves no stage behind either', async () => {
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    await mount(); await click(run());
    const job = fake.request.mock.calls[0]![1] as { progress_id: string };
    await progress({ progress_id: job.progress_id, fraction: 0.4, stage: 'render' });
    expect(div.textContent).toContain('rendering 40%');
    await act(async () => { pending.reject(Object.assign(new Error('disk full'), { code: 'io_error' })); });
    await settle();
    expect(div.querySelector('[data-testid=export-status]')!.textContent).toBe('2 of 2 processed');
    expect(div.textContent).not.toContain('%');
    expect(div.textContent).toContain('disk full');
  });
  it('a stop during encoding leaves no stage behind, and a page opened anew starts clean', async () => {
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(Object.assign(new Error('cancelled'), { code: 'cancelled' })); return true; });
    await mount(); await click(run());
    const job = fake.request.mock.calls[0]![1] as { progress_id: string };
    await progress({ progress_id: job.progress_id, fraction: 0.6, stage: 'encode' });
    expect(div.textContent).toContain('0 of 2 processed · encoding 60%');
    await click([...div.querySelectorAll('button')].find((b) => b.textContent === 'Stop')!);
    await settle();
    expect(div.querySelector('[data-testid=export-status]')!.textContent).toBe('0 of 2 processed · stopped');
    expect(bar().getAttribute('aria-valuenow')).toBe('0');
    expect(div.textContent).toContain('cancelled');
    // Reopening clears inline progress. Details are available only on demand.
    await act(async () => { sessionStore.setState({ exportOpen: false }); });
    await act(async () => { sessionStore.setState({ exportOpen: true }); });
    expect(div.querySelector('[data-testid=export-status]')!.textContent).toBe('');
    expect(div.textContent).not.toContain('cancelled');
    expect(div.textContent).not.toContain('stopped');
    expect(run()).toBeTruthy();
  });
  const receiptRows = () => [...document.querySelectorAll('[data-testid=export-receipt] li')];
  const openReceipt = async () => {
    await click(div.querySelector<HTMLButtonElement>('[data-testid=last-export]')!);
    return receiptRows();
  };

  it('keeps the captured shadows when a new edit arrives before dispatch, then recaptures on a new run', async () => {
    const first = structuredClone(newSidecar());
    Object.assign(first.adjustments, { enabled: true, exposure: 0.25, shadows: 20 });
    sessionStore.setState({ picked: [], sidecar: first });
    const lease = deferred<number>();
    fake.workspaceBegin.mockReturnValueOnce(lease.promise);
    await mount(); await click(run());
    expect(fake.workspaceBegin).toHaveBeenCalledOnce();
    expect(fake.request).not.toHaveBeenCalled();
    const later = structuredClone(first);
    later.adjustments.shadows = 62;
    await act(async () => sessionStore.setState({ sidecar: later }));
    await act(async () => lease.resolve(71)); await settle();
    expect(fake.request.mock.calls[0]![1].adjustments).toMatchObject({ exposure: 0.25, shadows: 20 });
    const [old] = await openReceipt();
    expect(old?.textContent).toContain('Shadows · 20');
    expect(old?.textContent).not.toContain('Shadows · 62');
    await click(document.querySelector('[data-testid=export-receipt] button')!);
    await click(run()); await settle();
    expect(fake.request.mock.calls[1]![1].adjustments).toMatchObject({ exposure: 0.25, shadows: 62 });
    const [next] = await openReceipt();
    expect(next?.textContent).toContain('Shadows · 62');
    expect(next?.textContent).not.toContain('Shadows · 20');
  });

  it('does not label disabled exposure and shadows as applied adjustments', async () => {
    const bypass = structuredClone(newSidecar());
    Object.assign(bypass.adjustments, { enabled: false, exposure: 1.125, shadows: 62 });
    sessionStore.setState({ picked: [], sidecar: bypass });
    await mount(); await click(run()); await settle();
    expect(fake.request.mock.calls[0]![1].adjustments).toMatchObject({ enabled: false });
    const [row] = await openReceipt();
    expect(row?.textContent).not.toContain('1.125');
    expect(row?.textContent).not.toContain('Shadows · 62');
    expect(row?.textContent).toContain('Output exposure (EV) · Off');
    expect(row?.textContent).toContain('Shadows · Off');
  });

  it('omits post-development settings from a Cineon file even when grading is enabled', async () => {
    const di = DEFAULT_RECIPES.find(r => r.format === 'di')!;
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [di] : di.id);
    const graded = structuredClone(newSidecar());
    Object.assign(graded.adjustments, { enabled: true, exposure: 1.125, shadows: 62 });
    sessionStore.setState({ picked: [], sidecar: graded,
      hello: { methods: ['export_frame', 'export_cineon'] } as SessionState['hello'] });
    await mount(); await click(run()); await settle();
    expect(fake.request.mock.calls[0]![0]).toBe('export_cineon');
    const [row] = await openReceipt();
    expect(row?.getAttribute('data-result')).toBe('written');
    expect(row?.textContent).toContain('Cineon');
    expect(row?.textContent).not.toContain('Output exposure');
    expect(row?.textContent).not.toContain('Shadows');
  });

  it('keeps the original order and distinguishes a cancelled job from the unstarted tail after reopening', async () => {
    const paths = ['D:/first/a.NEF', 'D:/photos/a.NEF', 'D:/last/a.NEF'];
    sessionStore.setState({ picked: paths });
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockImplementationOnce(async (_method, params) => reply(params.path)).mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(Object.assign(new Error('cancelled'), { code: 'cancelled' })); return true; });
    await mount(); await click(run());
    await click([...div.querySelectorAll('button')].find((b) => b.textContent === 'Stop')!);
    await settle();
    await act(async () => { sessionStore.setState({ exportOpen: false }); });
    await act(async () => { sessionStore.setState({ exportOpen: true, picked: [paths[1]!] }); });
    const rows = await openReceipt();
    expect(rows.map(row => row.getAttribute('data-result'))).toEqual(['written', 'cancelled', 'notStarted']);
    paths.forEach((path, i) => expect(rows[i]?.textContent).toContain(path));
    expect(rows[0]?.textContent).toContain(fake.request.mock.calls[0]![1].path);
    expect(rows[0]?.textContent).toContain('3000 × 2000');
    const filter = document.querySelector<HTMLSelectElement>('[data-testid=export-receipt] select')!;
    await act(async () => { filter.value = 'notStarted'; filter.dispatchEvent(new Event('change', { bubbles: true })); });
    expect(receiptRows()).toHaveLength(1);
    expect(receiptRows()[0]?.textContent).toContain('D:/last/a.NEF');
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.message).not.toHaveBeenCalled();
  });

  it('identifies a rejected project file without changing the original write count or retrying', async () => {
    fake.saveProjectOutputs.mockImplementationOnce(async (photos, checks) => {
      checks.set(photos[1].path, 'rejected');
      checks.set(photos[0].path, 'verified');
      return 'unconfirmed';
    });
    await mount(); await click(run()); await settle();
    const rows = await openReceipt();
    expect(rows.map(row => row.getAttribute('data-result'))).toEqual(['written', 'written']);
    expect(rows[0]?.textContent).toContain('Project entry verified');
    expect(rows[1]?.textContent).toContain('not registered');
    expect(rows[1]?.textContent).toContain(fake.request.mock.calls[1]![1].path);
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
  });

  it('does not transfer a project check to an older result at the same destination', async () => {
    const batch = projectExports();
    const s = newSidecar();
    const frame = { path: 'D:/a.NEF', params: s.params, noFilm: false, decode: s.decode, geometry: s.geometry,
      filmGeometry: s.geometry, filmSourceGeometry: s.geometry, adjustments: s.adjustments, gate: structuredClone(ALL_FEATURES),
      native: { width: 1, height: 1 }, variant: { id: 'a', name: 'A' } };
    const older = { kind: 'written' as const, path: 'D:/out/a.png', width: 1, height: 1, carriesEdits: true };
    const latest = { ...older, path: 'd:/OUT/a.png' };
    const unrelated = { ...older, path: 'D:/out/c.png' };
    batch.add(frame, older);
    batch.add(frame, latest);
    batch.add({ ...frame, path: 'D:/c.NEF' }, unrelated);
    fake.saveProjectOutputs.mockImplementationOnce(async (_photos, checks) => {
      checks.set(latest.path, 'verified');
      return 'saved';
    });
    expect(await batch.flush()).toBe('saved');
    expect(batch.check(latest)).toBe('verified');
    expect(batch.check(older)).toBeUndefined();
    expect(batch.check({ ...latest })).toBeUndefined();
    expect(batch.check(unrelated)).toBeUndefined();
  });

  it('shows all selected photos as unstarted when stopped while reading the first sidecar', async () => {
    const sidecar = deferred<null>();
    fake.sidecarLoad.mockReturnValueOnce(sidecar.promise);
    await mount(); await click(run());
    await click([...div.querySelectorAll('button')].find((b) => b.textContent === 'Stop')!);
    await act(async () => { sidecar.resolve(null); });
    await settle();
    expect((await openReceipt()).map(row => row.getAttribute('data-result'))).toEqual(['notStarted', 'notStarted']);
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('keeps a confirmed output when another lane fails and does not count a queue error as a failed photo', async () => {
    const runner = vi.spyOn(batchRunner, 'runBatch').mockImplementationOnce(async (options) => {
      await options.runOne(options.items[1]!, 0, undefined);
      throw new Error('lane offline');
    });
    try {
      await mount(); await click(run()); await settle();
      expect(fake.message).toHaveBeenCalledWith('Export finished',
        expect.stringContaining('1 written, 0 skipped, 0 failed.'), 'warning');
      expect(fake.message.mock.calls[0]![1]).toContain('lane offline');
      const rows = await openReceipt();
      expect(rows.map(row => row.getAttribute('data-result'))).toEqual(['notStarted', 'written']);
      expect(rows[1]?.textContent).toContain('D:/photos/a.NEF');
      expect(document.querySelector('[data-testid=export-receipt]')?.textContent).toContain('lane offline');
      expect(fake.request).toHaveBeenCalledOnce();
      expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
    } finally {
      runner.mockRestore();
    }
  });

  it('checks a lost reply without registering that file or resending it', async () => {
    fake.request.mockRejectedValueOnce(Object.assign(new Error('gone'), { code: 'host_exited' }));
    fake.pathExists.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    await mount(); await click(run()); await settle();
    const [lost, confirmed] = fake.request.mock.calls.map(([, args]) => args.path);
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.message.mock.calls[0]![1]).toContain('1 written, 0 skipped, 0 failed.');
    expect(fake.message.mock.calls[0]![1]).toContain('1 unconfirmed');
    expect(fake.message.mock.calls[0]![1]).toContain(lost);
    expect(fake.saveProjectOutputs).toHaveBeenCalledExactlyOnceWith([expect.objectContaining({ path: confirmed })], expect.any(Map));
    expect(div.textContent).toContain('A file is present');
    expect(sessionStore.getState().batchExporting).toBe(false);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Show in folder')!);
    expect(fake.reveal).toHaveBeenCalledExactlyOnceWith(lost);
    const rows = await openReceipt();
    expect(rows.map(row => row.getAttribute('data-result'))).toEqual(['unconfirmed', 'written']);
    expect(rows[0]?.textContent).toContain(lost);
    expect(rows[0]?.textContent).not.toContain('A file is present');
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
  });

  it('can check a late file again without exporting or registering it', async () => {
    fake.request.mockRejectedValueOnce(Object.assign(new Error('timed out'), { code: 'timeout' }));
    await mount(); await click(run()); await settle();
    const path = fake.request.mock.calls[0]![1].path;
    expect(div.textContent).toContain('No file visible yet');
    fake.pathExists.mockResolvedValueOnce(true);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Check again')!); await settle();
    expect(fake.pathExists).toHaveBeenLastCalledWith(path);
    expect(div.textContent).toContain('A file is present');
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
    expect(fake.message).toHaveBeenCalledOnce();
  });

  it('reviews a stopped quick export from the options menu without a second write', async () => {
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? DEFAULT_RECIPES[0]!.id : null);
    sessionStore.setState({ exportOpen: false });
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(Object.assign(new Error('cancelled'), { code: 'cancelled' })); return true; });
    await mount(); await click(div.querySelector('[data-testid=quick-current]')!);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Stop')!);
    await settle();
    // A newly selected incomplete pair blocks writes, but not receipt review.
    await act(async () => sessionStore.setState({ selection: 'D:/photos/pair.spektrapair', pair: newPair('D:/photos') }));
    expect(div.querySelector<HTMLButtonElement>('[data-testid=quick-current]')?.disabled).toBe(true);
    expect(div.querySelector<HTMLButtonElement>('[aria-label="Export options"]')?.disabled).toBe(false);
    await act(async () => {
      div.querySelector('[aria-label="Export options"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    const entries = [...document.querySelectorAll<HTMLElement>('[role=menuitem]')];
    const entry = entries.find(item => item.textContent === 'Last export')!;
    expect(entries.filter(item => !item.hasAttribute('data-disabled'))).toEqual([entry]);
    await act(async () => { entry.click(); });
    expect(receiptRows().map(row => row.getAttribute('data-result'))).toEqual(['cancelled']);
    expect(receiptRows()[0]?.textContent).toContain('D:/photos/a.NEF');
    await click(document.querySelector('[data-testid=export-receipt] button')!);
    expect(receiptRows()).toHaveLength(0);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.storeWrite).not.toHaveBeenCalled();
  });

  it('shows a queued photo separately and releasing it does not restart the batch', async () => {
    const rows = ['a','b','c'].map((name, i) => ({
      id: name, source: 'D:/photos/' + name + '.NEF', path: 'D:/out/' + name + '.jpg',
      recipeSnapshot: 'PV2 · ' + i, overwrite: false,
      ...(i === 0 ? { digest: 'd'.repeat(64) } : i === 2 ? { waiting: true } : {}),
    }));
    Object.assign(fake, { kind: 'tauri' });
    try {
      let saved = rows;
      fake.storeWrite.mockImplementation(async (_area, _file, value) => { saved = value; });
      fake.storeRead.mockImplementation(async (_area, file) => file === 'pending-review.json' ? saved : null);
      sessionStore.setState({ picked: rows.map(r => r.source) });
      await mount();
      const items = div.querySelectorAll('.export-review-item');
      expect(items).toHaveLength(3);
      expect(items[0]?.textContent).toContain('Recorded SHA-256');
      expect(items[1]?.textContent).toContain('no file receipt');
      expect(items[2]?.textContent).toContain('Not dispatched');
      expect(run().disabled).toBe(true);
      await click(items[2]!.querySelector('button')!);
      expect(saved).toEqual(rows.slice(0, 2));
      expect(run().disabled).toBe(true);
      await act(async () => sessionStore.setState({ picked: [rows[2]!.source] }));
      // A lone pick cannot redirect the single-photo control from the open photo.
      expect(run().disabled).toBe(true);
      await act(async () => sessionStore.setState({ selection: rows[2]!.source }));
      expect(run().disabled).toBe(false);
      expect(fake.request).not.toHaveBeenCalled();
      expect(fake.saveProjectOutputs).not.toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(fake, 'kind');
    }
  });

  it('does not silently start a selection larger than the review list can protect', async () => {
    Object.assign(fake, { kind: 'tauri' });
    try {
      sessionStore.setState({ picked: Array.from({ length: 33 }, (_, i) => 'D:/photos/' + i + '.NEF') });
      fake.confirm.mockResolvedValueOnce(false);
      await mount();
      await click(run());
      expect(fake.confirm.mock.calls[0]?.[1]).toContain('32');
      expect(fake.workspaceBegin).not.toHaveBeenCalled();
      expect(fake.request).not.toHaveBeenCalled();
      expect(fake.storeWrite).not.toHaveBeenCalled();
      expect(sessionStore.getState().batchExporting).toBe(false);
    } finally {
      Reflect.deleteProperty(fake, 'kind');
    }
  });

  it('restores text only and blocks a quick or ordinary retry until explicit review', async () => {
    const reminder = { id: crypto.randomUUID(), source: 'd:/Photos/A.NEF', path: 'D:/out/A-2.jpg',
      recipeSnapshot: 'PV2 · +0.25', overwrite: false, digest: 'f'.repeat(64) };
    Object.assign(fake, { kind: 'tauri' });
    try {
      let saved = [reminder];
      fake.storeWrite.mockImplementation(async (_area, _file, value) => { saved = value; });
      fake.storeRead.mockImplementation(async (_area, file) =>
        file === 'pending-review.json' ? saved : file === 'last-used.json' ? DEFAULT_RECIPES[0]!.id : null);
      sessionStore.setState({ exportOpen: false, picked: [] });
      await mount();
      expect(div.querySelector('[data-testid=review-exports]')).not.toBeNull();
      await click(div.querySelector('[data-testid=quick-current]')!);
      await act(async () => sessionStore.setState({ exportOpen: true }));
      expect(run().disabled).toBe(true);
      const review = div.querySelector('[data-testid=export-review]')!;
      expect(review.textContent).toContain(reminder.recipeSnapshot);
      expect(review.textContent).toContain(reminder.path);
      expect(review.textContent).toContain(reminder.digest);
      expect(review.querySelectorAll('button')).toHaveLength(1);
      expect(fake.request).not.toHaveBeenCalled();
      expect(fake.pathExists).not.toHaveBeenCalledWith(reminder.path);
      expect(fake.reveal).not.toHaveBeenCalled();
      expect(fake.saveProjectOutputs).not.toHaveBeenCalled();
      fake.storeWrite.mockRejectedValueOnce(new Error('disk full'));
      await click(div.querySelector('[data-testid=reviewed-export]')!);
      expect(run().disabled).toBe(true);
      await click(div.querySelector('[data-testid=reviewed-export]')!);
      expect(fake.storeWrite).toHaveBeenLastCalledWith('Export', 'pending-review.json', []);
      expect(run().disabled).toBe(false);
      expect(fake.request).not.toHaveBeenCalled();
      expect(fake.workspaceEnd).toHaveBeenCalledTimes(2);
    } finally {
      Reflect.deleteProperty(fake, 'kind');
    }
  });

  it('keeps quick export receipts available for review without sending another request', async () => {
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? DEFAULT_RECIPES[0]!.id : null);
    sessionStore.setState({ exportOpen: false });
    fake.request.mockRejectedValueOnce(new Error('lost reply'));
    await mount(); await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    const path = fake.request.mock.calls[0]![1].path;
    expect(div.querySelector('[data-testid=review-exports]')).not.toBeNull();
    await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    await act(async () => sessionStore.setState({ exportOpen: true }));
    expect(run().disabled).toBe(true);
    fake.pathExists.mockResolvedValueOnce(true);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Check again')!); await settle();
    expect(fake.pathExists).toHaveBeenLastCalledWith(path);
    expect(div.textContent).toContain('A file is present');
    expect(run().disabled).toBe(true);
    await click(div.querySelector('[data-testid=reviewed-export]')!);
    expect(run().disabled).toBe(false);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.saveProjectOutputs).toHaveBeenCalledExactlyOnceWith([], expect.any(Map));
    expect(fake.workspaceBegin).toHaveBeenCalledOnce();
    expect(fake.storeWrite).not.toHaveBeenCalled();
  });

  it('keeps the original recipe in a pending receipt after another batch and a file recheck', async () => {
    const first = copyPhotoVariant(structuredClone(newSidecar()), 'scan', 'Morning scan');
    first.params.scanFilm = true;
    first.adjustments.exposure = 1.25;
    first.adjustments.shadows = -35;
    sessionStore.setState({ picked: [], sidecar: first,
      hello: { methods: ['export_frame'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.request.mockRejectedValueOnce(new Error('lost reply'));
    await mount(); await click(run()); await settle();
    const lost = fake.request.mock.calls[0]![1].path;
    const original = 'Morning scan · PV1 · ' + first.params.filmStock + ' · Scan film';
    const [row] = await openReceipt();
    expect(row?.textContent).toContain(original);
    expect(row?.textContent).toContain(DEFAULT_RECIPES[0]!.name + ' · JPEG');
    await click(document.querySelector('[data-testid=export-receipt] button')!);

    const second = copyPhotoVariant(structuredClone(newSidecar()), 'print', 'Evening print');
    second.processVersion = 2;
    await act(async () => sessionStore.setState({ selection: 'D:/photos/b.NEF', sidecar: second }));
    await act(async () => { div.querySelectorAll<HTMLElement>('.recipe-list .stock-row')[2]!.click(); });
    await click(run()); await settle();
    const [latest] = await openReceipt();
    expect(latest?.textContent).toContain('Evening print · PV2');
    expect(latest?.textContent).toContain(DEFAULT_RECIPES[2]!.name + ' · PNG');
    await click(document.querySelector('[data-testid=export-receipt] button')!);

    fake.pathExists.mockResolvedValueOnce(true);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Check again')!); await settle();
    expect(fake.pathExists).toHaveBeenLastCalledWith(lost);
    const review = div.querySelector('[data-testid=export-review]')!.textContent;
    expect(review).toContain('A file is present');
    expect(review).toContain(original);
    expect(review).toContain('1.25');
    expect(review).toContain('Shadows · -35');
    expect(review).toContain(DEFAULT_RECIPES[0]!.name + ' · JPEG');
    expect(review).not.toContain('Evening print');
    expect(review).not.toContain('PNG');
    expect(fake.request).toHaveBeenCalledTimes(2);
  });

  it('retains unresolved outputs across unrelated batches and prevents an overlapping write', async () => {
    const fixed = { ...DEFAULT_RECIPES[0]!, id: 'fixed', name: 'Delivery', existing: 'overwrite',
      folder: { kind: 'fixed', path: 'D:/out' }, subfolder: '', naming: { tokens: ['originalName'] } };
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [fixed] : fixed.id);
    sessionStore.setState({ selection: 'D:/A/001.NEF', picked: [] });
    fake.request.mockRejectedValueOnce(new Error('lost reply'));
    await mount(); await click(run()); await settle();
    expect(run().disabled).toBe(true);
    await act(async () => sessionStore.setState({ selection: 'd:/a/001.nef' }));
    expect(run().disabled).toBe(true);
    await act(async () => sessionStore.setState({ selection: 'D:/B/001.NEF' }));
    expect(run().disabled).toBe(false);
    await click(run()); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.message.mock.calls.at(-1)![1]).toContain('Cannot overwrite an input');
    await act(async () => sessionStore.setState({ selection: 'D:/B/002.NEF' }));
    await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, p]) => p.path)).toEqual(['D:/out/001.jpg', 'D:/out/002.jpg']);
    const review = div.querySelector('[data-testid=export-review]')!;
    expect(review.textContent).toContain('D:/A/001.NEF');
    expect(review.textContent).toContain('D:/out/001.jpg');
    const later = deferred<boolean>();
    fake.pathExists.mockReturnValueOnce(later.promise);
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Check again')!);
    await click(div.querySelector('[data-testid=reviewed-export]')!);
    await act(async () => later.resolve(true));
    expect(div.querySelector('[data-testid=export-review]')).toBeNull();
    expect(fake.request).toHaveBeenCalledTimes(2);
  });

  it('keeps a missing receipt visible when a stop races the transport error', async () => {
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(new Error('broken IPC')); return true; });
    await mount(); await click(run());
    await click([...div.querySelectorAll('button')].find(b => b.textContent === 'Stop')!); await settle();
    expect(fake.message.mock.calls[0]![1]).toContain('No file visible yet');
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.saveProjectOutputs).toHaveBeenCalledExactlyOnceWith([], expect.any(Map));
    expect(sessionStore.getState().batchExporting).toBe(false);
  });

  it('keeps the written file accessible when quick export registration is unconfirmed', async () => {
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? DEFAULT_RECIPES[0]!.id : null);
    sessionStore.setState({ exportOpen: false });
    fake.saveProjectOutputs.mockResolvedValueOnce('unconfirmed');
    await mount(); await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    expect(div.textContent).toContain('1 exported');
    expect(div.textContent).toContain('Project update unconfirmed');
    await click([...div.querySelectorAll('button')].find((button) => button.textContent === 'Open folder')!);
    expect(fake.reveal).toHaveBeenCalledExactlyOnceWith(fake.request.mock.calls[0]![1].path);
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.saveProjectOutputs).toHaveBeenCalledOnce();
    expect(sessionStore.getState().batchExporting).toBe(false);
  });

  it('unlocks after a rejected registration and clears the warning on a later confirmed export', async () => {
    fake.saveProjectOutputs.mockRejectedValueOnce(new Error('response lost')).mockResolvedValueOnce('saved');
    await mount(); await click(run()); await settle();
    expect(div.textContent).toContain('Project update unconfirmed');
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(fake.request).toHaveBeenCalledTimes(2);
    await click(run()); await settle();
    expect(div.textContent).toContain('2 exported');
    expect(div.textContent).not.toContain('Project update unconfirmed');
    expect(fake.saveProjectOutputs).toHaveBeenCalledTimes(2);
  });

  it('reports both the file failure and the uncertain project update without counting a second failure', async () => {
    fake.request.mockRejectedValueOnce(Object.assign(new Error('disk full'), { code: 'io_error' }));
    fake.saveProjectOutputs.mockResolvedValueOnce('unconfirmed');
    await mount(); await click(run()); await settle();
    expect(fake.message.mock.calls[0]![1]).toContain('1 written, 0 skipped, 1 failed.\ndisk full');
    expect(fake.message.mock.calls[0]![1]).toContain('Project update unconfirmed');
    expect(fake.request).toHaveBeenCalledTimes(2);
  });

  it('also warns about completed files when stopping during the next export', async () => {
    const pending = deferred<ReturnType<typeof reply>>();
    fake.request.mockImplementationOnce(async (_method, params) => reply(params.path)).mockReturnValueOnce(pending.promise);
    fake.cancel.mockImplementation(async () => { pending.reject(Object.assign(new Error('cancelled'), { code: 'cancelled' })); return true; });
    fake.saveProjectOutputs.mockResolvedValueOnce('unconfirmed');
    await mount(); await click(run());
    await click([...div.querySelectorAll('button')].find((button) => button.textContent === 'Stop')!);
    await settle();
    expect(div.textContent).toContain('1 exported Project update unconfirmed');
    expect(div.textContent).toContain(fake.request.mock.calls[0]![1].path);
    expect(sessionStore.getState().batchExporting).toBe(false);
    expect(fake.message).not.toHaveBeenCalled();
  });

  it('reports completion inline and reveals the file only on request', async () => {
    libState.entries = [{}];
    await mount(); await click(run()); await settle();
    expect(div.textContent).toContain('2 exported');
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(libState.open).toBe(false);
    expect(fake.reveal).not.toHaveBeenCalled();
    await click([...div.querySelectorAll('button')].find((button) => button.textContent === 'Open folder')!);
    expect(fake.reveal).toHaveBeenCalledExactlyOnceWith(fake.request.mock.calls[0]![1].path);
  });
  it('exports the current photo when filtering leaves just one different pick', async () => {
    sessionStore.setState({ picked: ['D:/photos/c.NEF'] });
    await mount();
    expect(run().textContent).toBe('Export current photo');
    await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, params]) => params.source_path)).toEqual(['D:/photos/a.NEF']);
    expect(fake.sidecarLoad).not.toHaveBeenCalled();
  });
  it('keeps the previous export selection separate from equally many different styling picks', async () => {
    const { selection, sidecar, picked } = sessionStore.getState();
    flowStore.setState({
      source: { path: selection!, image: fake.output, recipe: sidecar, baseline: 'test', draft: false },
      members: [selection!, 'D:/photos/c.NEF'],
    });
    await mount();
    await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, params]) => params.source_path)).toEqual([selection]);
    expect(sessionStore.getState().picked).toEqual(picked);
    expect(flowStore.getState().members).toEqual([selection, 'D:/photos/c.NEF']);
  });
  it('does not submit hidden picks from the previous selection', async () => {
    libState.entries = [{ path: 'D:/photos/a.NEF', rating: 5 }, { path: 'D:/photos/b.NEF', rating: 0 }];
    flowStore.setState({ filter: { ratingMin: 5, flag: 'all', label: 'all' } });
    await mount();
    await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, params]) => params.source_path)).toEqual(['D:/photos/a.NEF']);
    expect(sessionStore.getState().picked).toHaveLength(2);
  });
  it('retains batch export for an entirely visible filtered selection', async () => {
    libState.entries = ['a', 'b'].map(id => ({ path: `D:/photos/${id}.NEF`, rating: 5 }));
    flowStore.setState({ filter: { ratingMin: 5, flag: 'all', label: 'all' } });
    await mount();
    await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, params]) => params.source_path)).toEqual(sessionStore.getState().picked);
  });
  it('keeps the collage scope until it closes and takes fresh picks on reopen', async () => {
    const initial = sessionStore.getState().picked;
    await mount();
    const openCollage = async () => { await click(div.querySelector('[data-testid=open-collage]')!); await settle(); };
    const dialog = () => div.querySelector<HTMLButtonElement>('[data-testid=collage-paths]')!;
    await openCollage();
    expect(dialog().textContent).toBe(initial.join('|'));
    const next = [...initial, 'D:/photos/c.NEF'];
    await act(async () => { sessionStore.setState({ picked: next }); });
    expect(dialog().textContent).toBe(initial.join('|'));
    await click(dialog());
    await openCollage();
    expect(dialog().textContent).toBe(next.join('|'));
    await act(async () => { sessionStore.setState({ exportOpen: false }); });
    await act(async () => { sessionStore.setState({ exportOpen: true, picked: [] }); });
    expect(dialog()).toBeNull();
  });
  it('refuses an unseen current recipe before any export work and waits for a new click', async () => {
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? 'tiff-prophoto' : null);
    fake.currentPrintDrawn.mockReturnValue(false);
    sessionStore.setState({ exportOpen: false });
    await mount();
    const button = () => div.querySelector<HTMLButtonElement>('[data-testid=quick-current]')!;
    const before = fake.storeWrite.mock.calls.length;
    await click(button()); await settle();
    expect(div.querySelector('.export-notice')?.textContent).toContain('Check the updated preview');
    expect(sessionStore.getState()).toMatchObject({ batchExporting: false, exportOpen: false });
    expect(fake.workspaceBegin).not.toHaveBeenCalled();
    expect(fake.ensureDir).not.toHaveBeenCalled();
    expect(fake.pathExists).not.toHaveBeenCalled();
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.saveProjectOutputs).not.toHaveBeenCalled();
    expect(fake.storeWrite).toHaveBeenCalledTimes(before);

    fake.currentPrintDrawn.mockReturnValue(true);
    await act(async () => sessionStore.setState({ imageVersion: 42 }));
    await settle();
    expect(fake.request).not.toHaveBeenCalled();
    await click(button()); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(div.textContent).toContain('1 exported');
    fake.currentPrintDrawn.mockReturnValue(false);
    await click(button()); await settle();
    expect(div.querySelector('.export-notice')?.textContent).not.toContain('1 exported');
    expect(fake.request).toHaveBeenCalledOnce();
  });
  it('keeps first-use setup accessible while the editor is still rendering', async () => {
    fake.currentPrintDrawn.mockReturnValue(false);
    sessionStore.setState({ exportOpen: false });
    await mount();
    await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    const { setPages } = await import('../state/session');
    expect(setPages).toHaveBeenCalledWith({ exportOpen: true });
    expect(fake.currentPrintDrawn).not.toHaveBeenCalled();
    expect(fake.request).not.toHaveBeenCalled();
  });
  it('quick export reuses the saved recipe and explicitly writes only the current image in a multi-selection', async () => {
    fake.storeRead.mockImplementation(async (_area, file) => file === 'last-used.json' ? 'tiff-prophoto' : null);
    sessionStore.setState({ exportOpen: false });
    await mount();
    await click(div.querySelector('[data-testid=quick-current]')!); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_path: 'D:/photos/a.NEF', format: 'tiff16' });
    expect(div.textContent).toContain('1 exported');
    expect(sessionStore.getState().picked).toHaveLength(2);
  });
  it('reports an unsupported background PV2 photo and still writes the PV1 photo', async () => {
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    await mount(); await click(run()); await settle();
    expect(fake.request).toHaveBeenCalledTimes(1);
    expect(fake.request.mock.calls[0]![1]).toMatchObject({ source_path: 'D:/photos/a.NEF', process_version: 1 });
    expect(fake.message.mock.calls[0]![1]).toMatch(/1 written, 0 skipped, 1 failed[\s\S]*process version/i);
    expect(sessionStore.getState().batchExporting).toBe(false);
  });

  it('passes the advertised process versions to a mixed export', async () => {
    sessionStore.setState({ hello: { methods: ['export_frame'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    await mount(); await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, req]) => req.process_version)).toEqual([2, 1]);
  });

  it('refreshes only a refused photo, keeps the previous outputs and confirms the recaptured settings', async () => {
    const conflict = structuredClone(newSidecar());
    conflict.processVersion = 2;
    conflict.params.filmEdge.pair = true;
    sessionStore.setState({ hello: { methods: ['export_frame'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(conflict));
    const refresh = () => div.querySelector<HTMLButtonElement>('[data-testid=refresh-export-recipe]')!;
    await mount(); await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, req]) => req.source_path)).toEqual(['D:/photos/a.NEF']);
    expect(fake.message.mock.calls[0]![1]).toMatch(/1 written, 0 skipped, 1 failed[\s\S]*half.frame/i);
    expect(fake.probe).not.toHaveBeenCalled();
    expect(refresh().parentElement?.textContent).toContain('b.NEF');
    await click(refresh()); await settle();
    fake.sidecarLoad.mockRejectedValueOnce(new Error('read failed'));
    await click(refresh()); await settle();
    expect(refresh().parentElement?.textContent).toContain('read failed');
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(fake.request).toHaveBeenCalledOnce();

    const corrected = structuredClone(conflict);
    corrected.params.filmEdge.pair = false;
    corrected.adjustments.exposure = 1.25;
    corrected.adjustments.shadows = 31;
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(corrected));
    await click(refresh()); await settle();
    expect(fake.confirm.mock.calls[0]![1]).toMatch(/D:\/photos\/b\.NEF[\s\S]*PV2[\s\S]*JPEG[\s\S]*ClearRoll\/b.*\.jpg[\s\S]*Add a number/);
    expect(fake.confirm.mock.calls[0]![1]).toContain('1.25');
    expect(fake.confirm.mock.calls[0]![1]).toContain('Shadows · 31');
    expect(fake.ensureDir).toHaveBeenCalledOnce();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(sessionStore.getState().batchExporting).toBe(false);

    const pending = deferred<boolean>();
    fake.confirm.mockReturnValueOnce(pending.promise);
    await click(refresh());
    expect(refresh().disabled).toBe(true);
    expect(fake.request).toHaveBeenCalledOnce();
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(conflict));
    await act(async () => pending.resolve(true)); await settle();
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ source_path: 'D:/photos/b.NEF', process_version: 2,
      params: { overscan_pair: false }, adjustments: { exposure: 1.25, shadows: 31 } });
    const [confirmed] = await openReceipt();
    expect(confirmed?.textContent).toContain('Shadows · 31');
    expect(div.textContent).toContain('a.NEF: →');
    expect(div.textContent).toContain('b.NEF: →');
    expect(refresh()).toBeNull();
  });

  it.each(['written', 'unconfirmed', 'input'])('protects the %s path across single-photo refresh and reopening', async kind => {
    const recipe = { ...DEFAULT_RECIPES[0]!, id: 'fixed', name: 'Delivery', existing: 'overwrite',
      folder: { kind: 'fixed', path: 'D:/out' }, subfolder: '', naming: { tokens: ['originalName'] } };
    const first = kind === 'input' ? 'D:/out/001.jpg' : 'D:/A/001.NEF';
    const other = 'D:/B/001.NEF';
    sessionStore.setState({ selection: first, picked: [first, other] });
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [recipe] : recipe.id);
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    fake.pathExists.mockResolvedValue(true);
    if (kind === 'unconfirmed') fake.request.mockRejectedValueOnce(new Error('lost reply'));
    await mount(); await click(run()); await settle();
    const attempts = kind === 'input' ? 0 : 1;
    expect(fake.request).toHaveBeenCalledTimes(attempts);
    if (attempts) expect(fake.request.mock.calls[0]![1].path).toBe('D:/out/001.jpg');
    await act(async () => sessionStore.setState({ exportOpen: false }));
    await act(async () => sessionStore.setState({ exportOpen: true }));
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(newSidecar()));
    fake.confirm.mockResolvedValue(true);
    const refresh = () => div.querySelector<HTMLButtonElement>('[data-testid=refresh-export-recipe]')!;
    await click(refresh()); await settle();
    expect(fake.request).toHaveBeenCalledTimes(attempts);
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(fake.message.mock.calls.at(-1)![1]).toContain('Cannot overwrite an input');
    expect(refresh().disabled).toBe(false);
    expect(sessionStore.getState().batchExporting).toBe(false);
  });

  it.each(['changed', 'unreadable'])('protects original inputs after a failed pair refresh (%s) and another photo retry', async scenario => {
    const fixed = { ...DEFAULT_RECIPES[0]!, id: 'fixed', name: 'Delivery', existing: 'overwrite',
      folder: { kind: 'fixed', path: 'D:/out' }, subfolder: '', naming: { tokens: ['originalName'] } };
    const path = 'D:/photos/pair.spektrapair';
    const pair = { ...newPair('D:/out'), left: newHole('D:/out/A.jpg'), right: newHole('D:/out/C.jpg') };
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [fixed] : fixed.id);
    sessionStore.setState({ picked: [path, 'D:/photos/b.NEF'] });
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    fake.pairLoad.mockResolvedValueOnce(pair);
    fake.pathExists.mockResolvedValue(true);
    fake.confirm.mockResolvedValue(true);
    const retries = () => div.querySelectorAll<HTMLButtonElement>('[data-testid=refresh-export-recipe]');
    await mount(); await click(run()); await settle();
    expect(retries()).toHaveLength(2);
    if (scenario === 'changed') fake.pairLoad.mockResolvedValueOnce({ ...pair, right: newHole('D:/out/B.jpg') });
    else fake.pairLoad.mockRejectedValueOnce(new Error('cannot read pair'));
    await click(retries()[0]!); await settle();
    expect(fake.pairLoad).toHaveBeenCalledTimes(2);
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(newSidecar()));
    await click(retries()[1]!); await settle();
    expect(fake.request).not.toHaveBeenCalled();
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(fake.message.mock.calls.at(-1)![1]).toContain('D:/out/b.jpg');
    expect(retries()).toHaveLength(2);
  });

  it('reserves a suffix for a refreshed photo while the original file is still invisible', async () => {
    const fixed = { ...DEFAULT_RECIPES[0]!, id: 'fixed', name: 'Delivery', folder: { kind: 'fixed', path: 'D:/out' },
      subfolder: '', naming: { tokens: ['originalName'] } };
    sessionStore.setState({ selection: 'D:/A/001.NEF', picked: ['D:/A/001.NEF', 'D:/B/001.NEF'] });
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [fixed] : fixed.id);
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    fake.request.mockRejectedValueOnce(new Error('lost reply'));
    await mount(); await click(run()); await settle();
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(newSidecar()));
    fake.confirm.mockResolvedValue(true);
    await click(div.querySelector('[data-testid=refresh-export-recipe]')!); await settle();
    expect(fake.request.mock.calls.map(([, args]) => args.path)).toEqual(['D:/out/001.jpg', 'D:/out/001-2.jpg']);
    expect(fake.saveProjectOutputs.mock.calls.at(-1)![0]).toEqual([expect.objectContaining({ path: 'D:/out/001-2.jpg' })]);
    expect(div.textContent).toContain('No file visible yet');
  });

  it('uses the confirmed overwrite name when an invalid capture date falls back to today', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 4, 1, 23, 59));
    const dated = { ...DEFAULT_RECIPES[0]!, id: 'dated', name: 'Dated', existing: 'overwrite',
      naming: { order: ['originalName', 'date'], tokens: ['originalName', 'date'], separator: '_' } };
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [dated] : dated.id);
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    fake.probe.mockResolvedValue({ width: 300, height: 200, metadata: { datetime_original: 'invalid' } });
    fake.pathExists.mockResolvedValue(true);
    await mount(); await click(run()); await settle();
    fake.sidecarLoad.mockResolvedValue(encodeSidecar(newSidecar()));
    fake.confirm.mockImplementation(async () => {
      vi.setSystemTime(new Date(2026, 4, 2, 0, 1));
      return true;
    });
    await click(div.querySelector('[data-testid=refresh-export-recipe]')!); await settle();
    const path = 'D:/photos/ClearRoll/b_2026-05-01.jpg';
    expect(fake.confirm.mock.calls[0]![1]).toContain(path);
    expect(fake.confirm.mock.calls[0]![1]).toContain('Overwrite');
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ path, overwrite: true });
  });

  it('keeps refresh disabled when the current destination colour space is unsupported', async () => {
    fake.sidecarLoad.mockResolvedValue(encodeSidecar({ ...newSidecar(), processVersion: 2 }));
    const custom = { ...DEFAULT_RECIPES[0], id: 'wide', name: 'Wide', colorSpace: 'rec2020' };
    fake.storeRead.mockImplementation(async (_area, file) => file === 'recipes.json' ? [...DEFAULT_RECIPES, custom] : null);
    await mount(); await click(run()); await settle();
    const refresh = div.querySelector<HTMLButtonElement>('[data-testid=refresh-export-recipe]')!;
    expect(refresh.disabled).toBe(false);
    await act(async () => div.querySelectorAll<HTMLElement>('.recipe-list .stock-row')[4]!.click());
    expect(run().disabled).toBe(true);
    expect(refresh.disabled).toBe(true);
    await click(refresh);
    expect(fake.confirm).not.toHaveBeenCalled();
    expect(fake.request).toHaveBeenCalledOnce();
  });

  it('recaptures unsaved corrections after reopening and honours Stop while confirmation is pending', async () => {
    const conflict = structuredClone(newSidecar());
    conflict.processVersion = 2;
    conflict.params.filmEdge.pair = true;
    sessionStore.setState({ sidecar: conflict,
      hello: { methods: ['export_frame'], process_versions: [1, 2] } as SessionState['hello'] });
    await mount(); await click(run()); await settle();
    expect(fake.request.mock.calls.map(([, req]) => req.source_path)).toEqual(['D:/photos/b.NEF']);
    await act(async () => sessionStore.setState({ exportOpen: false }));
    const corrected = structuredClone(conflict);
    corrected.params.filmEdge.pair = false;
    corrected.adjustments.exposure = -.75;
    await act(async () => sessionStore.setState({ sidecar: corrected, exportOpen: true }));
    const refresh = () => div.querySelector<HTMLButtonElement>('[data-testid=refresh-export-recipe]')!;
    const pending = deferred<boolean>();
    fake.confirm.mockReturnValueOnce(pending.promise);
    await click(refresh());
    expect(fake.confirm).toHaveBeenCalledOnce();
    await click([...div.querySelectorAll('button')].find((b) => b.textContent === 'Stop')!);
    await act(async () => pending.resolve(true)); await settle();
    expect(fake.request).toHaveBeenCalledOnce();
    expect(fake.workspaceBegin).toHaveBeenCalledOnce();
    fake.confirm.mockResolvedValue(true);
    await click(refresh()); await settle();
    expect(fake.request).toHaveBeenCalledTimes(2);
    expect(fake.request.mock.calls[1]![1]).toMatchObject({ source_path: 'D:/photos/a.NEF',
      session: 'editor', process_version: 2, adjustments: { exposure: -.75 } });
    expect(fake.sidecarLoad).toHaveBeenCalledExactlyOnceWith('D:/photos/b.NEF');
  });

  it('shows completion totals and the cause on partial or total failure', async () => {
    fake.request.mockRejectedValueOnce(Object.assign(new Error('disk full'), { code: 'io_error' }));
    await mount(); await click(run()); await settle();
    expect(fake.message.mock.calls[0]).toEqual(['Export finished', '1 written, 0 skipped, 1 failed.\ndisk full', 'warning']);
    expect(div.querySelector('[data-testid=refresh-export-recipe]')).toBeNull();
    expect(fake.reveal).not.toHaveBeenCalled();
    fake.request.mockRejectedValue(Object.assign(new Error('disk full'), { code: 'io_error' }));
    await click(run()); await settle();
    expect(fake.message.mock.calls[1]![1]).toContain('0 written, 0 skipped, 2 failed.');
  });
});

describe('export recipe proof', () => {
  const proofCanvas = () => div.querySelector<HTMLCanvasElement>('[data-testid=export-proof]')!;
  const proofReply = (generation: number, colorSpace = 'Display P3') => ({
    ...fake.output, proof: { generation, file_width: 6000, file_height: 4000, color_space: colorSpace,
      bit_depth: 8 as const, stats: { pixels: 24_000_000, outside_fraction: .02, moved_fraction: .1, clipped_fraction: .003 },
      compression_simulated: false as const, print_cached: true },
  });
  it('proofs a PV2 photo when the engine advertises linear processing', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ sidecar: { ...newSidecar(), processVersion: 2 },
      hello: { methods: ['export_frame', 'render_proof'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof.mock.calls[0]![0]).toMatchObject({ process_version: 2 });
  });

  it('drops stale proof pixels immediately for PV2 Cineon and prepares a fresh proof on recovery', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ sidecar: { ...newSidecar(), processVersion: 2 }, picked: ['D:/photos/a.NEF'],
      hello: { methods: ['export_frame', 'render_proof', 'export_cineon'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const run = div.querySelector<HTMLButtonElement>('[data-testid=export-run]')!;
    const choose = (index: number) => act(async () => div.querySelectorAll<HTMLElement>('.recipe-list .stock-row')[index]!.click());
    expect(proofCanvas().style.display).not.toBe('none');
    await choose(3);
    expect(proofCanvas().style.display).toBe('none');
    expect(div.querySelector('[data-testid=proof-stats]')).toBeNull();
    expect(div.textContent).toMatch(/digital intermediate uses process version 1/i);
    expect(run.disabled).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).toHaveBeenCalledOnce();
    await choose(0);
    expect(run.disabled).toBe(false);
    expect(proofCanvas().style.display).toBe('none');
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).toHaveBeenCalledTimes(2);
    expect(proofCanvas().style.display).not.toBe('none');
    expect(fake.request).not.toHaveBeenCalled();
  });

  it('distinguishes a draft export from a saved recipe when the current revision is still valid', async () => {
    fake.pending.mockReturnValue(true);
    await mount();
    expect(div.querySelector('.export-proof [role="status"]')?.textContent).toContain('unsaved');
    expect(div.querySelector('[data-testid=proof-stats]')).toBeNull();
    expect(div.querySelector('.export-proof [role="alert"]')).toBeNull();
    expect(div.querySelector<HTMLButtonElement>('[data-testid=export-run]')?.disabled).toBe(false);
    fake.pending.mockReturnValue(false);
    act(() => sessionStore.setState({ savingEdits: false }));
    expect(div.querySelector('.export-proof')?.textContent).not.toContain('unsaved');
  });

  it('identifies the window draft on conflict without starting an export', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['export_frame', 'render_proof'] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(div.querySelector('[data-testid=proof-stats]')).not.toBeNull();
    const warning = () => div.querySelector('.export-proof [role="alert"]');
    expect(warning()).toBeNull();
    try {
      act(() => sessionStore.setState({ externalEditConflict: true }));
      expect(warning()?.textContent).toContain('unsaved');
      expect(div.querySelector('[data-testid=proof-stats]')).not.toBeNull();
      expect(fake.request).not.toHaveBeenCalled();
    } finally {
      act(() => sessionStore.setState({ externalEditConflict: false }));
    }
    expect(warning()).toBeNull();
  });

  it('hides a stale proof after losing PV2 support without blocking a mixed batch', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ sidecar: { ...newSidecar(), processVersion: 2 }, picked: ['D:/photos/a.NEF'],
      hello: { methods: ['export_frame', 'render_proof'], process_versions: [1, 2] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const button = div.querySelector<HTMLButtonElement>('[data-testid=export-run]')!;
    expect(div.querySelector('[data-testid=proof-stats]')).not.toBeNull();
    expect(button.disabled).toBe(false);
    await act(async () => sessionStore.setState({
      hello: { methods: ['export_frame', 'render_proof'], process_versions: [1] } as SessionState['hello'],
    }));
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).toHaveBeenCalledOnce();
    expect(div.querySelector('[data-testid=proof-stats]')).toBeNull();
    expect(div.textContent).toMatch(/process version/i);
    expect(button.disabled).toBe(true);
    await act(async () => sessionStore.setState({ picked: ['D:/photos/a.NEF', 'D:/photos/b.NEF'] }));
    expect(button.disabled).toBe(false);
  });

  it('clears the previous proof if the latest snapshot fails at dispatch', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['export_frame', 'render_proof'] } as SessionState['hello'] });
    fake.renderProof.mockResolvedValueOnce(proofReply(1)).mockRejectedValueOnce(new Error('snapshot refused'));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(proofCanvas().style.display).not.toBe('none');
    await act(async () => div.querySelectorAll<HTMLElement>('.recipe-list .stock-row')[1]!.click());
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(div.textContent).toContain('snapshot refused');
    expect(proofCanvas().style.display).toBe('none');
    expect(div.querySelector('[data-testid=proof-stats]')).toBeNull();
  });

  it('explains masked DI before requesting a proof and leaves a mixed batch runnable', async () => {
    vi.useFakeTimers();
    const sidecar = structuredClone(newSidecar());
    sidecar.adjustments.local = [createLocalAdjustment('linear')];
    sessionStore.setState({ sidecar, picked: ['D:/photos/a.NEF'],
      hello: { methods: ['export_frame', 'render_proof', 'export_cineon'] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount();
    await act(async () => div.querySelectorAll('.recipe-list .stock-row')[3]!
      .dispatchEvent(new MouseEvent('click', { bubbles: true })));
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).not.toHaveBeenCalled();
    expect(div.textContent).toContain('local masks');
    const run = div.querySelector<HTMLButtonElement>('[data-testid=export-run]')!;
    expect(run.disabled).toBe(true);
    await act(async () => sessionStore.setState({ picked: ['D:/photos/a.NEF', 'D:/photos/b.NEF'] }));
    expect(run.disabled).toBe(false);
  });

  it('refuses ordinary saved bypass on an old host and also refuses DI until film simulation is restored', async () => {
    vi.useFakeTimers();
    const sidecar = structuredClone(newSidecar()); sidecar.noFilm = true; sidecar.params.filmEdge.active = true;
    sidecar.geometry.crop = { x: .1, y: .2, width: .6, height: .7 };
    sessionStore.setState({ sidecar, gate: { ...ALL_FEATURES, noFilm: false },
      hello: { methods: ['export_frame', 'render_proof', 'export_cineon'] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect((div.querySelector('[data-testid=export-run]') as HTMLButtonElement).disabled).toBe(true);
    expect(div.textContent).toContain('without film simulation');
    expect(fake.renderProof).not.toHaveBeenCalled();
    await act(async () => div.querySelectorAll('.recipe-list .stock-row')[3]!
      .dispatchEvent(new MouseEvent('click', { bubbles: true })));
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect((div.querySelector('[data-testid=export-run]') as HTMLButtonElement).disabled).toBe(true);
    expect(fake.renderProof).not.toHaveBeenCalled();
    expect(div.textContent).toContain('Enable film simulation');
  });
  it('does not display or accept a proof from the previous film mode while bypass changes', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['export_frame', 'render_proof'] } as SessionState['hello'] });
    const bypass = deferred<ReturnType<typeof proofReply>>(), film = deferred<ReturnType<typeof proofReply>>();
    fake.renderProof.mockResolvedValueOnce(proofReply(1)).mockReturnValueOnce(bypass.promise).mockReturnValueOnce(film.promise);
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    await act(async () => sessionStore.setState({ sidecar: { ...sessionStore.getState().sidecar, noFilm: true } }));
    expect(proofCanvas().style.display).toBe('none');
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof.mock.calls[1]![0].no_film).toBe(true);
    await act(async () => sessionStore.setState({ sidecar: { ...sessionStore.getState().sidecar, noFilm: false } }));
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const latest = fake.renderProof.mock.calls[2]![0];
    await act(async () => { film.resolve(proofReply(latest.generation)); });
    expect(proofCanvas().style.display).not.toBe('none');
    await act(async () => { bypass.resolve(proofReply(2, 'stale bypass')); });
    expect(fake.paint).toHaveBeenCalledTimes(2);
    expect(div.querySelector('[data-testid=proof-stats]')?.textContent).not.toContain('stale bypass');
  });
  it('keeps a finished proof when only recipe naming or destination settings change', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['export_frame', 'render_proof'] } as SessionState['hello'] });
    fake.renderProof.mockImplementation(async ({ generation }: { generation: number }) => proofReply(generation));
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).toHaveBeenCalledOnce();
    const fields = div.querySelectorAll<HTMLInputElement>('input.unit-field');
    await type(fields[0]!, 'My export');
    await type(fields[1]!, 'Approved');
    await click([...div.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent?.trim() === 'Beside the original')!);
    await click([...div.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === 'Film')!);
    await act(async () => { await vi.advanceTimersByTimeAsync(250); });
    expect(fake.storeWrite).toHaveBeenCalled();
    expect(fake.renderProof).toHaveBeenCalledOnce();
    expect(fake.cancel).not.toHaveBeenCalled();
    expect(fake.paint).toHaveBeenCalledOnce();
    expect((div.querySelector('[data-testid=export-proof]') as HTMLCanvasElement).style.display).not.toBe('none');
  });
  it('retains the same photo while updating, but hides it on selection changes and discards late results', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['export_frame', 'render_proof'] } as SessionState['hello'] });
    const update = deferred<ReturnType<typeof proofReply>>(), nextPhoto = deferred<ReturnType<typeof proofReply>>();
    fake.renderProof.mockResolvedValueOnce(proofReply(1)).mockReturnValueOnce(update.promise).mockReturnValueOnce(nextPhoto.promise);
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    await act(async () => div.querySelectorAll('.recipe-list .stock-row')[1]!
      .dispatchEvent(new MouseEvent('click', { bubbles: true })));
    expect(proofCanvas().style.display).not.toBe('none');
    expect(div.querySelector('[role=status]')?.textContent).toContain('Updating export proof');
    expect(div.querySelector('[data-testid=proof-stats]')?.textContent).toContain('Before JPEG compression');
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    await act(async () => sessionStore.setState({ selection: 'D:/photos/b.NEF', engineSession: 'next-editor' }));
    expect(proofCanvas().style.display).toBe('none');
    expect(div.querySelector('[data-testid=proof-stats]')).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const latest = fake.renderProof.mock.calls[2]![0];
    const current = proofReply(latest.generation, 'ProPhoto RGB');
    await act(async () => { nextPhoto.resolve(current); });
    expect(proofCanvas().style.display).not.toBe('none');
    expect(fake.paint).toHaveBeenLastCalledWith(proofCanvas(), current);
    await act(async () => { update.resolve(proofReply(2, 'stale recipe')); });
    expect(fake.paint).toHaveBeenCalledTimes(2);
    expect(div.querySelector('[data-testid=proof-stats]')?.textContent).toContain('ProPhoto RGB');
  });
  it('uses a frozen export snapshot and ignores a superseded recipe response', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ displaySpace: 'display-p3', hello: { methods: ['export_frame', 'render_proof'],
      export_spaces: ['sRGB', 'display-p3', 'prophoto', 'adobe-rgb', 'rec2020'] } as SessionState['hello'] });
    const first = deferred<ReturnType<typeof proofReply>>(), second = deferred<ReturnType<typeof proofReply>>();
    fake.renderProof.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    await mount();
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    expect(fake.renderProof).toHaveBeenCalledOnce();
    const before = fake.renderProof.mock.calls[0]![0];
    expect(before).toMatchObject({ session: 'editor', format: 'jpeg', color_space: 'display-p3', display: 'display-p3', long_edge: 0 });
    expect(before).not.toHaveProperty('path');
    await act(async () => { div.querySelectorAll('.recipe-list .stock-row')[1]!.dispatchEvent(new MouseEvent('click', { bubbles: true })); });
    expect(fake.cancel).toHaveBeenCalledWith('editor', before.progress_id);
    await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const latest = fake.renderProof.mock.calls[1]![0];
    expect(latest).toMatchObject({ format: 'tiff16', color_space: 'prophoto' });
    const current = proofReply(latest.generation, 'ProPhoto RGB');
    await act(async () => { second.resolve(current); });
    expect(fake.paint).toHaveBeenLastCalledWith(div.querySelector('canvas'), current);
    expect(div.querySelector('[data-testid=proof-stats]')?.textContent).toContain('6000 × 4000');
    expect(div.querySelector('[data-testid=proof-stats]')?.textContent).toContain('2.00%');
    await act(async () => { first.resolve(proofReply(before.generation)); });
    expect(fake.paint).toHaveBeenCalledOnce();
    expect(fake.request).not.toHaveBeenCalled();
  });
  it('cancels a proof when the page closes and never paints its late result', async () => {
    vi.useFakeTimers();
    sessionStore.setState({ hello: { methods: ['render_proof', 'export_frame'] } as SessionState['hello'] });
    const pending = deferred<ReturnType<typeof proofReply>>(); fake.renderProof.mockReturnValue(pending.promise);
    await mount(); await act(async () => { await vi.advanceTimersByTimeAsync(210); });
    const request = fake.renderProof.mock.calls[0]![0];
    await act(async () => { sessionStore.setState({ exportOpen: false }); });
    expect(fake.cancel).toHaveBeenCalledWith('editor', request.progress_id);
    await act(async () => { pending.resolve(proofReply(request.generation)); });
    expect(fake.paint).not.toHaveBeenCalled();
  });
});
