// @vitest-environment jsdom
// Characterize the current sheet before changing its mode transitions.
// See docs/STAGE1-COUNTEREXAMPLES.md for the intended continuity checks.
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type * as Exporter from '../../src/export/exporter';
import { t } from '../../src/i18n';
import { platform } from '../../src/platform';
import { flushSave, sessionStore } from '../../src/state/session';
import { FilmTrials } from '../../src/panels/FilmTrials';

const io = vi.hoisted(() => ({
  open: vi.fn(),
  close: vi.fn(async (_session: string) => {}),
  proof: vi.fn(async (_recipe: unknown, _frame: Exporter.FrameToExport) => ({
    width: 1, height: 1, data: new Uint8Array(4), colorSpace: 'sRGB',
  })),
}));

vi.mock('../../src/ports/host', () => ({ hostPort: () => io }));
vi.mock('../../src/image/colorSpace', () => ({ paintOutput: vi.fn() }));
vi.mock('../../src/export/exporter', async importOriginal => ({
  ...await importOriginal<typeof Exporter>(),
  renderProof: io.proof,
}));

const portra = 'kodak_portra_400';
const vision = 'kodak_vision3_50d';
const paper = 'kodak_2383';
const alternate = 'kodak_2393';
const catalog = new StockCatalog([
  ...[portra, 'film-2', 'film-3', 'film-4', vision].map(id => ({
    id, name: id, stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: false,
  })),
  ...[paper, alternate].map(id => ({ id, name: id, stage: 'printing', use: 'cine', hasPreviewLUT: false })),
]);

let container: HTMLElement;
let root: Root;

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.clearAllMocks();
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

// The sheet also prefetches unselected tiles. Check the actual B selection
// and its caption before reading the captured frame in this mode.
function checkB(id: string, caption: string, film: string, print: string, stops: number) {
  expect(control(id).getAttribute('aria-pressed')).toBe('true');
  expect(control('apply').disabled).toBe(false);
  expect(document.querySelectorAll('.trial-compare figcaption')[1]?.textContent).toBe(`B · ${caption}`);
  const session = `trial-${io.open.mock.calls.length}`;
  const frames = io.proof.mock.calls.map(([, frame]) => frame).filter(frame => frame.session === session);
  expect(frames).toContainEqual(expect.objectContaining({
    path: '/mock/A.ARW',
    params: expect.objectContaining({ filmStock: film, printStock: print, printBrightnessStops: stops }),
  }));
}

it('baseline: paging keeps B, but switching modes starts from the opening recipe', async () => {
  const save = vi.spyOn(platform(), 'sidecarSave').mockResolvedValue('unexpected save');
  const { sidecar, undo, redo } = sessionStore.getState();
  const before = structuredClone({ sidecar, undo, redo });
  await press(control('trigger'));
  await tool(t('filmTrials.next'));
  await press(control(`stock-${vision}`));
  checkB(`stock-${vision}`, `${vision} · ${paper}`, vision, paper, 0.25);
  await tool(t('filmTrials.previous'));
  expect(document.querySelectorAll('.trial-compare figcaption')[1]?.textContent).toBe(`B · ${vision} · ${paper}`);

  await tool(t('filmTrials.comparePapersLockFilm'));
  await press(control(`paper-${alternate}`));
  checkB(`paper-${alternate}`, `${portra} · ${alternate}`, portra, alternate, 0.25);
  await tool(t('filmTrials.testStripLockMaterials'));
  await press(control('exposure-0.75'));
  checkB('exposure-0.75', `${paper} · +0.75 EV`, portra, paper, 0.75);
  await tool(t('filmTrials.compareFilms'));
  checkB(`stock-${portra}`, `${portra} · ${paper}`, portra, paper, 0.25);

  await press(control('cancel'));
  expect(document.querySelector('[data-testid="film-trials-dialog"]')).toBeNull();
  expect(io.close.mock.calls.flat().sort()).toEqual(['trial-1', 'trial-2', 'trial-3', 'trial-4']);
  expect(await flushSave()).toBe(true);
  const current = sessionStore.getState();
  expect(current).toMatchObject({ engineSession: 'editor', selection: '/mock/A.ARW' });
  expect({ sidecar: current.sidecar, undo: current.undo, redo: current.redo }).toStrictEqual(before);
  expect(save).not.toHaveBeenCalled();
});
