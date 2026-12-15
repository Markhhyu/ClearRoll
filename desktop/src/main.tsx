// main.tsx — boot: theme, language, interface scale, keys, menu, session.

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/theme.css';
import { setLanguage } from './i18n';
import { settingsStore } from './state/settings';
import { themeColorScheme, type ThemeId } from '@shared/theme';
import { boot, prepareWindowClose, setPreviewLibraryVisible, sessionStore } from './state/session';
import { frameImages } from './state/frames';
import { platform } from './platform';
import { bootLibrary, libraryStore, refreshAgentProjects } from './state/library';
import { bootPresets } from './state/presets';
import { bootPackBorders } from './state/borders';
import { EditorWindow } from './windows/EditorWindow';
import { ErrorBoundary } from './windows/ErrorBoundary';
import { installGlobalErrorCapture } from './state/telemetry';
import { installKeys, webviewOwnsMenuKeys } from './windows/keys';
import { MENU_CHORDS, installMenu, refreshRecentMenu } from './windows/menus';
import { inTauri } from './host/transport';
import { useSettings } from './state/settings';
import { installHostPort } from './ports/host';
import { installExportHostPort } from './ports/exportHost';
import { installFrameCachePort } from './ports/frameCache';
import { installPoolPort } from './ports/pool';
import { installSettingsPort } from './ports/settings';
import { installCatalogPort } from './ports/catalog';
import { installPackPort } from './ports/packs';
import { createTauriHostPort } from './adapters/host/tauriHostPort';
import { createTauriExportHostPort } from './adapters/host/tauriExportHostPort';
import { createTauriFrameCachePort } from './adapters/frameCache/tauriFrameCache';
import { createTauriPoolPort } from './adapters/pool/tauriPool';
import { createTauriSettingsPort } from './adapters/settings/tauriSettings';
import { createSqliteCatalogPort } from './adapters/catalog/sqliteCatalog';
import { createTauriPackPort } from './adapters/packs/tauriPacks';

// The composition root: the one place that knows which adapter is in use.
installHostPort(createTauriHostPort());
installExportHostPort(createTauriExportHostPort());
installFrameCachePort(createTauriFrameCachePort());
installPoolPort(createTauriPoolPort());
installSettingsPort(createTauriSettingsPort());
installCatalogPort(createSqliteCatalogPort());
installPackPort(createTauriPackPort());

installGlobalErrorCapture((msg) => platform().log('error', msg));

let lastWindowTheme: ThemeId | null = null;

function syncWindowTheme(theme: ThemeId) {
  if (!inTauri() || lastWindowTheme === theme) return;
  lastWindowTheme = theme;
  const scheme = themeColorScheme(theme);
  void import('@tauri-apps/api/window')
    .then(({ getCurrentWindow }) => getCurrentWindow().setTheme(scheme))
    .catch(() => {});
}

function applySettings() {
  const s = settingsStore.getState();
  setLanguage(s.language);
  document.documentElement.dataset.theme = s.theme;
  document.documentElement.dataset.canvasSurround = s.canvasSurround;
  document.documentElement.style.colorScheme = themeColorScheme(s.theme);
  document.documentElement.style.setProperty('--ui-scale', String(s.interfaceScale / 100));
  document.documentElement.style.setProperty('--left-width', `${s.leftWidth}px`);
  document.documentElement.style.setProperty('--right-width', `${s.rightWidth}px`);
  syncWindowTheme(s.theme);
}
applySettings();

// The native menu is built once per language; a change to the recent-folder
// list only swaps the entries under File › Open Recent. Both are queued in
// menus.ts, so they apply in the order they happened.
let lastLanguage = settingsStore.getState().language;
let lastRecent = settingsStore.getState().recentFolders;
settingsStore.subscribe((s) => {
  applySettings();
  if (!inTauri()) return;
  if (s.language !== lastLanguage) {
    lastLanguage = s.language;
    lastRecent = s.recentFolders;
    void installMenu();
  } else if (s.recentFolders !== lastRecent) {
    lastRecent = s.recentFolders;
    void refreshRecentMenu();
  }
});

installKeys(inTauri() && !webviewOwnsMenuKeys() ? MENU_CHORDS : new Set());
if (inTauri()) void installMenu();

// All ways into the Library (tab, native menu, import and keyboard) share
// the same visibility state; keep the editor's selection independent of it.
setPreviewLibraryVisible(libraryStore.getState().open);
libraryStore.subscribe((state, previous) => {
  if (state.open !== previous.open) setPreviewLibraryVisible(state.open);
});

// The webview's own context menu (Reload / Inspect) is not the app's.
if (import.meta.env.PROD) window.addEventListener('contextmenu', (e) => e.preventDefault());

function App() {
  // Re-render everything on a language change: strings are looked up at render.
  useSettings((s) => s.language);
  return (
    <ErrorBoundary>
      <EditorWindow />
    </ErrorBoundary>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

async function bootEditor() {
  if (inTauri()) {
    const { getCurrentWindow } = await import('@tauri-apps/api/window');
    let checkingClose = false;
    await getCurrentWindow().onCloseRequested(async (event) => {
      if (checkingClose) {
        event.preventDefault();
        return;
      }
      checkingClose = true;
      try {
        if (!await prepareWindowClose()) event.preventDefault();
      } catch (error) {
        event.preventDefault();
        platform().log('error', String(error));
      } finally {
        checkingClose = false;
      }
    });
  }
  await boot();
}
void bootEditor().catch((error) => platform().log('error', String(error)));
void bootLibrary();
if (inTauri()) void import('./app/desktopControl').then(m => m.startDesktopControl());
const refreshProjects = () => {
  if (!sessionStore.getState().batchExporting) void refreshAgentProjects().catch(() => { /* retry on next poll */ });
};
window.addEventListener('focus', refreshProjects);
window.setInterval(refreshProjects, 2500);
  void bootPresets();
  void bootPackBorders();

// The Vite layout harness reads the stores synchronously after a navigation;
// set that global before any await. A packaged launch exposes nothing here.
if (!inTauri()) {
  (window as unknown as Record<string, unknown>).__spk = { sessionStore, settingsStore, frameImages };
}

// Opt-in automation bridge. It is a separate chunk: a packaged launch must not
// download or evaluate it unless CLEARROLL_TEST_BRIDGE=1.
async function bootTestBridge() {
  try {
    const cfg = await platform().testBridgeConfig();
    if (!cfg.enabled) return;
    if (inTauri()) {
      (window as unknown as Record<string, unknown>).__spk = { sessionStore, settingsStore, frameImages };
    }
    const { initTestBridge } = await import('./app/testBridge');
    await initTestBridge();
  } catch (error) {
    platform().log('warn', `test bridge: ${String(error)}`);
  }
}
void bootTestBridge();
