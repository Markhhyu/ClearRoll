// Select reads a draft without mutating the editor. The session is still
// responsible for reconciling that draft with unsaved edits and committing it.
import { edgeEffective } from '@shared/filmEdge';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { decodePair, encodePair, isPairPath, PAIR_SIDES, type HalfFramePair, type PairHole } from '@shared/pair';
import { FILM_FRAME_CUSTOM, type FeatureGate } from '@shared/params';
import { newSidecar, type Sidecar } from '@shared/sidecar';
import { editableSidecar, type EditSnapshot } from './editSnapshot';
import type { SessionState } from './session';

// Recheck the owner after I/O. A save can finish before the read returns,
// so an empty queue alone does not mean the original editor is still ours.
export function createReviewGuard(get: () => SessionState, pending: () => boolean, validate: () => void) {
  const before = get();
  return () => {
    const now = get();
    if (pending() || now.selection !== before.selection || now.engineSession !== before.engineSession ||
        now.sidecar !== before.sidecar || now.pair !== before.pair || now.cropSnapshot || now.retouchBusy ||
        now.developing || now.redecoding || now.retouchDraft.strokes.length) {
      throw new Error('Finish current edit before switching photos');
    }
    validate();
  };
}

interface DraftDeps {
  readSidecar(path: string): Promise<EditSnapshot>;
  readPair(path: string): Promise<unknown>;
  newEditorSidecar(path: string): Sidecar;
  filmStageSidecar(sidecar: Sidecar): Sidecar;
  gate(): FeatureGate;
  current(): boolean;
}

type FrameDraft =
  | { kind: 'obsolete' }
  | { kind: 'invalid-pair' }
  | {
      kind: 'ready'; raw: unknown; loaded: Sidecar; sidecar: Sidecar;
      pair: HalfFramePair | null; sources: Map<string, Sidecar>; pairDocument: string | null;
    };

export async function readFrameDraft(path: string, deps: DraftDeps): Promise<FrameDraft> {
  const snapshot = await deps.readSidecar(path);
  if (!deps.current()) return { kind: 'obsolete' };
  const loaded = editableSidecar(snapshot, () => deps.newEditorSidecar(path));
  let sidecar = deps.filmStageSidecar(loaded);
  let pair: HalfFramePair | null = null;
  const sources = new Map<string, Sidecar>();
  let pairDocument: string | null = null;
  if (isPairPath(path)) {
    const recipe = await deps.readPair(path).catch((error: unknown) => {
      if (deps.current()) throw error;
      return null;
    });
    if (!deps.current()) return { kind: 'obsolete' };
    pair = decodePair(recipe);
    if (!pair) return { kind: 'invalid-pair' };
    pairDocument = JSON.stringify(encodePair(pair));
    for (const side of PAIR_SIDES) {
      const hole: PairHole | null = pair[side];
      if (!hole) continue;
      const source = await deps.readSidecar(hole.path);
      if (!deps.current()) return { kind: 'obsolete' };
      const own = editableSidecar(source, () => deps.newEditorSidecar(hole.path));
      sources.set(hole.path, own);
      pair = { ...pair, [side]: { ...hole, decode: own.decode, geometry: own.geometry } };
    }
    pair = { ...pair, onStrip: edgeEffective(sidecar.params.filmEdge, deps.gate()) };
    const defaults = newSidecar().params;
    if (sidecar.params.filmFrame === defaults.filmFrame && sidecar.params.filmSide === defaults.filmSide && sidecar.params.sideLengthMM === defaults.sideLengthMM)
      sidecar = { ...sidecar, params: { ...sidecar.params, filmFrame: FILM_FRAME_CUSTOM.id, filmSide: 'long', sideLengthMM: 24 } };
    sidecar = { ...sidecar, geometry: GEOMETRY_DEFAULT, heldCrop: null,
      params: { ...sidecar.params, autoExposure: false, filmEdge: { ...sidecar.params.filmEdge, pair: true, format: '135_half' } } };
  } else if (sidecar.params.filmEdge.pair) {
    sidecar = { ...sidecar, params: { ...sidecar.params, pairSplit: 0, filmEdge: { ...sidecar.params.filmEdge, pair: false } } };
  }
  return { kind: 'ready', raw: snapshot.raw, loaded, sidecar, pair, sources, pairDocument };
}

/** Serialize selector-driven engine opens. Failed work does not strand the
 * queue: the originator sees the failure, and the next frame can still open. */
export function createFrameOpenLifecycle() {
  let generation = 0;
  let running: Promise<void> = Promise.resolve();
  let endDwell: (() => void) | undefined;
  return {
    get current() { return generation; },
    begin() {
      endDwell?.();
      return ++generation;
    },
    dwell() {
      return new Promise<void>((resolve) => {
        const finish = () => {
          clearTimeout(timer);
          endDwell = undefined;
          resolve();
        };
        const timer = setTimeout(finish, 120);
        endDwell = finish;
      });
    },
    enqueue(work: () => Promise<void>): Promise<void> {
      running = running.catch(() => {}).then(work);
      return running;
    },
  };
}
