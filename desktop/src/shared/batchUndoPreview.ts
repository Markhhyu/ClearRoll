// Read-only projection of one frozen sync batch. IDs are resolved photo
// identities, never display paths. Generations identify individual commits
// of the whole document, not content hashes or editor sessions.
interface Target {
  readonly photoId: string;
  readonly activeVariantId: string;
  /** null means that the sync created the first sidecar. */
  readonly beforeGeneration: string | null;
}

type NoWrite = 'unchanged' | 'skipped' | 'conflict' | 'failed' | 'not-started';
type Receipt = Target & { readonly batchId: string } & (
  | { readonly outcome: NoWrite | 'unknown' }
  | {
      readonly outcome: 'written';
      readonly afterGeneration: string;
      /** Available only for a verified, retained preimage of this target. */
      readonly restorePointGeneration: string | null;
      readonly undo: 'not-started' | 'restored' | 'unknown' | 'failed';
    }
);

interface Observation {
  readonly photoId: string;
  readonly activeVariantId: string;
  readonly generation: string | null;
  /** Covers the interval since commit, including a draft that has since closed. */
  readonly editor: 'clear' | 'taken-over' | 'unknown';
}

export interface BatchUndoInput {
  readonly batchId: string;
  readonly sourceId: string;
  readonly targets: readonly Target[];
  /** The caller supplies a verified journal for this batch or null. */
  readonly history: { readonly expiresAtMs: number; readonly receipts: readonly Receipt[] } | null;
  readonly nowMs: number;
  readonly current: readonly Observation[];
}

type AfterWrite =
  | { status: 'review'; reason: 'uncertain-undo' | 'first-sidecar' | 'missing-preimage' | 'uncertain-current' }
  | { status: 'preserve'; reason: 'editor-takeover' | 'variant-changed' | 'later-edit' }
  | { status: 'candidate'; reason: 'unchanged-since-write' }
  | { status: 'restored'; reason: 'already-restored' };

type Decision =
  | { outcome: NoWrite; status: 'excluded'; reason: NoWrite }
  | { outcome: 'unknown'; status: 'review'; reason: 'no-history' | 'expired' | 'uncertain-write' }
  | ({ outcome: 'written' } & AfterWrite);

// Repeated rows are ambiguous even when identical. Never pick the last one.
function uniqueByPhoto<T extends { photoId: string }>(rows: readonly T[]) {
  const byId = new Map<string, T | null>();
  for (const row of rows) byId.set(row.photoId, byId.has(row.photoId) ? null : row);
  return byId;
}

function checkWritten(
  receipt: Receipt & { outcome: 'written' },
  current: Observation | null | undefined,
): AfterWrite {
  if (receipt.undo === 'restored') return { status: 'restored', reason: 'already-restored' };
  if (receipt.undo !== 'not-started') return { status: 'review', reason: 'uncertain-undo' };
  if (receipt.beforeGeneration === null) return { status: 'review', reason: 'first-sidecar' };
  if (!receipt.beforeGeneration.trim() || receipt.restorePointGeneration !== receipt.beforeGeneration) {
    return { status: 'review', reason: 'missing-preimage' };
  }
  if (current?.editor === 'taken-over') return { status: 'preserve', reason: 'editor-takeover' };
  if (current?.editor !== 'clear' || !current.generation?.trim() || !current.activeVariantId.trim()) {
    return { status: 'review', reason: 'uncertain-current' };
  }
  if (current.activeVariantId !== receipt.activeVariantId) return { status: 'preserve', reason: 'variant-changed' };
  if (current.generation !== receipt.afterGeneration) return { status: 'preserve', reason: 'later-edit' };
  return { status: 'candidate', reason: 'unchanged-since-write' };
}

/** No restore data or save credentials leave this preview. A future writer
 * must re-read under its own lock and recheck editor ownership at commit. */
export function previewBatchUndo(input: BatchUndoInput) {
  const { batchId, sourceId, targets, history, nowMs } = input;
  const scope = new Set(targets.map(t => t.photoId));
  const invalidScope = !batchId.trim() || !sourceId.trim() || scope.has(sourceId) ||
    scope.size !== targets.length || targets.some(t => !t.photoId.trim() || !t.activeVariantId.trim()) ||
    !!history?.receipts.some(row => !scope.has(row.photoId));
  const receipts = uniqueByPhoto(history?.receipts ?? []);
  const observations = uniqueByPhoto(input.current);
  const writes = { written: 0, unchanged: 0, skipped: 0, conflict: 0, failed: 0, 'not-started': 0, unknown: 0 };
  const undo = { candidate: 0, preserve: 0, excluded: 0, restored: 0, review: 0 };

  function classify(target: Target): Decision {
    if (!history) return { outcome: 'unknown', status: 'review', reason: 'no-history' };
    if (!Number.isSafeInteger(nowMs) || nowMs < 0 || !Number.isSafeInteger(history.expiresAtMs) ||
        nowMs >= history.expiresAtMs) return { outcome: 'unknown', status: 'review', reason: 'expired' };
    const receipt = receipts.get(target.photoId);
    if (!receipt || receipt.batchId !== batchId || receipt.activeVariantId !== target.activeVariantId ||
        receipt.beforeGeneration !== target.beforeGeneration || receipt.outcome === 'unknown') {
      return { outcome: 'unknown', status: 'review', reason: 'uncertain-write' };
    }
    if (receipt.outcome !== 'written') {
      return { outcome: receipt.outcome, status: 'excluded', reason: receipt.outcome };
    }
    if (!receipt.afterGeneration.trim() || receipt.afterGeneration === receipt.beforeGeneration) {
      return { outcome: 'unknown', status: 'review', reason: 'uncertain-write' };
    }
    return { outcome: 'written', ...checkWritten(receipt, observations.get(target.photoId)) };
  }

  const rows = (invalidScope ? [] : targets).map(target => {
    const decision = classify(target);
    writes[decision.outcome]++;
    undo[decision.status]++;
    return Object.freeze({ photoId: target.photoId, ...decision });
  });
  return Object.freeze({
    invalidScope, rows: Object.freeze(rows), writes: Object.freeze(writes), undo: Object.freeze(undo),
  });
}
