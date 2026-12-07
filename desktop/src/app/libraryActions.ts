// libraryActions.ts — tiny registry decoupling session actions from library store so
// importing session never drags LibraryView / SQLite catalog into static graphs or cycles.
import type { FileEntry } from '../platform';

interface LibraryActions {
  registerOpened: (files: FileEntry[], folder: string) => Promise<void>;
  setLibraryOpen: (open: boolean) => void;
}

let actions: LibraryActions | null = null;

export function registerLibraryActions(impl: LibraryActions): void {
  actions = impl;
}

export function notifyLibraryOpened(files: FileEntry[], folder: string): Promise<void> {
  return actions ? actions.registerOpened(files, folder) : Promise.resolve();
}

export function closeLibraryView(): void {
  actions?.setLibraryOpen(false);
}
