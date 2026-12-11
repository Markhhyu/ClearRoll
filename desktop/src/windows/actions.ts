// actions.ts — commands shared by the menu, the keys and the buttons.

import { showModule } from './ModuleBar';
import { libraryStore, setImportOpen } from '../state/library';
import { t } from '../i18n';
import { platform } from '../platform';
import { flushSave, openFolder, openPaths, sessionStore } from '../state/session';

export async function openDialog() {
  if (sessionStore.getState().batchExporting) return;
  const dir = await platform().pickFolder(t('actions.openAFolderOfPhotographs'));
  if (dir) await openFolder(dir);
}

export async function openFilesDialog() {
  if (sessionStore.getState().batchExporting) return;
  const files = await platform().pickFiles(t('actions.openPhotographs'));
  if (files.length) await openPaths(files);
}

export function importFolderDialog() {
  if (!sessionStore.getState().batchExporting) setImportOpen(true);
}

export async function revealSettings() {
  const sel = sessionStore.getState().selection;
  if (!sel) return;
  if (!await flushSave()) return;
  try {
    await platform().reveal(await platform().sidecarPath(sel));
  } catch {
    const p = await platform().appPaths();
    await platform().reveal(p.sidecars);
  }
}

export { restartHost } from '../app/commands';

export function openExport() {
  if (sessionStore.getState().selection || (libraryStore.getState().open && libraryStore.getState().selection.length)) showModule('export');
}
