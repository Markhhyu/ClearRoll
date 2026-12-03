// selection.ts - the one fact the library needs from the editor.
//
// Renaming a photograph must refuse to move the frame that is open in
// Develop. The library asks this registry instead of importing the session;
// the session registers the reader at module load.

let reader: (() => string | null) | null = null;

export function registerSelectionReader(fn: () => string | null): void {
  reader = fn;
}

export function currentSelection(): string | null {
  return reader?.() ?? null;
}