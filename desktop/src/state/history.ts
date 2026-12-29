// history.ts — the undo stack and its coalescing window, out of the session.
//
// A snapshot is the frame's whole edit state (film params, grade, geometry,
// pair, decode, bypass and process version). Push coalesces within 500 ms unless a caller resets
// the window; restore is the session's (it also re-decodes and saves).

import type { Adjustments } from '@shared/adjustments';
import type { Geometry } from '@shared/geometry';
import type { FilmParams } from '@shared/params';
import type { HalfFramePair } from '@shared/pair';
import type { DecodeSettings, PackRefs, Sidecar } from '@shared/sidecar';
import type { RetouchOp } from '@shared/retouch';
import { t } from '../i18n';

export interface UndoEntry {
  noFilm?: boolean;
  /** Derived framing and film size still need the full RAW dimensions. */
  nativeSizePending?: boolean;
  processVersion?: number;
  params: FilmParams;
  curatedLookId?: string;
  adjustments: Adjustments;
  geometry: Geometry;
  heldCrop?: Geometry | null;
  pair?: HalfFramePair | null;
  decode: DecodeSettings;
  placementNeedsFit?: boolean;
  /** Film/paper/preset history travels with the corresponding values. */
  packPins?: Pick<PackRefs, 'film' | 'print' | 'preset' | 'lut'>;
  retouch?: RetouchOp[];
}

export interface HistoryState {
  undo: UndoEntry[];
  redo: UndoEntry[];
  sidecar: Sidecar;
  pair: HalfFramePair | null;
  selection: string | null;
  batchExporting: boolean;
}

export interface HistoryActionDeps<S extends HistoryState> {
  get(): S;
  set(partial: Partial<S>): void;
  restore(entry: UndoEntry): void;
  snapshot(): UndoEntry;
  status(text: string): void;
}

export interface HistoryActions {
  pushUndo(): void;
  undo(): void;
  redo(): void;
  historyJump(index: number): void;
}

let lastUndoAt = 0;

/** 0 after a jump or a discrete pick; -Infinity before a gesture's first push. */
export function resetUndoCoalescing(value = 0): void {
  lastUndoAt = value;
}

export function markUndoBoundary(): void {
  lastUndoAt = performance.now();
}

export function createHistoryActions<S extends HistoryState>(deps: HistoryActionDeps<S>): HistoryActions {
  function pushUndo() {
    const now = performance.now();
    if (now - lastUndoAt < 500) return;
    lastUndoAt = now;
    const s = deps.get();
    const entry = deps.snapshot();
    deps.set({ undo: [...s.undo, entry].slice(-60), redo: [] as UndoEntry[] } as Partial<S>);
  }

  function undo() {
    const s = deps.get();
    if (s.batchExporting || !s.selection) return;
    const prev = s.undo[s.undo.length - 1];
    if (!prev) return;
    const cur = deps.snapshot();
    deps.set({ undo: s.undo.slice(0, -1), redo: [...s.redo, cur] } as Partial<S>);
    lastUndoAt = 0;
    deps.restore(prev);
    deps.status(t('history.undoStepsLeft', { value: deps.get().undo.length }));
  }

  function redo() {
    const s = deps.get();
    if (s.batchExporting || !s.selection) return;
    const next = s.redo[s.redo.length - 1];
    if (!next) return;
    const cur = deps.snapshot();
    deps.set({ redo: s.redo.slice(0, -1), undo: [...s.undo, cur] } as Partial<S>);
    lastUndoAt = 0;
    deps.restore(next);
  }

  /** Jump to a snapshot; forward states move onto redo in order. */
  function historyJump(index: number) {
    const s = deps.get();
    if (s.batchExporting || !s.selection) return;
    if (!Number.isInteger(index) || index < 0 || index >= s.undo.length) return;
    const target = s.undo[index];
    if (!target) return;
    const cur = deps.snapshot();
    deps.set({ undo: s.undo.slice(0, index), redo: [...s.redo, cur, ...s.undo.slice(index + 1).reverse()] } as Partial<S>);
    lastUndoAt = 0;
    deps.restore(target);
    deps.status(t('history.stepsApplied', { step: index + 1 }));
  }

  return { pushUndo, undo, redo, historyJump };
}
