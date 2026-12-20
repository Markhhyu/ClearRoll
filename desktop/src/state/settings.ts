// settings.ts — the app's own preferences (the macOS `UserDefaults` `ui2.*`).
//
// Per-viewer conveniences live in the webview's localStorage, which Tauri
// keeps in the app's data directory. The store takes its `Storage` as an
// argument (AGENTS.md trap 24): tests inject a throwaway one and never read
// the shared store.

import { createStore, type StoreApi } from 'zustand/vanilla';
import { useStore } from 'zustand';
import type { LanguageSetting } from '../i18n';
import type { SideUnit } from '@shared/params';
import type { PreviewGamut } from '@shared/displayImage';
import { settingsPort } from '../ports/settings';
import { RENDER_PREFERENCES_DEFAULT, renderPreferences } from '@shared/renderPreferences';
import { NEW_PHOTO_DEFAULTS, type NewPhotoDefaults } from '@shared/newPhotoDefaults';
import { DEFAULT_INSTANT_PAPER, INSTANT_DATE_STYLES, INSTANT_PAPER_STYLES, type InstantDateStyle } from '@shared/instantFrame';
import {
  DEFAULT_CANVAS_SURROUND,
  DEFAULT_THEME,
  isCanvasSurround,
  isThemeId,
  type CanvasSurround,
  type ThemeId,
} from '@shared/theme';
import type { AiEpPreference } from '@shared/protocol';
import type { InstantOverrides } from '@shared/sidecar';

export const AI_EP_PREFERENCES: readonly AiEpPreference[] = ['auto', 'dml', 'cuda', 'tensorrt', 'openvino', 'cpu'];
export const AI_IDLE_TIMEOUT_OPTIONS: readonly number[] = [0, 30, 60, 120, 300, 600];

export type InterfaceScale = 100 | 115 | 130;
export type ParametersTab = 'preDev' | 'film' | 'postDev' | 'masks';
const PARAMETERS_TABS: readonly ParametersTab[] = ['preDev', 'film', 'postDev', 'masks'];
export const INTERFACE_SCALES: InterfaceScale[] = [100, 115, 130];
export const PREVIEW_EDGES = [3840, 2560, 1920, 1080] as const;
// Declared before loadSettings runs for the module's own store below: a
// reference to a const not yet initialised throws, and loadSettings's catch
// would then hand every setting back at its default.
export const RECENT_FOLDERS_MAX = 8;
export const LIBRARY_THUMB_SIZE = { min: 96, max: 512, step: 4 } as const;
export const PANEL_WIDTHS = { leftWidth: [232, 254, 380], rightWidth: [280, 288, 364] } as const;
export function boundedPanelWidth(key: keyof typeof PANEL_WIDTHS, width: number): number {
  const [lo, normal, hi] = PANEL_WIDTHS[key];
  return Number.isFinite(width) ? Math.max(lo, Math.min(hi, width)) : normal;
}

export interface Settings extends NewPhotoDefaults {
  language: LanguageSetting;
  checkUpdatesOnStartup: boolean;
  skippedUpdateVersion: string;
  theme: ThemeId;
  canvasSurround: CanvasSurround;
  interfaceScale: InterfaceScale;
  previewLongEdge: number;
  previewGamut: PreviewGamut;
  /** Preferred only in builds with the experimental HDR path. */
  hdrPreview: boolean;
  sideUnit: SideUnit;
  decoupleEffects: boolean;
  recalculateEffectsAfterCrop: boolean;
  diBlueCompensation: boolean;
  parametersTab: ParametersTab;
  railSoloMode: boolean;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  filmstripCollapsed: boolean;
  leftWidth: number;
  rightWidth: number;
  /** Background host processes a batch may use. 0/1 keeps the interactive
   * host only, which is what a machine with little free VRAM wants. */
  renderPoolWorkers: number;
  /** Admission budget for tracked device buffers and native render-host RSS estimates. */
  renderGpuBudgetGiB: number;
  renderHostBudgetGiB: number;
  /** Library grid thumbnail size in CSS pixels (before interface scale). */
  libraryThumbSize: number;
  libraryNavigationCollapsed: boolean;
  libraryInfoCollapsed: boolean;
  /** Whether the output histogram is expanded above the Parameters header. */
  histogramVisible: boolean;
  /** Draw the instant-print card around a Polaroid/Instax picture on the canvas. */
  instantCardVisible: boolean;
  /** Write the date / film / exposure on the card's foot. */
  instantCaption: boolean;
  /** Which parts the automatic foot includes. */
  instantCaptionDate: boolean;
  instantCaptionFilm: boolean;
  instantCaptionShutter: boolean;
  instantCaptionAperture: boolean;
  instantCaptionIso: boolean;
  /** `2026 11 28`, `2026-11-28` or `2026.11.28`. */
  instantCaptionDateStyle: InstantDateStyle;
  /** A custom foot line; empty keeps the automatic date + film + exposure. */
  instantCaptionText: string;
  /** How far an instant print has developed: 0 = blank paper, 1 = finished. */
  instantDevelopment: number;
  /** Surface sheen on the instant card, 0..1. */
  instantGloss: number;
  /** The instant card's paper border (`auto` = the stock's own paper). */
  instantPaper: string;
  /** Bumped by "develop again"; the canvas animates 0 -> 1 on a change. */
  instantDevelopmentRun: number;
  filmEdgeBodySeed: number;
  collapsedSections: Record<string, boolean>;
  lastFolder: string | null;
  /** The library's last scope: `''` (unset), `all`, `folder:<path>`,
   *  `collection:<id>` or `smart:<id>`. Boot resolves it against the catalogue. */
  libraryScope: string;
  /** Folders opened most recently, newest first (File › Open Recent). */
  recentFolders: string[];
  settingsPage: 'general' | 'rendering' | 'memory' | 'diagnostics' | 'agents' | 'packs';
  aiEpPreference: AiEpPreference;
  aiIdleTimeoutSecs: number;
  aiSmartCliPath: string;
  aiSmartModelPath: string;
}

export const SETTINGS_DEFAULT: Settings = {
  ...NEW_PHOTO_DEFAULTS,
  language: 'system',
  checkUpdatesOnStartup: true,
  skippedUpdateVersion: '',
  theme: DEFAULT_THEME,
  canvasSurround: DEFAULT_CANVAS_SURROUND,
  interfaceScale: 115,
  previewLongEdge: 2560,
  previewGamut: 'auto',
  hdrPreview: true,
  sideUnit: 'mm',
  decoupleEffects: false,
  ...RENDER_PREFERENCES_DEFAULT,
  parametersTab: 'postDev',
  railSoloMode: false,
  leftCollapsed: false,
  rightCollapsed: false,
  filmstripCollapsed: false,
  leftWidth: 254,
  rightWidth: 288,
  renderPoolWorkers: 2,
  renderGpuBudgetGiB: 4,
  renderHostBudgetGiB: 6,
  libraryThumbSize: 156,
  libraryNavigationCollapsed: false,
  libraryInfoCollapsed: false,
  histogramVisible: true,
  instantCardVisible: true,
  instantCaption: true,
  instantCaptionDate: true,
  instantCaptionFilm: true,
  instantCaptionShutter: true,
  instantCaptionAperture: true,
  instantCaptionIso: true,
  instantCaptionDateStyle: 'space',
  instantCaptionText: '',
  instantDevelopment: 1,
  instantGloss: 0.35,
  instantPaper: DEFAULT_INSTANT_PAPER,
  instantDevelopmentRun: 0,
  filmEdgeBodySeed: 0,
  collapsedSections: {},
  lastFolder: null,
  libraryScope: '',
  recentFolders: [],
  settingsPage: 'general',
  aiEpPreference: 'auto',
  aiIdleTimeoutSecs: 120,
  aiSmartCliPath: '',
  aiSmartModelPath: '',
};

const KEY = 'ui2.settings';

/** Saved photo overrides take precedence over the app's legacy instant defaults. */
export function instantAppearanceFor(instant: InstantOverrides | undefined, settings: Settings) {
  return {
    cardVisible: instant?.cardVisible ?? settings.instantCardVisible ?? SETTINGS_DEFAULT.instantCardVisible,
    captionEnabled: instant?.captionEnabled ?? settings.instantCaption ?? SETTINGS_DEFAULT.instantCaption,
    captionText: instant?.captionText ?? settings.instantCaptionText ?? SETTINGS_DEFAULT.instantCaptionText,
    captionFields: {
      date: instant?.captionFields?.date ?? settings.instantCaptionDate ?? SETTINGS_DEFAULT.instantCaptionDate,
      film: instant?.captionFields?.film ?? settings.instantCaptionFilm ?? SETTINGS_DEFAULT.instantCaptionFilm,
      shutter: instant?.captionFields?.shutter ?? settings.instantCaptionShutter ?? SETTINGS_DEFAULT.instantCaptionShutter,
      aperture: instant?.captionFields?.aperture ?? settings.instantCaptionAperture ?? SETTINGS_DEFAULT.instantCaptionAperture,
      iso: instant?.captionFields?.iso ?? settings.instantCaptionIso ?? SETTINGS_DEFAULT.instantCaptionIso,
      dateStyle: instant?.captionFields?.dateStyle ?? settings.instantCaptionDateStyle ?? SETTINGS_DEFAULT.instantCaptionDateStyle,
    },
    development: instant?.development ?? settings.instantDevelopment ?? SETTINGS_DEFAULT.instantDevelopment,
    gloss: instant?.gloss ?? settings.instantGloss ?? SETTINGS_DEFAULT.instantGloss,
  };
}

export function loadSettings(storage: Pick<Storage, 'getItem'> | null): Settings {
  try {
    const raw = storage?.getItem(KEY);
    if (!raw) return SETTINGS_DEFAULT;
    const o = JSON.parse(raw) as Partial<Settings>;
    const out = { ...SETTINGS_DEFAULT } as Record<string, unknown>;
    for (const k of Object.keys(SETTINGS_DEFAULT) as (keyof Settings)[]) {
      const v = o[k];
      const d = SETTINGS_DEFAULT[k];
      if (v !== undefined && (typeof v === typeof d || d === null)) out[k] = v;
    }
    const s = out as unknown as Settings;
    if (!isThemeId(s.theme)) s.theme = DEFAULT_THEME;
    if (!isCanvasSurround(s.canvasSurround)) s.canvasSurround = DEFAULT_CANVAS_SURROUND;
    if (!INTERFACE_SCALES.includes(s.interfaceScale)) s.interfaceScale = SETTINGS_DEFAULT.interfaceScale;
    if (!(PREVIEW_EDGES as readonly number[]).includes(s.previewLongEdge)) s.previewLongEdge = SETTINGS_DEFAULT.previewLongEdge;
    if (!(['auto', 'srgb', 'display-p3'] as const).includes(s.previewGamut)) s.previewGamut = SETTINGS_DEFAULT.previewGamut;
    if (!PARAMETERS_TABS.includes(s.parametersTab)) s.parametersTab = SETTINGS_DEFAULT.parametersTab;
    s.leftWidth = boundedPanelWidth('leftWidth', s.leftWidth);
    s.rightWidth = boundedPanelWidth('rightWidth', s.rightWidth);
    if (!Number.isInteger(s.filmEdgeBodySeed) || s.filmEdgeBodySeed < 0 || s.filmEdgeBodySeed > 2147483647) s.filmEdgeBodySeed = 0;
    if (!Number.isInteger(s.renderPoolWorkers) || s.renderPoolWorkers < 0 || s.renderPoolWorkers > 4) s.renderPoolWorkers = SETTINGS_DEFAULT.renderPoolWorkers;
    if (!Number.isInteger(s.renderGpuBudgetGiB) || s.renderGpuBudgetGiB < 2 || s.renderGpuBudgetGiB > 16) s.renderGpuBudgetGiB = SETTINGS_DEFAULT.renderGpuBudgetGiB;
    if (!Number.isInteger(s.renderHostBudgetGiB) || s.renderHostBudgetGiB < 2 || s.renderHostBudgetGiB > 32) s.renderHostBudgetGiB = SETTINGS_DEFAULT.renderHostBudgetGiB;
    if (!Number.isFinite(s.instantDevelopment) || s.instantDevelopment < 0 || s.instantDevelopment > 1)
      s.instantDevelopment = SETTINGS_DEFAULT.instantDevelopment;
    if (!Number.isFinite(s.instantGloss) || s.instantGloss < 0 || s.instantGloss > 1)
      s.instantGloss = SETTINGS_DEFAULT.instantGloss;
    if (!INSTANT_PAPER_STYLES.some((style) => style.id === s.instantPaper)) s.instantPaper = DEFAULT_INSTANT_PAPER;
    if (!INSTANT_DATE_STYLES.some((style) => style.id === s.instantCaptionDateStyle)) s.instantCaptionDateStyle = 'space';
    if (typeof s.instantCaptionText !== 'string') s.instantCaptionText = '';
    else s.instantCaptionText = s.instantCaptionText.slice(0, 200);
    if (!Number.isInteger(s.instantDevelopmentRun) || s.instantDevelopmentRun < 0) s.instantDevelopmentRun = 0;
    if (!Number.isInteger(s.libraryThumbSize) || s.libraryThumbSize < LIBRARY_THUMB_SIZE.min || s.libraryThumbSize > LIBRARY_THUMB_SIZE.max) s.libraryThumbSize = SETTINGS_DEFAULT.libraryThumbSize;
  if (!['general', 'rendering', 'memory', 'diagnostics', 'agents', 'packs'].includes(s.settingsPage)) s.settingsPage = 'general';
    if (!AI_EP_PREFERENCES.includes(s.aiEpPreference)) s.aiEpPreference = SETTINGS_DEFAULT.aiEpPreference;
    if (!Number.isInteger(s.aiIdleTimeoutSecs) || s.aiIdleTimeoutSecs < 0 || s.aiIdleTimeoutSecs > 86400) {
      s.aiIdleTimeoutSecs = SETTINGS_DEFAULT.aiIdleTimeoutSecs;
    }
    if (typeof s.aiSmartCliPath !== 'string') s.aiSmartCliPath = '';
    if (typeof s.aiSmartModelPath !== 'string') s.aiSmartModelPath = '';
    if (typeof s.libraryScope !== 'string') s.libraryScope = '';
    else s.libraryScope = s.libraryScope.slice(0, 4096);
    s.recentFolders = (Array.isArray(s.recentFolders) ? s.recentFolders : [])
      .filter((p): p is string => typeof p === 'string' && p.length > 0).slice(0, RECENT_FOLDERS_MAX);
    return s;
  } catch {
    return SETTINGS_DEFAULT;
  }
}

export interface SettingsStore extends Settings {
  set<K extends keyof Settings>(key: K, value: Settings[K]): void;
  toggleSection(key: string): void;
  soloSections: Partial<Record<ParametersTab, string | null>>;
  setSoloSection(tab: ParametersTab, section: string | null): void;
}

export function createSettingsStore(storage: Pick<Storage, 'getItem' | 'setItem'> | null): StoreApi<SettingsStore> {
  return createStore<SettingsStore>((set, get) => ({
    ...loadSettings(storage),
    soloSections: {},
    setSoloSection(tab, section) {
      set({ soloSections: { ...get().soloSections, [tab]: section } });
    },
    set(key, value) {
      if (key === 'leftWidth' || key === 'rightWidth') value = boundedPanelWidth(key, value as number) as Settings[typeof key];
      set({ [key]: value } as Partial<SettingsStore>);
      persist(get());
    },
    toggleSection(key) {
      const c = { ...get().collapsedSections };
      c[key] = !c[key];
      set({ collapsedSections: c });
      persist(get());
    },
  }));
  function persist(s: SettingsStore) {
    queueMicrotask(() => {
      try {
        const out: Record<string, unknown> = {};
        for (const k of Object.keys(SETTINGS_DEFAULT)) out[k] = (s as unknown as Record<string, unknown>)[k];
        storage?.setItem(KEY, JSON.stringify(out));
      } catch {
        /* private window, blocked storage: the setting lasts the session */
      }
    });
  }
}

function defaultStorage(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null;
  } catch {
    return null;
  }
}

export const settingsStore = createSettingsStore(defaultStorage());


/** One folder, one entry: slashes and a trailing separator do not make a
 * second one, nor does letter case on a Windows path. */
function sameFolder(a: string, b: string): boolean {
  const key = (p: string) => {
    const n = p.replace(/\\/g, '/').replace(/\/+$/, '');
    return /^([a-z]:|\/\/)/i.test(n) ? n.toLowerCase() : n;
  };
  return key(a) === key(b);
}

/** `recent` with `dir` in front, once, and no more than RECENT_FOLDERS_MAX. */
export function withRecentFolder(recent: readonly string[], dir: string): string[] {
  return [dir, ...recent.filter((p) => !sameFolder(p, dir))].slice(0, RECENT_FOLDERS_MAX);
}

export function rememberFolder(dir: string) {
  const s = settingsStore.getState();
  const next = withRecentFolder(s.recentFolders, dir);
  // Opening the folder already in front again changes nothing, and so
  // nothing downstream (the native menu) needs to hear about it.
  if (next.length === s.recentFolders.length && next.every((p, i) => p === s.recentFolders[i])) return;
  s.set('recentFolders', next);
}

export function forgetRecentFolders() {
  settingsStore.getState().set('recentFolders', []);
}

/** One folder leaves the list (it is no longer there). */
export function forgetRecentFolder(dir: string) {
  const s = settingsStore.getState();
  if (s.recentFolders.some((p) => sameFolder(p, dir))) s.set('recentFolders', s.recentFolders.filter((p) => !sameFolder(p, dir)));
}
// The headless CLI has no WebView localStorage. Mirror only the two switches
// that affect pixels, via an atomic native write independent of batch leases.
// Serialize writes so a slow startup save cannot replace a newer selection.
let renderingSave: Promise<void> = Promise.resolve();
export function syncAgentRenderingPreferences(): Promise<void> {
  if (typeof window === 'undefined' || !('__TAURI_INTERNALS__' in window)) return Promise.resolve();
  const preferences = renderPreferences(settingsStore.getState());
  renderingSave = renderingSave.catch(() => undefined).then(async () => {
    await settingsPort().setAgentRendering(preferences);
  });
  return renderingSave;
}
function mirrorRenderingPreferences() {
  void syncAgentRenderingPreferences().catch(async (error: unknown) => {
    console.error('Could not save shared rendering preferences:', error);
    await settingsPort().showError(`Could not save rendering preferences for command-line tools. Retry changing the setting before using agent export.\n${String(error)}`)
      .catch((dialogError: unknown) => console.error(dialogError));
  });
}
mirrorRenderingPreferences();
settingsStore.subscribe((next, previous) => {
  if (next.recalculateEffectsAfterCrop !== previous.recalculateEffectsAfterCrop || next.diBlueCompensation !== previous.diBlueCompensation)
    mirrorRenderingPreferences();
});
export function useSettings<T>(sel: (s: SettingsStore) => T): T {
  return useStore(settingsStore, sel);
}
