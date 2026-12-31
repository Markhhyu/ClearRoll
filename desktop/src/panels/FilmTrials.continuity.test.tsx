// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar, decodeSidecar } from '@shared/sidecar';
import { newHole, newPair } from '@shared/pair';
import { StockCatalog } from '@shared/stocks';
import type * as Exporter from '../export/exporter';
import type * as Runtime from '../state/sessionRuntime';
import { t } from '../i18n';
import { platform } from '../platform';
import { flushSave, sessionStore, undo, setParams, undoBoundary } from '../state/session';
import { FilmTrials } from './FilmTrials';

const io = vi.hoisted(() => ({
  open: vi.fn(),
  openPair: vi.fn(async () => ({ session: 'trial-pair' })),
  print: vi.fn(async () => {}),
  close: vi.fn(async (_session: string) => {}),
  proof: vi.fn(async (_recipe: unknown, _frame: Exporter.FrameToExport) => ({
    width: 1, height: 1, data: new Uint8Array(4), colorSpace: 'sRGB', params: _frame.params,
  })),
}));

vi.mock('../ports/host', () => ({ hostPort: () => io }));
vi.mock('../image/colorSpace', () => ({
  paintOutput: (canvas: HTMLCanvasElement, sample: Exporter.FrameToExport) => {
    const { filmStock, printStock, printBrightnessStops } = sample.params;
    canvas.dataset.recipe = [filmStock, printStock, printBrightnessStops].join('/');
    return true;
  },
}));
vi.mock('../state/sessionRuntime', async importOriginal => {
  const runtime = await importOriginal<typeof Runtime>();
  return {
    ...runtime,
    createSessionRuntime: (...args: Parameters<typeof runtime.createSessionRuntime>) => ({
      ...runtime.createSessionRuntime(...args), requestPrint: io.print,
    }),
  };
});
vi.mock('../export/exporter', async importOriginal => ({
  ...await importOriginal<typeof Exporter>(),
  renderProof: io.proof,
}));

const portra = 'kodak_portra_400';
const vision = 'kodak_vision3_50d';
const paper = 'kodak_2383';
const alternate = 'kodak_2393';
const triX = 'kodak_tri_x_400';
const monoPaper = 'ilford_multigrade_iv_rc';
const catalog = new StockCatalog([
  ...[portra, 'film-2', 'film-3', 'film-4', vision].map(id => ({
    id, name: id, stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: false,
  })),
  { id: 'slide', name: 'Slide', stage: 'filming', type: 'positive', use: 'still', hasPreviewLUT: false },
  { id: triX, name: 'Tri-X 400', stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: false,
    monochrome: true, targetPrint: monoPaper },
  { id: 'mono-slide', name: 'B&W slide', stage: 'filming', type: 'positive', use: 'still', hasPreviewLUT: false, monochrome: true },
  { id: paper, name: 'Kodak 2383', stage: 'printing', use: 'cine', hasPreviewLUT: false },
  { id: alternate, name: 'Kodak 2393', stage: 'printing', use: 'cine', hasPreviewLUT: false },
  { id: 'warm', name: 'Warmtone', stage: 'printing', use: 'still', hasPreviewLUT: false, monochrome: true },
  { id: monoPaper, name: 'Ilford Multigrade IV RC', stage: 'printing', use: 'still', hasPreviewLUT: false, monochrome: true },
]);

let container: HTMLElement;
let root: Root;

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.clearAllMocks();
  vi.spyOn(platform(), 'sidecarSave').mockResolvedValue('mock receipt');
  io.open.mockImplementation(async () => ({ session: `trial-${io.open.mock.calls.length}` }));
  const sidecar = structuredClone(newSidecar());
  Object.assign(sidecar.params, { filmStock: portra, printStock: paper, printBrightnessStops: 0.25 });
  sessionStore.setState({
    selection: '/mock/A.ARW', engineSession: 'editor', sidecar, catalog,
    nativeSize: { width: 800, height: 600 }, metadata: {},
    hello: {
      protocol: 1, host_version: 'test', build_info: '', backend: { api: 'mock', device_name: 'mock' },
      capabilities: null, resources_dir: '', methods: ['render_proof'], process_versions: [1, 2],
    },
  });
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root.render(<FilmTrials />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  await flushSave();
  container.remove();
  sessionStore.setState(sessionStore.getInitialState(), true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function control(id: string) {
  const button = document.querySelector<HTMLButtonElement>(`[data-testid="film-trials-${id}"]`);
  if (!button) throw Error(`Missing trial control ${id}`);
  return button;
}

async function press(button: HTMLButtonElement) {
  expect(button.disabled).toBe(false);
  await act(async () => button.click());
}

async function tool(label: string) {
  const button = [...document.querySelectorAll<HTMLButtonElement>('.trial-tools button')]
    .find(item => item.textContent === label);
  if (!button) throw Error(`Missing trial tool ${label}`);
  await press(button);
}

// Assert the actual A/B canvases. Finding a prefetched grid tile alone
// cannot prove that the user is looking at the selected combination.
function checkPreview(index: 0 | 1, film: string, print: string, stops: number) {
  const figure = document.querySelectorAll('.trial-compare figure')[index]!;
  expect(figure.querySelector('canvas')?.dataset.recipe).toBe([film, print, stops].join('/'));
  const caption = figure.querySelector('figcaption')?.textContent;
  expect(caption).toBe(`${index ? 'B' : 'A'} · ${catalog.stock(film)!.name} · ${catalog.stock(print)!.name} · +${stops} EV`);
}

function paperNotice() {
  return document.querySelector('[data-testid="film-trials-paper-change"]')?.textContent;
}

it('explains the actual replacement paper for B and cancels without editing or saving', async () => {
  const { sidecar, undo, redo } = sessionStore.getState();
  const before = structuredClone({ sidecar, undo, redo });
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  expect(paperNotice()).toBe('');
  await press(control(`stock-${triX}`));
  checkPreview(1, triX, monoPaper, 0.25);
  expect(paperNotice()).toBe(t('filmTrials.paperChanged', { original: 'Kodak 2383', replacement: 'Ilford Multigrade IV RC' }));
  await press(control(`stock-${vision}`));
  checkPreview(1, vision, paper, 0.25);
  expect(paperNotice()).toBe('');
  await press(control(`stock-${triX}`));
  await press(control('cancel'));
  expect(await flushSave()).toBe(true);
  const current = sessionStore.getState();
  expect({ sidecar: current.sidecar, undo: current.undo, redo: current.redo }).toStrictEqual(before);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
  expect(io.print).not.toHaveBeenCalled();
});

it('compares against the last chosen paper, never the pinned A or the opening document', async () => {
  await press(control('trigger'));
  await tool(t('filmTrials.comparePapersLockFilm'));
  await press(control(`paper-${alternate}`));
  await tool(t('filmTrials.compareFilms'));
  expect(paperNotice()).toBe('');
  await tool(t('filmTrials.next'));
  await press(control(`stock-${triX}`));
  expect(paperNotice()).toBe(t('filmTrials.paperChanged', { original: 'Kodak 2393', replacement: 'Ilford Multigrade IV RC' }));
  await tool(t('filmTrials.comparePapersLockFilm'));
  expect(paperNotice()).toBe('');
  await press(control('paper-warm'));
  await tool(t('filmTrials.compareFilms'));
  checkPreview(0, portra, paper, 0.25);
  checkPreview(1, triX, 'warm', 0.25);
  expect(paperNotice()).toBe('');
});

it('does not describe a direct scan as a paper change even across colour and monochrome', async () => {
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control('stock-mono-slide'));
  expect(document.querySelectorAll('.trial-compare figcaption')[1]?.textContent).toContain(t('filmTrials.directScan'));
  expect(paperNotice()).toBe('');
});

it('does not attribute leaving a curated look to an incompatible paper', async () => {
  const sidecar = { ...sessionStore.getState().sidecar, curatedLookId: 'builtin:portra-minilab-soft' };
  act(() => sessionStore.setState({ sidecar }));
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control(`stock-${triX}`));
  expect(document.querySelectorAll('.trial-compare figcaption')[1]?.textContent).toContain('Ilford Multigrade IV RC');
  expect(paperNotice()).toBe('');
});

it('does not claim a replacement when no compatible paper is available', async () => {
  const limited = new StockCatalog(catalog.stocks.filter(s => s.stage !== 'printing' || !s.monochrome));
  act(() => sessionStore.setState({ catalog: limited }));
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control(`stock-${triX}`));
  expect(document.querySelectorAll('.trial-compare figcaption')[1]?.textContent).toContain('Tri-X 400 · Kodak 2383');
  expect(paperNotice()).toBe('');
});

async function chooseCombination() {
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control(`stock-${vision}`));
  await tool(t('filmTrials.previous'));
  checkPreview(1, vision, paper, 0.25);
  await tool(t('filmTrials.comparePapersLockFilm'));
  checkPreview(0, portra, paper, 0.25);
  checkPreview(1, vision, paper, 0.25);
  await press(control(`paper-${alternate}`));
  await tool(t('filmTrials.testStripLockMaterials'));
  checkPreview(0, portra, paper, 0.25);
  checkPreview(1, vision, alternate, 0.25);
  await press(control('exposure-0.75'));
  checkPreview(1, vision, alternate, 0.75);
}

it('carries B back across pages and cancels without touching the document, history or storage', async () => {
  const { sidecar, undo, redo } = sessionStore.getState();
  const before = structuredClone({ sidecar, undo, redo });
  await chooseCombination();
  await tool(t('filmTrials.compareFilms'));
  expect(control(`stock-${vision}`).getAttribute('aria-pressed')).toBe('true');
  checkPreview(0, portra, paper, 0.25);
  checkPreview(1, vision, alternate, 0.75);
  await press(control('cancel'));
  expect(io.close.mock.calls.flat().sort()).toEqual(['trial-1', 'trial-2', 'trial-3', 'trial-4']);
  expect(await flushSave()).toBe(true);
  const current = sessionStore.getState();
  expect({ sidecar: current.sidecar, undo: current.undo, redo: current.redo }).toStrictEqual(before);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
  expect(io.print).not.toHaveBeenCalled();
});

it('pins the full recipe as A, even when B changes paper at the same exposure', async () => {
  await chooseCombination();
  await press([...document.querySelectorAll<HTMLButtonElement>('.dialog-actions button')]
    .find(button => button.textContent === t('filmTrials.pinBAsA'))!);
  await tool(t('filmTrials.comparePapersLockFilm'));
  await press(control(`paper-${paper}`));
  await tool(t('filmTrials.testStripLockMaterials'));
  checkPreview(0, vision, alternate, 0.75);
  checkPreview(1, vision, paper, 0.75);
});

it('applies exactly the previewed combination as one step between adjacent slider edits', async () => {
  vi.spyOn(performance, 'now').mockReturnValue(10_000);
  undoBoundary();
  setParams(p => ({ ...p, yFilterShift: 0.65, mFilterShift: -0.35 }));
  await flushSave();
  const before = sessionStore.getState();
  expect(before.undo).toHaveLength(1);
  vi.mocked(platform().sidecarSave).mockClear();
  io.print.mockClear();
  await chooseCombination();
  await tool(t('filmTrials.compareFilms'));
  await press(control('apply'));
  expect(document.querySelector('[data-testid="film-trials-dialog"]')).toBeNull();
  const applied = sessionStore.getState();
  const expected = {
    ...before.sidecar.params, filmStock: vision, printStock: alternate, printBrightnessStops: 0.75,
    filmEdge: { ...before.sidecar.params.filmEdge, edgeText: 'EASTMAN 5203' },
  };
  expect(applied.sidecar.params).toEqual(expected);
  expect(applied.sidecar.adjustments).toEqual(before.sidecar.adjustments);
  expect(applied.undo).toHaveLength(2);
  expect(io.print).toHaveBeenCalledTimes(1);
  expect(await flushSave()).toBe(true);
  const saves = vi.mocked(platform().sidecarSave).mock.calls;
  expect(saves).toHaveLength(1);
  expect(saves[0]![0]).toBe('/mock/A.ARW');
  expect(decodeSidecar(saves[0]![1]).params).toMatchObject({
    filmStock: vision, printStock: alternate, printBrightnessStops: 0.75, yFilterShift: 0.65, mFilterShift: -0.35,
  });
  setParams(p => ({ ...p, printBrightnessStops: 1.25 }));
  expect(sessionStore.getState().undo).toHaveLength(3);
  undo();
  expect(sessionStore.getState().sidecar.params).toEqual(expected);
  undo();
  expect(sessionStore.getState().sidecar.params).toEqual(before.sidecar.params);
  expect(sessionStore.getState().undo).toHaveLength(1);
});

it('does not apply a trial over an intervening edit on the same photo', async () => {
  await chooseCombination();
  const { sidecar } = sessionStore.getState();
  const newer = { ...sidecar, params: { ...sidecar.params, printBrightnessStops: 1.5 } };
  act(() => sessionStore.setState({ sidecar: newer }));
  await press(control('apply'));
  expect(document.querySelector('[role="alert"]')?.textContent).toBe(t('filmTrials.thePhotographOrLockedMaterialChangedReopen'));
  expect(sessionStore.getState().sidecar).toBe(newer);
  expect(sessionStore.getState().undo).toHaveLength(0);
  await flushSave();
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it.each(['opening', 'comparing'])('keeps the unsaved trial read-only on conflict while %s', async when => {
  const before = sessionStore.getState();
  if (when === 'opening') act(() => sessionStore.setState({ externalEditConflict: true }));
  await press(control('trigger'));
  await tool(t('filmTrials.testStripLockMaterials'));
  await press(control('exposure-0.75'));
  checkPreview(0, portra, paper, 0.25);
  checkPreview(1, portra, paper, 0.75);
  if (when === 'comparing') {
    expect(control('apply').disabled).toBe(false);
    act(() => sessionStore.setState({ externalEditConflict: true }));
  }
  expect(control('apply').disabled).toBe(true);
  expect(document.querySelector('[role="alert"]')?.textContent).toContain(t('filmTrials.conflictDraft'));
  await press(control('cancel'));
  await press(control('trigger'));
  expect(control('apply').disabled).toBe(true);
  expect(document.querySelector('[role="alert"]')?.textContent).toContain(t('filmTrials.conflictDraft'));
  await press(control('cancel'));
  const after = sessionStore.getState();
  expect(after.sidecar).toBe(before.sidecar);
  expect(after.undo).toBe(before.undo);
  expect(after.redo).toBe(before.redo);
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it('keeps the latest receipt when the opening draft finishes saving during a paper trial', async () => {
  await press(control('trigger'));
  await tool(t('filmTrials.comparePapersLockFilm'));
  await press(control(`paper-${alternate}`));
  const { sidecar } = sessionStore.getState();
  const receipt = { base: 'newer-save' };
  act(() => sessionStore.setState({ sidecar: { ...sidecar, raw: { ...sidecar.raw, _spkRevision: receipt } } }));
  await press(control('apply'));
  const current = sessionStore.getState();
  expect(current.sidecar.params.printStock).toBe(alternate);
  expect(current.sidecar.raw._spkRevision).toEqual(receipt);
  expect(current.undo).toHaveLength(1);
  await flushSave();
  expect(platform().sidecarSave).toHaveBeenCalledWith('/mock/A.ARW', expect.objectContaining({ _spkRevision: receipt }));
});

it.each(['bypass', 'scan'])('can adopt a negative from a writable %s and undo the transition once', async mode => {
  const source = sessionStore.getState().sidecar;
  const sidecar = { ...source, noFilm: mode === 'bypass', params: { ...source.params, scanFilm: mode === 'scan' } };
  act(() => sessionStore.setState({ sidecar }));
  await press(control('trigger'));
  await press(control('stock-film-2'));
  await press(control('apply'));
  const adopted = sessionStore.getState();
  expect(adopted.sidecar.noFilm).toBe(false);
  expect(adopted.sidecar.params).toMatchObject({ filmStock: 'film-2', scanFilm: false });
  expect(adopted.undo).toHaveLength(1);
  await act(async () => undo());
  expect(sessionStore.getState().sidecar.noFilm).toBe(sidecar.noFilm);
  expect(sessionStore.getState().sidecar.params).toEqual(sidecar.params);
});

it('keeps a future schema read-only when picking a film from a bypassed photo', async () => {
  const sidecar = { ...sessionStore.getState().sidecar, noFilm: true, futureSchemaVersion: 999 };
  act(() => sessionStore.setState({ sidecar }));
  await press(control('trigger'));
  await press(control('stock-film-2'));
  checkPreview(1, 'film-2', paper, 0.25);
  await press(control('apply'));
  expect(document.querySelector('[role="alert"]')).not.toBeNull();
  expect(sessionStore.getState().sidecar).toBe(sidecar);
  expect(sessionStore.getState().undo).toHaveLength(0);
  expect(sessionStore.getState().redo).toHaveLength(0);
  expect(io.print).not.toHaveBeenCalled();
  await flushSave();
  expect(platform().sidecarSave).not.toHaveBeenCalled();
});

it.each([false, true])('respects pair recipe writability without changing either hole (future %s)', async future => {
  const pair = { ...newPair('/mock'), left: newHole('/mock/A.ARW'), right: newHole('/mock/B.ARW') };
  const info = { width: 600, height: 400, available: true, metadata: {} };
  const sidecar = { ...sessionStore.getState().sidecar, futureSchemaVersion: future ? 999 : undefined };
  act(() => sessionStore.setState({ selection: '/mock/test.spektrapair', pair, sidecar, pairInfo: { left: info, right: info } }));
  const save = vi.spyOn(platform(), 'pairSave').mockResolvedValue(undefined);
  await press(control('trigger'));
  await tool(t('filmTrials.comparePapersLockFilm'));
  await press(control(`paper-${alternate}`));
  checkPreview(1, portra, alternate, 0.25);
  await press(control('apply'));
  const current = sessionStore.getState();
  expect(current.pair?.left).toEqual(pair.left);
  expect(current.pair?.right).toEqual(pair.right);
  expect(current.sidecar.params.printStock).toBe(future ? paper : alternate);
  expect(current.undo).toHaveLength(future ? 0 : 1);
  await flushSave();
  if (future) {
    expect(document.querySelector('[role="alert"]')).not.toBeNull();
    expect(save).not.toHaveBeenCalled();
    expect(platform().sidecarSave).not.toHaveBeenCalled();
  }
});

it('keeps a future schema document read-only even if the trial renders', async () => {
  const sidecar = { ...sessionStore.getState().sidecar, futureSchemaVersion: 999 };
  act(() => sessionStore.setState({ sidecar }));
  await chooseCombination();
  await press(control('apply'));
  expect(document.querySelector('[role="alert"]')).not.toBeNull();
  expect(sessionStore.getState().sidecar).toBe(sidecar);
  expect(sessionStore.getState().undo).toHaveLength(0);
  expect(io.print).not.toHaveBeenCalled();
});

it('does not offer locked paper or exposure for a slide candidate', async () => {
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control('stock-slide'));
  const controls = [...document.querySelectorAll<HTMLButtonElement>('.trial-tools button')];
  for (const label of [t('filmTrials.comparePapersLockFilm'), t('filmTrials.testStripLockMaterials')]) {
    expect(controls.find(button => button.textContent === label)?.disabled).toBe(true);
  }
  await press(control(`stock-${vision}`));
  await tool(t('filmTrials.comparePapersLockFilm'));
  checkPreview(1, vision, paper, 0.25);
});
