// libraryActions.ts — tiny registry decoupling session actions from library store so
// importing session never drags LibraryView / SQLite catalog into static graphs or cycles.
import type { FileEntry } from '../platform';
import type { CatalogEntry } from '@shared/catalog';
import type { Sidecar } from '@shared/sidecar';

interface LibraryActions {
  marks?: () => readonly CatalogEntry[];
  registerOpened: (files: FileEntry[], folder: string) => Promise<void>;
  setLibraryOpen: (open: boolean) => void;
  indexSavedRecipe: (path: string, recipe: Sidecar) => Promise<void>;
}

let actions: LibraryActions | null = null;

export function registerLibraryActions(impl: LibraryActions): void {
  actions = impl;
}

export function notifyLibraryOpened(files: FileEntry[], folder: string): Promise<void> {
  return actions ? actions.registerOpened(files, folder) : Promise.resolve();
}

export function libraryMarks(): readonly CatalogEntry[] {
  return actions?.marks?.() ?? [];
}

export function closeLibraryView(): void {
  actions?.setLibraryOpen(false);
}

export function notifyLibraryRecipeSaved(path: string, recipe: Sidecar): Promise<void> {
  return actions?.indexSavedRecipe(path, recipe) ?? Promise.resolve();
}
