// openCollection.ts - the one hand-off from the library grid to the editor.
//
// The library used to import `openCollection` from `state/session.ts`, which
// made the catalogue depend on the editor. It now calls this small registry;
// the session registers the implementation at module load, and a test or a
// future host can register its own.

import type { FileEntry } from '../platform';

export type OpenCollectionHandler = (
  folder: string,
  files: FileEntry[],
  focusPath?: string,
  picked?: string[],
) => Promise<void>;

let handler: OpenCollectionHandler | null = null;

export function registerOpenCollectionHandler(fn: OpenCollectionHandler): void {
  handler = fn;
}

export async function openCollectionFromLibrary(
  folder: string,
  files: FileEntry[],
  focusPath?: string,
  picked: string[] = [],
): Promise<void> {
  if (!handler) throw new Error('openCollection handler is not registered');
  await handler(folder, files, focusPath, picked);
}