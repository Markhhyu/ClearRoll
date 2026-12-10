// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { SessionState } from '../state/session';
import type { SettingsStore } from '../state/settings';
import type * as SettingsModule from '../state/settings';
import stockData from '../../../modern_UI/Spektrafilm/Spektrafilm/Resources/StockCatalog.json';
import { StockCatalog } from '@shared/stocks';
import { newSidecar } from '@shared/sidecar';
import { featureGate } from '@shared/params';
import { CLIPBOARD_GROUPS } from '@shared/clipboard';

const fake = vi.hoisted(() => ({
  selectFilm: vi.fn(), selectPaper: vi.fn(), setParams: vi.fn(), toggleNoFilm: vi.fn(), setSetting: vi.fn(),
  setBorder: vi.fn(), setInstant: vi.fn(),
}));
vi.mock('../state/session', async () => {
  const { createStore } = await import('zustand/vanilla');
  const { useStore } = await import('zustand');
  const { instantAppearanceFor, SETTINGS_DEFAULT } = await vi.importActual<typeof SettingsModule>('../state/settings');
  const sessionStore = createStore<SessionState>(() => ({} as SessionState));
  return { sessionStore, useSession: <T,>(selector: (s: SessionState) => T) => useStore(sessionStore, selector),
    useFrameInstant: () => instantAppearanceFor(useStore(sessionStore, (s) => s.sidecar.instant), SETTINGS_DEFAULT),
    resetFilmStock: vi.fn(),
    selectFilmStock: fake.selectFilm, selectPrintStock: fake.selectPaper, setParams: fake.setParams,
    toggleNoFilm: fake.toggleNoFilm,
    setEnlarger: fake.setParams, resetEnlarger: vi.fn(), enlargerParams: (s: SessionState) => s.sidecar.params,
    canMakePair: () => false, makePair: vi.fn(),
    copySettings: vi.fn(), pasteSettings: vi.fn(), setGeometry: vi.fn(), setPages: vi.fn(), syncSettings: vi.fn(),
    zoomToFit: vi.fn(), setView: vi.fn(), setTool: vi.fn(), changeFilmBody: vi.fn(), advanceFilm: vi.fn(), flipFilmGate: vi.fn(),
    requestAutoLevel: vi.fn(), setFrameBorder: fake.setBorder, setFrameInstant: fake.setInstant,
  };
});
vi.mock('../state/settings', () => {
  const state = {
    collapsedSections: {}, rightCollapsed: false, parametersTab: 'preDev', instantPaper: 'auto',
    set: fake.setSetting, toggleSection: vi.fn(),
  } as unknown as SettingsStore;
  return { settingsStore: { getState: () => state }, useSettings: <T,>(selector: (s: SettingsStore) => T) => selector(state) };
});
vi.mock('../canvas/output', () => ({ useOutput: () => null }));
vi.mock('./PairSection', () => ({ PairSection: () => null }));
vi.mock('./FilmTrials', () => ({ FilmTrials: () => null }));
vi.mock('../export/CollageDialog', () => ({
  CollageDialog: ({ frames, onClose }: { frames: string[]; onClose: () => void }) => (
    <div data-testid="collage-dialog" data-frames={frames.length}><button onClick={onClose}>close</button></div>
  ),
}));
import { sessionStore } from '../state/session';
import { setLanguage } from '../i18n';
import { LeftRail } from './LeftRail';

let root: Root;
let div: HTMLDivElement;
async function mount() {
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => { root.render(<LeftRail />); });
}
async function click(el: Element | null) {
  if (!el) throw new Error('element is missing');
  await act(async () => { el.dispatchEvent(new MouseEvent('click', { bubbles: true })); });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  const sidecar = structuredClone(newSidecar());
  sidecar.params.filmStock = 'polaroid_600';
  sessionStore.setState({
    sidecar,
    catalog: new StockCatalog(stockData.stocks),
    gate: featureGate(['digital_intermediate', 'scene_latitude_mapping', 'contrast_mask', 'overscan', 'date_imprint']),
    hello: { frame_options: ['instant-card', 'instant-paper'] } as never,
    picked: [], selection: '/roll/a.ARW', pair: null, batchExporting: false, clipboard: null, clipboardGroups: [...CLIPBOARD_GROUPS],
    nativeSize: null, view: { fit: true, zoom: 1, cx: 0.5, cy: 0.5 }, canvasPx: { width: 1, height: 1 },
  });
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  div?.remove();
  vi.unstubAllGlobals();
});

it('opens an instant stock on its own tab, with the instant list only', async () => {
  await mount();
  expect(div.querySelector('[data-testid=film-tab-instant]')!.getAttribute('aria-selected')).toBe('true');
  const list = div.querySelector('[data-testid=instant-film-list]')!;
  expect(list.textContent).toContain('Polaroid 600');
  expect(list.textContent).toContain('Fujifilm Instax mini');
  expect(div.querySelector('[data-testid=film-list]')).toBeNull();
  expect(div.querySelector('[data-testid=instant-paper-picker]')).not.toBeNull();
  expect(div.querySelector('[data-paper=auto]')!.getAttribute('aria-selected')).toBe('true');
});

it('switches the border group and chooses a paper border', async () => {
  await mount();
  const colour = [...div.querySelectorAll('.paper-groups .chip')].find((el) => el.textContent === 'Colour');
  await click(colour ?? null);
  const black = div.querySelector('[data-paper=black]');
  expect(black).not.toBeNull();
  await click(black);
  expect(fake.setBorder).toHaveBeenCalledWith('black');
});

it('lets the foot choose its fields and a custom template', async () => {
  await mount();
  const film = div.querySelector('[data-testid=tab-instant-caption-film]');
  expect(film?.getAttribute('aria-pressed')).toBe('true');
  await click(film);
  expect(fake.setInstant).toHaveBeenCalledWith({ captionFields: { film: false } }, '/roll/a.ARW');
  const textarea = div.querySelector('[data-testid=tab-instant-caption-text]') as HTMLTextAreaElement;
  const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!;
  await act(async () => {
    setValue.call(textarea, '{date}\n中文备注');
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
  });
  expect(fake.setInstant).toHaveBeenCalledWith({ captionText: '{date}\n中文备注' }, '/roll/a.ARW');
  expect(div.querySelector('[data-testid=tab-instant-caption-preview]')).not.toBeNull();
});

it('enables the collage from the instant tab once two frames are picked', async () => {
  await mount();
  const button = () => div.querySelector('[data-testid=open-instant-collage]') as HTMLButtonElement;
  expect(button().disabled).toBe(true);
  await act(async () => { sessionStore.setState({ picked: ['/roll/a.ARW', '/roll/b.ARW'] }); });
  expect(button().disabled).toBe(false);
  await click(button());
  expect(div.querySelector('[data-testid=collage-dialog]')?.getAttribute('data-frames')).toBe('2');
});

it('keeps Polaroid out of the film tab and switches back to film', async () => {
  await mount();
  await click(div.querySelector('[data-testid=film-tab-film]'));
  expect(div.querySelector('[data-testid=film-list]')).not.toBeNull();
  expect(div.querySelector('[data-testid=instant-film-list]')).toBeNull();
  expect(div.querySelector('[data-testid=film-list] [data-stock=polaroid_600]')).toBeNull();
});
