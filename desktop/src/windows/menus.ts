// menus.ts — the native menu bar (`SpektrafilmApp.swift` EditorCommands),
// built in TypeScript so it follows the language switch and calls the store
// directly. Ctrl shortcuts are accelerators (Capture One's mapping, with Ctrl
// for ⌘). Single-key shortcuts are named in the label only — see keys.ts for
// why they must not be accelerators (trap 32).

import { webviewOwnsMenuKeys } from './keys';
import { createAction, createMenu, createSeparator, createSubmenu, type ActionHandle, type MenuEntry, type MenuHandle, type SubmenuHandle } from '../platform/menu';
import { t } from '../i18n';
import { openDialog, openExport, openFilesDialog, restartHost, revealSettings } from './actions';
import {
  setAdjustments,
  makePair,
  openFolder,
  copySettings,
  currentFitZoom,
  pasteSettings,
  redo,
  removeSelectedFrames,
  resetAdjustments,
  resetParams,
  selectAllFrames,
  selectRelative,
  sessionStore,
  setGeometry,
  setPages,
  setTool,
  syncSettings,
  toggleCompare,
  undo,
  zoomStep,
  zoomTo,
  zoomToFit,
  applyCrop,
  cancelCrop,
  resetCropToOriginal,
  cycleReviewLights,
  toggleClippingWarnings,
} from '../state/session';
import { forgetRecentFolders, settingsStore } from '../state/settings';
import { libraryStore, selectAll, setLibraryOpen } from '../state/library';
import { flowStore } from '../state/photoFlow';
import { turned } from '@shared/geometry';
import { platform } from '../platform';

/** The Ctrl chords the menu owns; keys.ts leaves them to the menu in Tauri. */
export const MENU_CHORDS = new Set([
  'ctrl+o',
  'ctrl+shift+o',
  'ctrl+shift+l',
  'ctrl+e',
  'ctrl+j',
  'ctrl+z',
  'ctrl+shift+z',
  'ctrl+shift+c',
  'ctrl+shift+v',
  'ctrl+a',
  'ctrl+=',
  'ctrl+-',
  'ctrl+0',
  'ctrl+b',
  'ctrl+shift+f',
  'ctrl+shift+b',
  'ctrl+alt+r',
  'ctrl+alt+[',
  'ctrl+alt+]',
  'ctrl+,',
  'ctrl+q',
  'f11',
]);

// Every `MenuItem.new` / `Submenu.new` is a resource in the webview's table
// until it is closed, and an item's `action` lives with that resource: the
// native menu keeps only the item itself, so closing a handle while the item
// is still in the menu leaves it there with nothing to call (tried: Clear
// Menu and Settings… went dead). So every handle of the installed menu stays
// open for as long as the menu is up, and is closed when the item leaves it:
// the folder entries on a change to Open Recent, everything on a rebuild.
const release = (handles: readonly (MenuEntry | MenuHandle)[]) => Promise.all(handles.map((h) => h.close()));

/** The handles made while the current `rebuild` runs. */
let made: MenuEntry[] = [];
const track = async <T extends MenuEntry>(h: Promise<T>): Promise<T> => { const r = await h; made.push(r); return r; };

const plainItem = (text: string, action: () => void, accelerator?: string) => {
  const webKeys = webviewOwnsMenuKeys();
  return createAction(
    webKeys && accelerator ? `${text}\t${accelerator.replace('CmdOrCtrl', 'Ctrl')}` : text,
    () => { if (!sessionStore.getState().batchExporting) action(); },
    webKeys ? undefined : accelerator,
  );
};
const item = (text: string, action: () => void, accelerator?: string) => track(plainItem(text, action, accelerator));
const sep = () => track(createSeparator());
const submenu = (text: string, items: readonly MenuEntry[]) => track(createSubmenu(text, items));

interface Installed {
  menu: MenuHandle;
  /** Every handle of the bar other than the folder entries. */
  handles: MenuEntry[];
  /** File › Open Recent, kept so the folder entries can be swapped in place. */
  recent: SubmenuHandle;
  /** The folder entries now in `recent`, newest first, and their paths. */
  folders: ActionHandle[];
  shown: readonly string[];
}
let installed: Installed | null = null;

// Menu work runs one job at a time, in the order it was asked for, so a
// rebuild for a language change and the Open Recent updates after it cannot
// overtake each other and leave an older list on screen. Each job reads the
// settings when it runs, so a burst of changes converges on the latest state.
let queue: Promise<void> = Promise.resolve();
const enqueue = (job: () => Promise<void>): Promise<void> => {
  queue = queue.then(job).catch((e) => console.error('menu', e));
  return queue;
};

const folderEntry = (dir: string) =>
  // "&" marks a mnemonic in a native menu; a path keeps its own.
  plainItem(dir.replace(/&/g, '&&'), () => void openFolder(dir));

const sameList = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((p, i) => p === b[i]);

/** File › Open Recent: the folders opened most recently, newest first. */
const recentSubmenu = async (): Promise<Pick<Installed, 'recent' | 'folders' | 'shown'>> => {
  const shown = settingsStore.getState().recentFolders;
  const folders = await Promise.all(shown.map(folderEntry));
  const tail = [await sep(), await item(t('topBar.clearMenu'), forgetRecentFolders)];
  const recent = await submenu(t('topBar.openRecent'), [...folders, ...tail]);
  await recent.setEnabled(shown.length > 0);
  return { recent, folders, shown };
};

/** Open Recent follows the settings: the old folder entries leave the submenu
 * and are released, the current list goes in above the separator. The rest
 * of the menu is untouched. */
async function applyRecent(): Promise<void> {
  const cur = installed;
  if (!cur) return;
  const shown = settingsStore.getState().recentFolders;
  if (sameList(shown, cur.shown)) return;
  for (const entry of cur.folders) await cur.recent.remove(entry);
  await release(cur.folders);
  cur.folders = [];
  cur.shown = [];
  const folders = await Promise.all(shown.map(folderEntry));
  if (folders.length) await cur.recent.insert(folders, 0);
  cur.folders = folders;
  cur.shown = shown;
  await cur.recent.setEnabled(shown.length > 0);
}

/** The whole menu bar, built anew (a language change); the one it replaces is
 * released, handle by handle. */
async function rebuild(): Promise<void> {
  made = [];
  const { recent, folders, shown } = await recentSubmenu();
  const file = await submenu(t('menus.file'), [
    await item(t('menus.openFolder'), () => void openDialog(), 'CmdOrCtrl+O'),
    await item(t('menus.openPhotographs'), () => void openFilesDialog(), 'CmdOrCtrl+Shift+O'),
    await item(t('menus.library'), () => setLibraryOpen(true), 'CmdOrCtrl+Shift+L'),
    recent,
    await item(t('menus.export'), openExport, 'CmdOrCtrl+E'),
    await sep(),
    await item(t('menus.settings'), () => setPages({ settingsOpen: true }), 'CmdOrCtrl+,'),
    await sep(),
    await item(t('menus.quit'), () => void platform().closeWindow(), 'CmdOrCtrl+Q'),
  ]);
  const editorCommand = (action: () => void) => () => {
    if (!libraryStore.getState().open && !flowStore.getState().open) action();
  };
  const edit = await submenu(t('menus.edit'), [
    await item(t('menus.undo'), undo, 'CmdOrCtrl+Z'),
    await item(t('menus.redo'), redo, 'CmdOrCtrl+Shift+Z'),
    await item(t('menus.history'), () => setPages({ historyOpen: true }), 'CmdOrCtrl+H'),
    await sep(),
    await item(t('menus.copySettings'), copySettings, 'CmdOrCtrl+Shift+C'),
    await item(t('menus.pasteSettings'), editorCommand(() => void pasteSettings()), 'CmdOrCtrl+Shift+V'),
    await sep(),
    await item(t('menus.selectAllPhotos'), () => {
      if (flowStore.getState().open) return;
      if (libraryStore.getState().open) selectAll();
      else selectAllFrames();
    }, 'CmdOrCtrl+A'),
    await item(t('menus.syncSettings'), editorCommand(() => void syncSettings())),
  ]);
  const view = await submenu(t('menus.view'), [
    await item(t('menus.zoomIn'), () => zoomStep(1, currentFitZoom), 'CmdOrCtrl+='),
    await item(t('menus.zoomOut'), () => zoomStep(-1, currentFitZoom), 'CmdOrCtrl+-'),
    await item(t('menus.zoomToFit'), zoomToFit, 'CmdOrCtrl+0'),
    await item(t('menus.zoomTo100'), () => zoomTo(1)),
    await item(t('menus.cycleLightsOutL'), cycleReviewLights),
    await item(t('menus.toggleClippingWarningsJ'), toggleClippingWarnings),
    await sep(),
    await item(
      t('menus.toggleSidePanels'),
      () => {
        const s = settingsStore.getState();
        const c = !(s.leftCollapsed && s.rightCollapsed);
        s.set('leftCollapsed', c);
        s.set('rightCollapsed', c);
      },
      'CmdOrCtrl+B',
    ),
    await item(t('menus.toggleFilmstrip'), () => settingsStore.getState().set('filmstripCollapsed', !settingsStore.getState().filmstripCollapsed), 'CmdOrCtrl+Shift+F'),
    await item(t('menus.fullScreen'), () => void platform().toggleFullscreen(), 'F11'),
    await sep(),
    await item(
      t('menus.bypassRestoreAdjustments'),
      () => {
        setAdjustments((a) => ({ ...a, enabled: !a.enabled }));
      },
      'CmdOrCtrl+Shift+B',
    ),
    await item(t('menus.beforeAfterY'), toggleCompare),
    await sep(),
    await item(t('menus.restartRenderService'), () => void restartHost(), 'CmdOrCtrl+Alt+R'),
  ]);
  const frame = await submenu(t('menus.fRame'), [
    await item(t('menus.previous'), () => selectRelative(-1)),
    await item(t('menus.next'), () => selectRelative(1)),
    await item(t('menus.removeFromRoll'), editorCommand(() => void removeSelectedFrames())),
    await item(t('menus.newPhotoPairHalfFrame'), () => void makePair(), 'CmdOrCtrl+J'),
    await sep(),
    await item(t('menus.resetFilmPaperCameraAndEnlarger'), resetParams),
    await item(t('menus.resetAdjustments'), resetAdjustments),
    await item(t('menus.revealSettingsInFileManager'), () => void revealSettings()),
  ]);
  const crop = await submenu(t('menus.frameGeometry'), [
    await item(t('menus.doneCroppingEnter'), applyCrop),
    await item(t('menus.cancelCroppingEsc'), cancelCrop),
    await sep(),
    await item(t('menus.rotateLeft'), () => setGeometry((g) => turned(g, -1)), 'CmdOrCtrl+Alt+['),
    await item(t('menus.rotateRight'), () => setGeometry((g) => turned(g, 1)), 'CmdOrCtrl+Alt+]'),
    await item(t('leftRail.flipHorizontally'), () => setGeometry((g) => ({ ...g, flipH: !g.flipH }))),
    await item(t('leftRail.flipVertically'), () => setGeometry((g) => ({ ...g, flipV: !g.flipV }))),
    await sep(),
    await item(t('menus.restoreOriginalFrame'), resetCropToOriginal),
  ]);
  const tool = await submenu(t('menus.tool'), [
    await item(t('menus.selectV'), () => setTool('select')),
    await item(t('menus.handH'), () => setTool('hand')),
    await item(t('menus.cropC'), () => setTool('crop')),
  ]);
  const help = await submenu(t('menus.help'), [
    await item(t('menus.keyboardShortcuts'), () => setPages({ shortcutsOpen: true }), 'CmdOrCtrl+/'),
    await item(t('menus.aboutClearroll'), () => setPages({ aboutOpen: true })),
    await item(t('menus.showLogs'), () => void platform().appPaths().then((p) => platform().reveal(p.logs))),
  ]);
  const menu = await createMenu([file, edit, view, frame, crop, tool, help]);
  // The previous app menu comes back as one more handle; it goes with the rest.
  const previous = await menu.setAsAppMenu();
  const old = installed;
  installed = { menu, handles: made, recent, folders, shown };
  made = [];
  if (previous) await previous.close();
  if (old) await release([...old.folders, ...old.handles, old.menu]);
  void t;
}

/** Build (or rebuild) the native menu bar. Queued behind any menu work in flight. */
export function installMenu(): Promise<void> {
  return enqueue(rebuild);
}

/** Bring File › Open Recent in line with the settings. Queued behind any menu
 * work in flight; a no-op while no menu is installed. */
export function refreshRecentMenu(): Promise<void> {
  return enqueue(applyRecent);
}

/** For tests: what the installed menu shows under Open Recent. */
export const installedMenu = () => installed;
