// selection.ts - the open frame and pending edits the library needs from the editor.
//
// Renaming a photograph must refuse to move the frame that is open in
// Develop. The library asks this registry instead of importing the session;
// the session registers the reader at module load.

let reader: (() => string | null) | null = null;

let opening: (() => string | undefined) | undefined;
let dirty: (() => boolean) | undefined;

export function hasOpenDraft(path: string): boolean {
  return currentSelection() === path && !!dirty?.();
}

export function registerSelectionReader(fn: () => string | null, pending?: () => boolean,
  next?: () => string | undefined): void {
  opening = next;
  dirty = pending;
  reader = fn;
}

export function currentSelection(): string | null {
  return reader?.() ?? null;
}
// Once a save has been dispatched it cannot be cancelled. A later open
// waits for that exact request and reads whichever version survived.
const writing = new Map<string, Promise<unknown>>();

export function editorOwns(path: string): boolean {
  return currentSelection() === path || opening?.() === path;
}

export async function saveOffline(path: string, save: () => Promise<unknown>): Promise<void> {
  if (editorOwns(path) || writing.has(path)) throw new Error('Photo busy');
  const task = save();
  writing.set(path, task);
  try { await task; } finally { writing.delete(path); }
}

export async function readForEditor<T>(path: string, load: () => Promise<T>): Promise<T> {
  const pending = writing.get(path);
  if (pending) await pending.catch(() => undefined);
  return load();
}
